"""Test stable XYZ resource polarity within and across sealed wide rooftop bursts."""

import argparse
import hashlib
import json
import math
import os
from collections import Counter
from itertools import pairwise
from pathlib import Path

import numpy as np
import soft_replay as soft

ROOT = Path("/srv/bulk/leo/research/20261129-xyz-ch2-25min")
HERE = Path(__file__).resolve().parent
RATE = soft.RATE
TICK = RATE // 750
CLOCK_MIN_SEEDS = 12
CLOCK_MIN_SPAN_MS = 24
CLOCK_MIN_ANCHOR_SLOTS = 7
CLOCK_PERIOD_TOLERANCE = 5
CLOCK_RESIDUAL_SAMPLES = 12
CLOCK_CFO_TOLERANCE_HZ = 50_000
SAMPLES = RATE // 20
NBLOCKS = 16
BURST_MAX = 300
ALPHA = 0.025
CLIP_GUARD = 64
FIVE_MINUTES_NS = 300_000_000_000
BITS = [(axis, bit) for axis in "XYZ" for bit in range(52, 64)]
PREVIOUS = (("X", 55), ("X", 57), ("Z", 55), ("Z", 57), ("X", 31))
INDEX = np.array([64 * "XYZ".index(axis) + b for axis, b in (*BITS, PREVIOUS[-1])])
CELL_NS = 30_000_000_000
SPLIT_CELL = 25


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read_capture(root, detection_path):
    raw_detection = detection_path.read_bytes()
    d = json.loads(raw_detection)
    directory = root / detection_path.stem
    verification = (directory / "verified.json").read_bytes()
    capture = (directory / "capture.json").read_bytes()
    bracket = (directory / "host-utc-bracket.json").read_bytes()
    verified = json.loads(verification)
    manifest = json.loads(capture)
    timing = json.loads(bracket)
    source = d["source"]
    digest = sha(capture)
    if (
        d["schema"] != "leo.research.fixed-wide-xyz/v1"
        or d["assumed_layout"]["directory_bytes"] != 24
        or (d["sample_rate_hz"], d["processing_rate_hz"], d["nominal_rf_bandwidth_hz"])
        != (RATE, RATE, soft.burst.WIDTH)
        or d["digital_center_shift_hz"] != 0
        or d["carrier_hz"] != 1_325_000_000
        or source["kind"] != "verified_sealed_le_ci16"
        or (source["start_sample"], source["samples"], source["file_samples"])
        != (0, SAMPLES, SAMPLES)
        or Path(source["path"]).resolve() != directory.resolve()
        or not all(
            verified[name]
            for name in (
                "verified",
                "sealed_before_download",
                "consecutive_hardware_counters",
                "no_observed_overrun",
            )
        )
        or verified["schema"] != "spf.fixed-highrate-verification/v1"
        or (verified["sample_rate_hz"], verified["rf_bandwidth_hz"], verified["requested_if_hz"])
        != (RATE, soft.burst.WIDTH, soft.burst.IF_HZ)
        or d["capture_center_hz"] != verified["actual_if_hz"]
        or verified != source["verification"]
        or sha(verification) != source["verification_receipt_sha256"]
        or digest != verified["source_capture_sha256"]
        or digest != timing["source_capture_sha256"]
        or timing["after_acquisition_close_utc_ns"] - timing["before_arm_utc_ns"] < 50_000_000
        or verified["frames"] != len(manifest["frames"])
        or verified["frames"] != 2
    ):
        raise ValueError(f"source, timing and detector bindings disagree for {directory}")
    refills = []
    streams = set()
    first_counter = verified["first_sample_sequence"]
    frame_proofs = zip(manifest["frames"], verified["iq_sha256"], strict=True)
    for i, (frame, expected) in enumerate(frame_proofs):
        raw_iq = (directory / f"frame-{i:04d}.ci16").read_bytes()
        raw_metadata = (directory / f"frame-{i:04d}.metadata.bin").read_bytes()
        counter = frame["counter"]
        if (
            len(raw_iq) != 2 * SAMPLES
            or sha(raw_iq) != expected
            or expected != frame["iq_sha256"]
            or sha(raw_metadata) != frame["metadata_sha256"]
            or counter["buffer_sequence"] != i
            or counter["first_sample_sequence"] != first_counter + i * SAMPLES // 2
            or counter["end_sample_sequence"] != first_counter + (i + 1) * SAMPLES // 2
        ):
            raise ValueError(f"IQ or metadata differs from verified refill {i} for {directory}")
        streams.add(counter["stream_id"])
        refills.append(raw_iq)
    iq_raw = b"".join(refills)
    if sha(iq_raw) != source["iq_window_sha256"] or len(streams) != 1:
        raise ValueError(f"capture IQ differs from frozen detector in {directory}")
    for frame in d["candidates"]:
        if (
            not 0 <= frame["sample_index"] < SAMPLES
            or frame["hardware_sample_counter"] != first_counter + frame["sample_index"]
        ):
            raise ValueError(f"frozen detector sample is outside a verified refill in {directory}")
    center = (d["capture_center_hz"] - d["carrier_hz"]) / soft.SPACING - 0.5
    provenance = dict(
        burst=directory.name,
        decoded_sha256=sha(raw_detection),
        source_capture_sha256=digest,
        verified_receipt_sha256=sha(verification),
        utc_bracket_sha256=sha(bracket),
        utc_bracket=[timing["before_arm_utc_ns"], timing["after_acquisition_close_utc_ns"]],
        stream_id=streams.pop(),
        first_hardware_sample=first_counter,
        end_hardware_sample=verified["end_sample_sequence"],
        clipped_samples=verified["clipped_samples"],
        adc_rails=(
            verified["per_frame_statistics"][0]["adc_minimum"],
            verified["per_frame_statistics"][0]["adc_maximum"],
        ),
        frozen_sync_candidates=len(d["candidates"]),
    )
    return provenance, center, d["candidates"], iq_raw


