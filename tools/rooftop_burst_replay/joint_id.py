"""Sum over 65,536 repeated IDs, eight independently varying record lengths and absent frames."""

import json

import numpy as np
from scipy.special import logsumexp

from tools.rooftop_burst_replay import layout_id

METHOD = "full-word-layout-id-v1"


def half_log_odds(soft, groups, prior=layout_id.PRIOR):
    """Marginal log odds for each bit of a uniform 16-bit word in each random group."""
    soft = np.asarray(soft, dtype="f4")
    if soft.ndim != 3 or soft.shape[1:] != (len(prior), 16):
        raise ValueError("Expected per-frame signed ID measurements at each candidate length")
    if not np.isfinite(soft).all() or np.max(np.abs(soft), initial=0) > 6:
        raise ValueError("Expected finite bounded signs from the rooftop ID reader")
    # Every length uses the same prior on the transmitted word. For each frame
    # the layout may change independently while the entire unknown ID is shared.
    factors = []
    for parity in (0, 1):
        d = soft[:, :, parity::2] / 2
        log_ratio = d @ layout_id.SIGNS.T
        log_ratio -= np.logaddexp(d, -d).sum(axis=-1)[:, :, None] - 8 * np.log(2)
        factors.append(np.exp(log_ratio))
    left = factors[0].swapaxes(1, 2) * (0.5 * np.asarray(prior, dtype="f4"))
    right = factors[1]
    log_scores = np.zeros((len(groups), 256, 256), dtype="f8")
    strata = np.zeros((len(groups), len(soft)), dtype=bool)
    for j, indices in enumerate(groups):
        strata[j, indices] = True
    for start in range(0, len(soft), 16):
        chunk = slice(start, start + 16)
        per_frame = np.log(0.5 + left[chunk] @ right[chunk])
        for j, selected in enumerate(strata[:, chunk]):
            log_scores[j] += per_frame[selected].sum(axis=0, dtype="f8")
    votes = np.empty((len(groups), 16))
    for parity in (0, 1):
        one_byte = logsumexp(log_scores, axis=2 - parity)
        for bit in range(8):
            mask = layout_id.SIGNS[:, bit] > 0
            votes[:, 2 * bit + parity] = logsumexp(one_byte[:, mask], axis=1) - logsumexp(
                one_byte[:, ~mask], axis=1
            )
    votes[np.abs(votes) < 1e-7] = 0
    return votes


def methods(burst, clock, slots, grids, *, details=False):
    if len(slots) < 16:
        return []
    groups = layout_id.halves(burst, clock, slots)
    out = []
    for arm, name in enumerate(layout_id.ARMS):
        odds = half_log_odds(grids[:, arm], groups)
        mask, ones = layout_id.decision(odds)
        out.append(
            dict(
                arm=name,
                method="joint",
                mask=mask,
                ones=ones,
                bits=mask.bit_count(),
                word=ones if mask == 65535 else None,
            )
        )
        if details:
            out[-1]["half_signed_evidence"] = odds.tolist()
    return out


def measurements(grids, word, groups):
    # Exclude the tested sign when inferring this frame's layout and presence.
    x = grids.astype(float)
    expected = 1 - 2 * ((word >> np.arange(16)) & 1)
    bitlike = np.log(2) - np.logaddexp(0, -expected * x)
    other = bitlike.sum(axis=-1, keepdims=True) - bitlike
    lr = np.exp(other) * layout_id.PRIOR[None, None, :, None]
    weights = lr / (1 + lr.sum(axis=2, keepdims=True))
    prediction = (weights * np.tanh(x / 2)).sum(axis=2).clip(-0.999999, 0.999999)
    signed = 2 * np.arctanh(prediction) * expected
    return np.stack([signed[g].sum(axis=0) for g in groups])


