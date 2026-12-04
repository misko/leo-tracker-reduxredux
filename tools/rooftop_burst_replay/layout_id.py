"""Blind repeated 16-bit ID estimation with unknown payload occupancy and record length."""

import hashlib
import json

import numpy as np
from scipy.special import logsumexp, softmax

from tools.rooftop_burst_replay import field_soft, layout_publication, layout_signature

LENGTHS = layout_signature.LENGTHS
D24 = layout_signature.D24
METHOD = "opposite-parity-layout-id-v1"
# 313 verified public development epochs plus one observation per supported length.
PRIOR = np.array([39, 178, 42, 9, 10, 29, 12, 2]) / 321
SITE, POLARITY = layout_signature.geometry(field_soft.ID_OFFSETS)
SIGNS = (1 - 2 * ((np.arange(256)[:, None] >> np.arange(8)) & 1)).astype("f4")
SEEDS = (104729, 130363, 161503)
ARMS = ("target", "following_symbol", "displaced_342us", "displaced_620us")


def signed(four, mask):
    """Give the two physical carrier parities separate amplitude normalizers."""
    z = np.asarray(four)
    mask = np.asarray(mask, dtype=bool)
    if z.ndim != 2 or z.shape != (4, len(mask)):
        raise ValueError("Expected target, following and two time controls on one carrier mask")
    physical = np.arange(len(mask))
    llr = np.zeros(z.shape, dtype="f4")
    for parity in (0, 1):
        valid = mask & (physical % 2 == parity)
        for arm, row in enumerate(z):
            amp = abs(row)
            finite = valid & (amp > 0) & np.isfinite(amp)
            if finite.any():
                scale = max(float(np.median(amp[finite])), 1e-20)
                llr[arm, finite] = (
                    3 * row.real[finite] / amp[finite] * np.minimum(2, amp[finite] / scale)
                )
    return (llr[:, SITE] * POLARITY).astype("f2")


def bayes(soft, indices, prior):
    """One time/physical arm; donor signs may affect weights only on the opposite parity.

    Integrate all 256 donor patterns. The per-frame latent variable is one layout or
    absence; the latter has likelihood ratio one and never casts a vote for any bit.
    """
    soft = np.asarray(soft, dtype="f4")
    prior = np.asarray(prior, dtype="f4")
    if (
        soft.ndim != 3
        or soft.shape[-1] != 16
        or prior.shape != (soft.shape[1] + 1,)
        or (prior <= 0).any()
    ):
        raise ValueError(
            "Expected frame by length by 16 signs and positive length plus null priors"
        )
    if not np.isclose(prior.sum(), 1):
        raise ValueError("Mixture weights must sum to one")
    expected = np.tanh(soft / 2)
    outputs = np.zeros((len(indices), 16))
    for held in (0, 1):
        donor = soft[:, :, 1 - held :: 2] / 2
        log_ratio = donor @ SIGNS.T
        log_ratio -= np.logaddexp(donor, -donor).sum(axis=-1)[:, :, None] - 8 * np.log(2)
        log_ratio += np.log(prior[:-1])[None, :, None]
        norm = np.logaddexp(logsumexp(log_ratio, axis=1), np.log(prior[-1]))
        resp = np.exp(log_ratio - norm[:, None, :])
        for i, rows in enumerate(indices):
            donor_posterior = softmax(norm[rows].sum(axis=0, dtype="f8"))
            weights = resp[rows] @ donor_posterior
            signed = np.einsum("fl,flb->fb", weights, expected[rows, :, held::2])
            outputs[i, held::2] = 2 * np.arctanh(signed.clip(-0.999999, 0.999999)).sum(axis=0)
    return outputs


def halves(burst, clock, slots, seeds=SEEDS):
    groups = []
    for seed in seeds:
        key = f"robust-id/{burst}/{clock}/{seed}"
        rng = np.random.default_rng(int(hashlib.sha256(key.encode()).hexdigest()[:16], 16))
        groups.extend(np.array_split(rng.permutation(len(slots)), 2))
    return groups


def pack(bits):
    return int.from_bytes(np.packbits(bits, bitorder="little").tobytes(), "little")


def decision(votes):
    stable = (votes > 0).all(axis=0) | (votes < 0).all(axis=0)
    return pack(stable), pack((votes.sum(axis=0) < 0) & stable)