def select_clock(frames, *, diagnostics=None):
    rows = sorted(frames, key=lambda fr: fr["sample_index"])
    if diagnostics is not None:
        diagnostics.update(
            min_seeds=CLOCK_MIN_SEEDS,
            min_span_ms=CLOCK_MIN_SPAN_MS,
            nominal_hz=RATE / TICK,
            min_anchor_slots=CLOCK_MIN_ANCHOR_SLOTS,
            period_tolerance_samples=CLOCK_PERIOD_TOLERANCE,
            residual_tolerance_samples=CLOCK_RESIDUAL_SAMPLES,
            cfo_tolerance_hz=CLOCK_CFO_TOLERANCE_HZ,
            hypotheses_tested=0,
            best_group_seeds=None,
            best_group_span_ms=None,
            reason="no_refined_pairs" if not rows else "too_few_refined_pairs",
        )
    if len(rows) < CLOCK_MIN_SEEDS:
        return [], None
    if diagnostics is not None:
        diagnostics.update(best_group_seeds=0, reason="no_period_hypothesis")
    t = np.array([r["sample_index"] for r in rows])
    f = np.array([r["cfo_hz"] for r in rows])
    quality = np.array([sum(r["sync"]) for r in rows])
    found = {}
    for i in range(len(rows) - 1):
        delta = t - t[i]
        slot = np.rint(delta / TICK).astype(int)
        j = np.flatnonzero(
            (slot >= CLOCK_MIN_ANCHOR_SLOTS)
            & (abs(delta - slot * TICK) <= CLOCK_PERIOD_TOLERANCE * slot)
        )
        for k in j:
            period = delta[k] / slot[k]
            error = abs(delta - slot * period)
            inside = np.flatnonzero(
                (error <= CLOCK_RESIDUAL_SAMPLES)
                & (abs(f - (f[i] + f[k]) / 2) <= CLOCK_CFO_TOLERANCE_HZ)
            )
            best = {}
            for p in inside:
                h = slot[p]
                best[h] = max(best.get(h, p), p, key=lambda x: (quality[x], -error[x]))
            chosen = tuple(sorted(best.values()))
            span = t[chosen[-1]] - t[chosen[0]] if chosen else 0
            if diagnostics is not None:
                diagnostics["hypotheses_tested"] += 1
                span_ms = float(span) * 1_000 / RATE
                best_group = (
                    diagnostics["best_group_seeds"],
                    diagnostics["best_group_span_ms"] or 0,
                )
                if (len(chosen), span_ms) > best_group:
                    diagnostics.update(best_group_seeds=len(chosen), best_group_span_ms=span_ms)
                diagnostics["reason"] = (
                    "insufficient_coherent_seeds"
                    if diagnostics["best_group_seeds"] < CLOCK_MIN_SEEDS
                    else "insufficient_span"
                )
            if len(chosen) < CLOCK_MIN_SEEDS or span < round(RATE * CLOCK_MIN_SPAN_MS / 1_000):
                continue
            ids = np.array(chosen)
            rank = (len(chosen), float(quality[ids].sum()), -float(error[ids].sum()))
            if chosen not in found or rank > found[chosen][0]:
                found[chosen] = (rank, period, float(error[ids].max()))
    if not found:
        return [], None
    if diagnostics is not None:
        diagnostics["reason"] = "clock_found"
    primary = max(found, key=lambda ids: found[ids][0])
    disjoint = [len(alt) for alt in found if not set(primary).intersection(alt)]
    _, period, error = found[primary]
    return [rows[id] for id in primary], dict(
        period_samples=period,
        max_residual_samples=error,
        code_lock_frames=len(primary),
        largest_disjoint_rival_frames=max(disjoint, default=0),
        cfo_hz_range=[int(f[list(primary)].min()), int(f[list(primary)].max())],
        cfo_hz_median=float(np.median(f[list(primary)])),
    )