def publish(
    staging,
    rows,
    source,
    burst,
    channel,
    clock,
    others,
    previous,
    *,
    orbit_reader,
    strict_primary=False,
):
    """Supplement a partial prior read only when each missing sign beats its matched controls."""
    if previous is None or previous["consistent_bits"] == 16 or previous["control_veto"]:
        return {}
    slots, grids = layout_id.observations(rows, others)
    if len(slots) != previous["frames"]:
        raise ValueError("Joint and opposite-parity ID readers must observe the same frames")
    groups = layout_id.halves(burst.name, clock, slots)
    fits = methods(burst.name, clock, slots, grids, details=True)
    target = fits[0]
    previous_mask = int(previous["tested_mask"], 16)
    old_ones = int(previous["ones"], 16)
    controls = {r["arm"]: r["word"] for r in fits[1:]}
    candidate = target["word"]
    added_mask = 0xFFFF ^ previous_mask
    attempt = dict(
        joint_consistent_bits=target["bits"],
        previous_bits=previous["consistent_bits"],
        frames=len(slots),
        required_added_bits=added_mask.bit_count(),
    )
    status = "qualified"
    if candidate is None:
        status = "incomplete_joint_word"
    elif (candidate ^ old_ones) & previous_mask:
        status = "previous_sign_conflict"
    elif candidate in controls.values() or candidate in previous["controls"].values():
        status = "matched_control_word"
    else:
        # Both halves in each of the three partitions agree on this word. Direct
        # scores for a half can therefore use the word nominated by the other half.
        direct = measurements(grids, candidate, groups)
        add_bits = np.flatnonzero((added_mask >> np.arange(16)) & 1)
        contrasts = direct[:, 0] - np.maximum(0, direct[:, 1:].max(axis=1))
        attempt["measured_added_bits"] = int((contrasts[:, add_bits] > 0).all(axis=0).sum())
        margin = float(contrasts[:, add_bits].min())
        if not np.isfinite(direct).all() or not (direct[:, 0] > 0).all():
            status = "unsupported_direct_sign"
        elif margin <= 0:
            status = "added_sign_at_control"
    attempt["status"] = status
    if status != "qualified":
        return dict(joint_id_attempt=attempt)
    orbit = orbit_reader(burst, source, {candidate}).get(str(candidate))
    stem = f"clock-{clock:02d}-{'fullsamp-' if strict_primary else ''}joint-id"
    summary = dict(
        method=METHOD,
        frames=len(slots),
        halves=6,
        tested_mask="0xffff",
        ones=hex(candidate),
        consistent_bits=16,
        word=candidate,
        controls=controls,
        control_veto=False,
        orbit=orbit,
        artifact=stem + ".json",
        plot=stem + ".png",
        previous_mask=hex(previous_mask),
        added_mask=hex(added_mask),
        min_added_margin=margin,
    )
    signed = (1 - 2 * ((candidate >> np.arange(16)) & 1)) * direct
    plot = {
        arm: dict(half_signed_evidence=signed[:, i].tolist())
        for i, arm in enumerate(layout_id.ARMS)
    }
    layout_id.render(staging / summary["plot"], plot, np.array([len(g) for g in groups]))
    doc = dict(
        schema="leo.rooftop-joint-id/v1",
        burst=burst.name,
        clock=clock,
        channel=channel,
        manifest_sha256=source["manifest_sha256"],
        iq_sha256=source["iq_sha256"],
        rf_center_hz=source["center_hz"],
        sample_rate_hz=source["sample_rate_hz"],
        half_slots=[slots[g].tolist() for g in groups],
        summary=summary,
        methods=fits,
        direct_evidence=direct.tolist(),
        direct_arms=list(layout_id.ARMS),
        previous_artifact=previous["artifact"],
        prior_layout_probabilities=layout_id.PRIOR.tolist(),
        null_prior=0.5,
        bit_order="LSB 0 to MSB 15",
        evidence_scale=(
            "Positive marginal log odds favor zero. Positive direct scores favor the nominated bit."
        ),
    )
    (staging / summary["artifact"]).write_text(
        json.dumps(doc, allow_nan=False, separators=(",", ":")) + "\n"
    )
    return dict(joint_id=summary, joint_id_attempt=attempt)