def methods(burst, clock, slots, grids, distribution=PRIOR, *, details=False):
    grids = np.asarray(grids)
    if grids.shape != (len(slots), len(ARMS), len(LENGTHS), 16):
        raise ValueError("Each frame must have four arm measurements at all eight ID placements")
    if len(slots) < 16:
        return []
    groups = halves(burst, clock, slots)
    records = []
    for j, arm in enumerate(ARMS):
        soft = grids[:, j].astype(float)
        fixed = np.stack([soft[rows, D24].sum(axis=0) for rows in groups])
        presence = bayes(soft[:, D24 : D24 + 1], groups, [0.5, 0.5])
        mixed = bayes(soft, groups, np.r_[distribution * 0.5, 0.5])
        for name, values in (("fixed24", fixed), ("occupancy24", presence), ("layouts", mixed)):
            mask, ones = decision(values)
            record = dict(
                method=name,
                arm=arm,
                mask=mask,
                ones=ones,
                bits=mask.bit_count(),
                word=ones if mask == 65535 else None,
            )
            if details:
                record["half_signed_evidence"] = values.round(5).tolist()
            records.append(record)
    return records


def render(path, result, sizes):
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(
        2, 2, figsize=(11, 6.5), sharex=True, sharey=True, layout="constrained"
    )
    for axis, arm in zip(axes.flat, ARMS, strict=True):
        values = np.asarray(result[arm]["half_signed_evidence"]) / sizes[:, None]
        scale = axis.imshow(values[:, ::-1], aspect="auto", cmap="RdBu", vmin=-2, vmax=2)
        axis.set_title(arm.replace("_", " "))
        axis.set_yticks(range(6), ("1A", "1B", "2A", "2B", "3A", "3B"))
        axis.set_xticks((0, 3, 7, 11, 15), ("15 MSB", "12", "8", "4", "0 LSB"))
    fig.suptitle("Spacecraft ID evidence by random frame half and carrier placement")
    fig.supxlabel("ID bit index")
    fig.supylabel("Random split and half")
    fig.colorbar(scale, ax=axes, label="Signed evidence per frame   (red = 1, blue = 0)")
    try:
        fig.savefig(path, dpi=130)
    finally:
        plt.close(fig)


def observations(rows, others):
    selected = layout_publication.clean_apertures(rows, others)
    if len(selected) < 16:
        return None
    slots = np.array([v["slot"] for v in selected])
    if np.any(np.diff(slots) <= 0):
        raise ValueError("Expected unique ascending physical frame slots")
    return slots, np.stack([v["id_by_length"] for v in selected])


def publish(
    staging, rows, source, burst, channel, clock, others, *, orbit_reader, strict_primary=False
):
    inputs = observations(rows, others)
    if inputs is None:
        return None
    slots, grids = inputs
    fits = methods(burst.name, clock, slots, grids, details=True)
    result = {r["arm"]: r for r in fits if r["method"] == "layouts"}
    target = result["target"]
    controls = {name: result[name]["word"] for name in ARMS[1:]}
    word = target["word"]
    veto = word is not None and word in controls.values()
    eligible_word = word if not veto else None
    orbit = None
    if eligible_word is not None:
        orbit = orbit_reader(burst, source, {eligible_word}).get(str(eligible_word))
    stem = f"clock-{clock:02d}-{'fullsamp-' if strict_primary else ''}layout-id"
    name = stem + ".json"
    summary = dict(
        method=METHOD,
        frames=len(slots),
        halves=6,
        tested_mask=hex(target["mask"]),
        ones=hex(target["ones"]),
        consistent_bits=target["bits"],
        word=eligible_word,
        control_veto=veto,
        controls=controls,
        orbit=orbit,
        artifact=name,
    )
    groups = halves(burst.name, clock, slots)
    if target["bits"]:
        summary["plot"] = stem + ".png"
        render(staging / summary["plot"], result, np.array([len(g) for g in groups]))
    doc = dict(
        schema="leo.rooftop-layout-id/v1",
        burst=burst.name,
        clock=clock,
        channel=channel,
        manifest_sha256=source["manifest_sha256"],
        iq_sha256=source["iq_sha256"],
        rf_center_hz=source["center_hz"],
        sample_rate_hz=source["sample_rate_hz"],
        layout_priors=dict(zip(map(str, LENGTHS), PRIOR.tolist(), strict=True)),
        null_prior=0.5,
        half_slots=[slots[g].tolist() for g in groups],
        bit_order="LSB 0, MSB 15. Ones is defined only where tested_mask is set.",
        readout="Six random frame halves, both physical ID parities, one receiver. "
        "A consistent word is a pooled candidate. Individual frames can abstain "
        "or carry another payload.",
        methods=fits,
        summary=summary,
    )
    (staging / name).write_text(json.dumps(doc, allow_nan=False, separators=(",", ":")) + "\n")
    return summary