def clean_apertures(plan, clipped_samples):
    last = int(soft.burst.T.max()) + CLIP_GUARD + 1
    clean = {}
    for start, (block, shifts) in plan.items():
        windows = np.asarray((0, *shifts)) + start
        lo = np.searchsorted(clipped_samples, windows - CLIP_GUARD)
        hi = np.searchsorted(clipped_samples, windows + last)
        if np.array_equal(lo, hi):
            clean[start] = block, shifts
    return clean


def exact_late_marker_counts(rows):
    counts = Counter()
    marker_arms = ("target", "wrong_symbol", "next_carrier")
    for row in rows:
        marker = row.get("marker", {})
        for arm in marker_arms:
            proof = marker.get(arm)
            if proof and proof.get("held_bits") == 7 and proof.get("held_errors") == 0:
                counts[arm] += 1
    return {arm: counts[arm] for arm in marker_arms}


def measure(root, source):
    info, center, frames, raw = read_capture(root, source)
    primary, track = select_clock(frames)
    if not primary:
        return dict(**info, status="no_eligible_clock")
    pairs = np.frombuffer(raw, dtype="<i2").reshape(-1, 2)
    plan = soft.window_plan(
        [r["sample_index"] for r in primary], len(pairs), RATE, num_blocks=NBLOCKS
    )
    unmasked_count = len(plan)
    if info["clipped_samples"]:
        low, high = info["adc_rails"]
        clipped = np.flatnonzero(np.any((pairs == low) | (pairs == high), axis=1))
        if len(clipped) != info["clipped_samples"]:
            raise ValueError(f"rail samples disagree with the sealed verifier for {source}")
        plan = clean_apertures(plan, clipped)
    samples = soft.reference.complex_iq(pairs)
    # The frozen direct decoder used the 60 MS/s processing aperture and a separate coverage mask.
    rows, products = soft.extract(samples, primary, RATE, RATE, center=center, plan=plan)
    for row, product in zip(rows, products, strict=True):
        for index, name in ((0, "payload_hex"), (1, "next_symbol_hex"), (4, "next_carrier_hex")):
            expected = row[name]
            observed = np.packbits(product[index].real < 0, bitorder="little").tobytes().hex()
            if expected and observed != expected:
                raise ValueError(f"soft sweep failed to reproduce frozen bits in {source}")
    if not rows:
        return dict(
            **info,
            status="no_disjoint_clean_apertures",
            clock=track,
            rail_excluded_frames=unmasked_count,
        )
    if not np.isfinite(products[:, :, INDEX]).all():
        raise ValueError(f"campaign geometry missed a declared sign/exponent resource in {source}")
    indices = np.array([r["block"] for r in rows])
    blocks = np.unique(indices)
    means = np.stack([products[indices == k].real[:, :, INDEX].mean(axis=0) for k in blocks])
    lo = rows[0]["sample_index"]
    hi = rows[-1]["sample_index"] + int(soft.burst.T.max()) + 1
    return dict(
        **info,
        status="measured",
        clock=track,
        rail_excluded_frames=unmasked_count - len(rows),
        used_sample_indices=[r["sample_index"] for r in rows],
        relative_sample_interval=[lo, hi],
        nominal_hardware_sample_interval=[info["first_hardware_sample"] + z for z in (lo, hi)],
        seven_held_late_marker_matches=exact_late_marker_counts(rows),
        block_frame_counts=np.bincount(indices, minlength=NBLOCKS).tolist(),
        blocks=blocks.tolist(),
        means=means.tolist(),
    )


def permutations(samples):
    n, arms, bits = samples.shape
    masks = 1 - 2.0 * ((np.arange(2**n)[:, None] >> np.arange(n)) & 1)
    raw = (masks @ samples.reshape(n, -1)).reshape(-1, arms, bits) / n
    return raw[:, 0], abs(raw[:, 1:]).max(axis=1)


def per_burst(info):
    blocks = np.array(info["blocks"])
    values = np.asarray(info["means"])[:, :, : len(BITS)]
    halves = values[blocks < NBLOCKS // 2], values[blocks >= NBLOCKS // 2]
    if min(map(len, halves)) < 6:
        return [], None
    early, late = (h.mean(axis=0) for h in halves)
    sign = np.sign(early[0])
    controls = np.stack((abs(early[1:]).max(axis=0), abs(late[1:]).max(axis=0)))
    nominal = np.stack((early[0], late[0]))
    margins = (nominal * sign - controls).min(axis=0)
    if margins.max() <= 0:
        return [], 1.0

    early_draw, early_ctrl = permutations(halves[0])
    late_draw, late_ctrl = permutations(halves[1])
    null = np.full((len(early_draw), len(late_draw)), -np.inf)
    for k in range(len(BITS)):
        ea = abs(early_draw[:, k]) - early_ctrl[:, k]
        la = np.sign(early_draw[:, k, None]) * late_draw[None, :, k] - late_ctrl[None, :, k]
        np.maximum(null, np.minimum(ea[:, None], la), out=null)
    unadj = (null.ravel()[:, None] >= margins - 1e-12).mean(axis=0)
    adjusted = np.minimum(1.0, BURST_MAX * unadj)
    qualified = []
    for index in sorted(np.flatnonzero(margins > 0), key=lambda k: (-margins[k], k)):
        axis, bit = BITS[index]
        qualified.append(
            dict(
                axis=axis,
                bit_lsb0=bit,
                sign_value=int(sign[index] < 0),
                half_means=nominal[:, index].tolist(),
                control_max_by_half=controls[:, index].tolist(),
                margin=float(margins[index]),
                per_burst_p=float(unadj[index]),
                campaign_adjusted_p=float(adjusted[index]),
                passes=bool(adjusted[index] <= ALPHA),
            )
        )
    return qualified, float(adjusted.min())


def population(results, epoch):
    groups = {}
    indices = [BITS.index(k) for k in PREVIOUS[:-1]] + [len(BITS)]
    for info in results:
        if info["status"] != "measured":
            continue
        cell = (info["utc_bracket"][0] - epoch) // CELL_NS
        groups.setdefault(cell, []).append(np.asarray(info["means"])[:, :, indices].mean(axis=0))
    if not groups:
        return {}
    cells = np.array(sorted(groups))
    obs = np.stack([np.mean(groups[k], axis=0) for k in cells])
    macro_indices = cells // 5
    macro = np.stack([obs[macro_indices == k].mean(axis=0) for k in np.unique(macro_indices)])
    nominal = obs[:, 0]
    margin = nominal - abs(obs[:, 1:]).max(axis=1)
    macro_margin = macro[:, 0] - abs(macro[:, 1:]).max(axis=1)
    output = {}

    def adjusted_tail(yes, total):
        tail = sum(math.comb(total, k) for k in range(yes, total + 1)) / 2**total
        return min(1.0, len(PREVIOUS[:-1]) * tail)

    for j, (axis, bit) in enumerate(PREVIOUS):
        yes = int((margin[:, j] > 0).sum())
        macro_yes = int((macro_margin[:, j] > 0).sum())
        medians = [
            float(np.median(margin[h, j])) if np.any(h) else None
            for h in (cells < SPLIT_CELL, cells >= SPLIT_CELL)
        ]
        p, p_macro = adjusted_tail(yes, len(cells)), adjusted_tail(macro_yes, len(macro))
        output[f"{axis}{bit}"] = dict(
            cell_indices=cells.tolist(),
            polarity_hypothesis_from_old_bursts=0,
            positive_nominal_cells=int((nominal[:, j] > 0).sum()),
            positive_all_control_margins=yes,
            median_margin_early_late=medians,
            mean_nominal_and_controls=obs[:, :, j].mean(axis=0).tolist(),
            adjusted_p=p if bit != 31 else None,
            coarse_time_cells=len(macro),
            coarse_time_positive_margins=macro_yes,
            coarse_time_adjusted_p=p_macro if bit != 31 else None,
            passes=(
                bit != 31
                and max(p, p_macro) <= ALPHA
                and all(m is not None and m > 0 for m in medians)
            ),
            cell_margins=margin[:, j].tolist(),
        )
    return output


def write_json(path, payload):
    temp = path.with_suffix(f".{os.getpid()}.tmp")
    temp.write_text(json.dumps(payload, separators=(",", ":"), allow_nan=False) + "\n")
    temp.replace(path)


def elapsed_counts(results, epoch):
    elapsed = {}
    for r in results:
        start_minute = 5 * ((r["utc_bracket"][0] - epoch) // FIVE_MINUTES_NS)
        counts = elapsed.setdefault(start_minute, Counter())
        counts.update(
            sealed_bursts=1,
            bursts_with_any_sync=r["frozen_sync_candidates"] > 0,
            eligible_clock_bursts=r["status"] == "measured",
            split_qualified_bursts=r.get("min_campaign_p") is not None,
            used_frames=len(r.get("used_sample_indices", [])),
        )
    return elapsed


def run(root, output):
    cache = root / "soft-bits-blocks"
    cache.mkdir(exist_ok=True)
    dependency_sources = (
        Path(__file__),
        HERE / "soft_replay.py",
        Path(soft.burst.field.__code__.co_filename),
    )
    source_code = sha(b"".join(path.read_bytes() for path in dependency_sources))
    sources = sorted((root / "decoded").glob("burst-*.json"))
    if not sources or len(sources) > BURST_MAX:
        raise ValueError("campaign roster missing or larger than registered multiplicity family")
    results, report_rows = [], []
    for source in sources:
        path = cache / source.name
        prior = json.loads(path.read_bytes()) if path.exists() else {}
        if prior.get("source_code_sha256") == source_code:
            if sha(source.read_bytes()) != prior["decoded_sha256"]:
                raise ValueError(f"frozen detector changed for {source}")
            info = prior
        else:
            info = measure(root, source)
            info["source_code_sha256"] = source_code
            if info["status"] == "measured":
                info["positive_margins"], info["min_campaign_p"] = per_burst(info)
            write_json(path, info)
        results.append(info)
        report_rows.append(
            {
                **{k: v for k, v in info.items() if k != "means"},
                "block_evidence_sha256": sha(path.read_bytes()),
            }
        )
    epoch = results[0]["utc_bracket"][0]
    if results[0]["burst"] != "burst-000":
        raise ValueError("campaign time origin must be the first sealed burst")
    if len({r["stream_id"] for r in results}) != len(results):
        raise ValueError("different bursts unexpectedly reuse a hardware stream ID")
    for before, after in pairwise(results):
        if before["utc_bracket"][1] >= after["utc_bracket"][0]:
            raise ValueError("physical capture UTC brackets overlap")
    ledger = json.loads((root / "budget.json").read_bytes())
    measured = [r for r in results if r["status"] == "measured"]
    qualified = [r for r in measured if r["min_campaign_p"] is not None]
    passing = [
        dict(burst=r["burst"], **row)
        for r in qualified
        for row in r["positive_margins"]
        if row["passes"]
    ]
    doc = dict(
        predeclared_max_bursts=BURST_MAX,
        campaign_close_utc=ledger.get("closed_utc"),
        ledger_attempts=len(ledger["attempts"]),
        decoded_bursts=len(results),
        statuses=Counter(r["status"] for r in results),
        used_frames=sum(len(r["used_sample_indices"]) for r in measured),
        frames_excluded_by_rail_mask=sum(r["rail_excluded_frames"] for r in measured),
        split_qualified_bursts=len(qualified),
        qualified_with_15_to_16_blocks=sum(len(r["blocks"]) >= 15 for r in qualified),
        burst_bit_tests=len(qualified) * len(BITS),
        passing_burst_bits=passing,
        elapsed_five_minute_counts=elapsed_counts(results, epoch),
        controls=soft.ARMS,
        bit_order=BITS,
        burst_decisions=report_rows,
        replication_epoch_ns=epoch,
        old_hit_population_replication=population(results, epoch),
        orbit_used=False,
        cross_burst_clock_links=0,
    )
    write_json(output, doc)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.root, args.output)
