"""Combine signed XYZ resource projections on two verified rooftop frame clocks."""

import argparse
import hashlib
import json
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np
from scipy import fft

from leo.analysis.starlink.interior_waveform import RATE, SPACING, TRIM, convert

REPORTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPORTS / "2026_11_29_v065_fixed_xyz"))
import burst_replay as burst  # noqa: E402
import reference_replay as reference  # noqa: E402

VERIFIER = REPORTS / "2026_11_29_v065_rooftop/verify_rooftop.py"
ROOF = Path("/srv/bulk/leo/research/20261129-radio20-v065-xyz")
PASSBAND = Path("/srv/bulk/leo/wideband-fixed-v065/evidence/plots")
PANELS = (("baseline-50m", 50_000_000, 50_000_000), ("channel2-60m", RATE, burst.WIDTH))
ARMS = ("nominal", "next_symbol", "time_342us", "time_620us", "next_carrier")
OFFSETS = tuple(round(t * 1e-6 * RATE) for t in (342.1, 620.3))
NUM_BLOCKS = 12
CONTRAST_ARMS = slice(1, 4)


def read_rooftop(directory, rate, width):
    receipt = json.loads(
        subprocess.check_output([sys.executable, str(VERIFIER), str(directory)], text=True)
    )
    if (
        receipt["schema"] != "spf.fixed-highrate-verification/v1"
        or not receipt["verified"]
        or not receipt["consecutive_hardware_counters"]
        or not receipt["unclipped"]
        or (receipt["sample_rate_hz"], receipt["requested_if_hz"], receipt["rf_bandwidth_hz"])
        != (rate, burst.IF_HZ, width)
        or receipt["samples_per_rx"] != rate // 20
        or receipt["frames"] != 2
        or len(receipt["iq_sha256"]) != 2
    ):
        raise ValueError(f"unexpected 50 ms fixed-rate capture at {directory}")
    chunks = []
    for i, expected in enumerate(receipt["iq_sha256"]):
        raw = (directory / f"frame-{i:04d}.ci16").read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected or len(raw) != rate // 10:
            raise ValueError(f"IQ changed after capture verification at {directory}")
        chunks.append(reference.complex_iq(np.frombuffer(raw, dtype="<i2").reshape(-1, 2)))
    return np.concatenate(chunks), receipt


def track(raw, rate, width):
    """Use only PSS and SSS to identify starts and local CFO on one folded clock."""
    sss = burst.axis_model("X")[1]
    clock, subbands = burst.find_clock(raw[None], rate, burst.CENTER_BIN * SPACING, width, sss)
    samples = raw if rate == RATE else convert(raw, rate, 0, width)
    frames = []
    if clock is not None:
        refs = burst.sync_templates(sss, burst.CENTER_BIN, width)
        for tick in clock.slot_samples:
            prediction = round(tick * RATE / burst.SOURCE_RATE) - TRIM
            local = burst.refine_slot(samples[None], refs, prediction, clock.cfo_hz)
            if local is None:
                continue
            _, start, cfo, sync = local
            if min(sync) >= 0.25 and sum(sync) >= 0.70:
                frames.append(dict(sample_index=start, cfo_hz=cfo, sync=sync))
    return samples, frames, subbands


def window_plan(starts, nsamples, rate, *, num_blocks=NUM_BLOCKS, aperture=None):
    """Keep each frame's complete extraction and both displacement controls in its block."""
    edges = np.linspace(0, nsamples, num_blocks + 1, dtype=int)
    # The 5:6 conversion has at most 29 output samples of FIR support on each side.
    radius = 0 if rate == RATE else 32
    first, last = (0, int(burst.T.max())) if aperture is None else aperture
    plan = {}
    occupied = []
    for start in sorted(starts):
        block = int(np.searchsorted(edges, start, side="right") - 1)
        if not 0 <= block < num_blocks:
            continue
        for direction in (1, -1):
            shifts = tuple(direction * offset for offset in OFFSETS)
            apertures = [
                (start + lag + first - radius, start + lag + last + radius + 1)
                for lag in (0, *shifts)
            ]
            block_left, block_right = edges[block : block + 2]
            if not all(block_left <= left < right <= block_right for left, right in apertures):
                continue
            if any(a < d and c < b for a, b in apertures for c, d in occupied):
                continue
            plan[start] = (block, shifts)
            occupied.extend(apertures)
            break
    return plan


def extract(
    samples, frames, rate, width, *, center=burst.CENTER_BIN, num_blocks=NUM_BLOCKS, plan=None
):
    """Measure equalized real soft symbols at the nominal and displaced resources."""
    if plan is None:
        plan = window_plan(
            [row["sample_index"] for row in frames], len(samples), rate, num_blocks=num_blocks
        )
    models = [burst.field_model(axis, center, width) for axis in "XYZ"]
    rows, values = [], []
    for frame in frames:
        start = frame["sample_index"]
        if start not in plan:
            continue
        block, shifts = plan[start]
        cfo = frame["cfo_hz"]

        nominal, symbol, carrier = np.concatenate(
            [burst.field(samples, start, cfo, m) for m in models], axis=1
        )
        off = [
            np.concatenate([burst.field(samples, start + shift, cfo, m)[0] for m in models])
            for shift in shifts
        ]
        rows.append(dict(**frame, block=block, shifts=shifts))
        values.append(np.asarray([nominal, symbol, *off, carrier]))
    return rows, np.asarray(values, dtype=complex).reshape(-1, len(ARMS), 192)


def block_means(values, block_indices):
    indices = np.asarray(block_indices, dtype=int)
    blocks = np.unique(indices)
    means = [values[indices == k].mean(axis=0) for k in blocks]
    return blocks, np.asarray(means, dtype=float).reshape(-1, len(ARMS), 192)


def margins(halves):
    """Select a sign from the early half and retain its weaker held-out margin."""
    sign = np.sign(halves[..., 0, 0, :])
    rivals = abs(halves[..., :, CONTRAST_ARMS, :]).max(axis=-2)
    return (halves[..., :, 0, :] * sign[..., None, :] - rivals).min(axis=-2)


def inference(blocks, means):
    if (
        np.count_nonzero(blocks < NUM_BLOCKS // 2) < 2
        or np.count_nonzero(blocks >= NUM_BLOCKS // 2) < 2
    ):
        return [], None
    supported = np.isfinite(means[:, :4]).all(axis=(0, 1))
    tested = np.flatnonzero(supported)
    if not len(tested):
        return [], None
    values = means[:, :4, supported]
    halves = (blocks < NUM_BLOCKS // 2, blocks >= NUM_BLOCKS // 2)
    observed = np.stack([values[half].mean(axis=0) for half in halves])
    score = margins(observed)

    # Use common signs across all arms and bit locations in a contiguous time block.
    signs = 1 - 2.0 * ((np.arange(2 ** len(blocks))[:, None] >> np.arange(len(blocks))) & 1)
    null_means = np.stack(
        [
            (signs[:, half] @ values[half].reshape(half.sum(), -1)).reshape(-1, 4, len(tested))
            / half.sum()
            for half in halves
        ],
        axis=1,
    )
    null_maximum = margins(null_means).max(axis=1)
    adjusted = np.minimum(1.0, len(PANELS) * (null_maximum[:, None] >= score - 1e-12).mean(axis=0))
    consistent = observed[0, 0] * observed[1, 0] > 0
    carrier = means[:, -1]
    carrier_halves = np.stack([carrier[h].mean(axis=0) for h in halves])
    bit_rows = [
        {
            "axis": "XYZ"[j // 64],
            "bit_lsb0": int(j % 64),
            "hypothesis": int(observed[0, 0, i] < 0),
            "halves_agree": bool(consistent[i]),
            "nominal_halves": observed[:, 0, i].tolist(),
            "control_halves": observed[:, 1:, i].T.tolist(),
            "next_carrier_halves": (
                carrier_halves[:, j].tolist() if np.isfinite(carrier_halves[:, j]).all() else None
            ),
            "margin": float(score[i]),
            "adjusted_p": float(adjusted[i]),
            "passes": bool(score[i] > 0 and adjusted[i] <= 0.05),
        }
        for i, j in enumerate(tested)
    ]
    return bit_rows, null_maximum


def prefix_lengths(tested):
    lengths = {}
    for axis in "XYZ":
        passed = {r["bit_lsb0"] for r in tested if r["axis"] == axis and r["passes"]}
        lengths[axis] = next((63 - j for j in range(63, -1, -1) if j not in passed), 64)
    return lengths


def replication_check(rates):
    first, second = (rates[key]["decisions"] for key, _, _ in PANELS)
    comparisons = []
    for discovery, held, rate in ((first, second, 50), (second, first, 60)):
        held_bits = {(r["axis"], r["bit_lsb0"]): r for r in held}
        for hit in (r for r in discovery if r["passes"]):
            other = held_bits.get((hit["axis"], hit["bit_lsb0"]))
            if other is None:
                continue
            agrees = other["halves_agree"] and other["hypothesis"] == hit["hypothesis"]
            comparisons.append(
                dict(
                    discovery_rate_msps=rate,
                    axis=hit["axis"],
                    bit_lsb0=hit["bit_lsb0"],
                    opposite_capture_halves_match=agrees,
                    opposite_capture_margin=other["margin"],
                    opposite_capture_adjusted_p=other["adjusted_p"],
                    passes_both=agrees and other["passes"],
                )
            )
    return comparisons


def project_public(raw, rate, width, profile):
    if not profile["matched_tone_relative_rx_response"] or (
        profile["sample_rate_hz"],
        profile["rx_lo_hz"],
    ) != (rate, burst.IF_HZ):
        raise ValueError("matched relative amplitude must describe the selected capture geometry")
    freq, db = np.array(sorted((p["offset_hz"], p["response_db"]) for p in profile["points"])).T
    if min(np.diff(freq)) <= 0 or max(np.diff(freq)) > profile["maximum_interpolation_gap_hz"]:
        raise ValueError("unexpected calibration sweep spacing")
    iq = reference.complex_iq(reference.project_ci16(raw, rate, width))
    grid = fft.fftfreq(len(iq), 1 / rate)
    response = np.power(10, np.interp(grid, freq, db, left=-np.inf, right=-np.inf) / 20)
    return fft.ifft(fft.fft(iq) * response.astype("float32"))


def public_score(rows, values, epochs, reference_words):
    matches = [
        (k, i)
        for k, toa in epochs.items()
        for i, row in enumerate(rows)
        if abs(row["sample_index"] / RATE - toa) <= reference.MATCH_S
    ]
    if (
        len({k for k, _ in matches}) != len(matches)
        or len({i for _, i in matches}) != len(matches)
        or not matches
    ):
        raise ValueError("missing or ambiguous public timing match")
    keys, indices = zip(*sorted(matches), strict=True)
    truth_words = np.array(
        [struct.unpack("<3Q", reference_words[k]) for k in keys], dtype=np.uint64
    )
    bits = np.arange(64, dtype=np.uint64)
    truth = ((truth_words[..., None] >> bits) & 1).astype(bool).reshape(-1, 192)
    observations = values[np.asarray(indices)].real
    pooled = observations.mean(axis=0)
    stable = np.all(truth == truth[0], axis=0)
    word_bounds = np.stack((truth_words.min(axis=0), truth_words.max(axis=0)))
    # With same sign on each axis, the unsigned word traverses a consecutive range.
    if np.any((word_bounds[0] >> 63) != (word_bounds[1] >> 63)):
        raise ValueError("public position range crosses zero")
    interval_stable = np.equal(
        word_bounds[0, :, None] >> bits, word_bounds[1, :, None] >> bits
    ).reshape(-1)
    nominal = observations[:, 0]
    errors = (observations < 0) != truth[:, None, :]
    signed = nominal * np.where(truth, -1, 1)
    separation = abs(pooled[0]) - abs(pooled[CONTRAST_ARMS]).max(axis=0)

    def group(mask):
        pooled_matches = (pooled < 0)[None, :, :] == truth[:, None, :]
        return dict(
            bit_count=int(mask.sum()),
            pooled_bit_matches_over_frames_per_arm=pooled_matches[:, :, mask]
            .sum(axis=(0, 2))
            .tolist(),
            correctly_decoded_nominal_frame_bits=int((~errors[:, 0, mask]).sum()),
            mean_abs_pooled_nominal=float(abs(pooled[0, mask]).mean()) if mask.any() else None,
            mean_frame_truth_aligned_nominal=float(signed[:, mask].mean()) if mask.any() else None,
            positive_pooled_nominal_margins=int(np.count_nonzero(separation[mask] > 0)),
        )

    return dict(
        frames=list(keys),
        rf_sample_span_ms=(max(epochs[k] for k in keys) - min(epochs[k] for k in keys)) * 1000,
        frame_errors_per_arm=errors.sum(axis=(0, 2)).tolist(),
        interval_constant=group(interval_stable),
        sampled_constant_only=group(stable & ~interval_stable),
        changes_between_annotated_frames=group(~stable),
        interval_fixed_prefix_bits={
            axis: next((63 - b for b in range(63, -1, -1) if not interval_stable[i * 64 + b]), 64)
            for i, axis in enumerate("XYZ")
        },
    )


def run(args):
    output = dict(arms=ARMS, rates={}, orbit_used=False)
    profiles = {}
    for key, rate, width in PANELS:
        path = args.passband / f"{rate // 1_000_000}m/passband.json"
        profiles[key] = json.loads(path.read_text())
        raw, receipt = read_rooftop(args.rooftop / key, rate, width)
        samples, frames, subbands = track(raw, rate, width)
        rows, products = extract(samples, frames, rate, width)
        blocks, mean = block_means(products.real, [r["block"] for r in rows])
        bit_rows, null = inference(blocks, mean)
        alt = 1 - 2 * np.random.default_rng(51).integers(0, 2, size=192)
        _, alt_null = inference(blocks, mean * alt)
        guarded_edges = [
            profiles[key]["minus_3db_edges"][side]["frequency_hz"] for side in ("left", "right")
        ]
        axis_centers = [
            burst.field_model(axis, burst.CENTER_BIN, width)["offsets"][:64] for axis in "XYZ"
        ]
        cfo = [row["cfo_hz"] for row in rows]
        in_passband = (
            {
                axis: np.where(
                    (offsets + burst.IF_HZ + min(cfo) >= guarded_edges[0])
                    & (offsets + burst.IF_HZ + max(cfo) <= guarded_edges[1])
                )[0].tolist()
                for axis, offsets in zip("XYZ", axis_centers, strict=True)
            }
            if cfo
            else {}
        )
        output["rates"][key] = dict(
            source_capture_sha256=receipt["source_capture_sha256"],
            iq_sha256=receipt["iq_sha256"],
            capture_first_counter=receipt["first_sample_sequence"],
            capture_end_counter=receipt["end_sample_sequence"],
            passband_sha256=reference.sha256_file(path),
            sample_rate_hz=rate,
            projected_clock_hz=RATE,
            sync_subbands=subbands,
            sync_candidates=len(frames),
            used_frames=rows,
            block_counts=np.bincount([r["block"] for r in rows], minlength=NUM_BLOCKS).tolist(),
            observed_bits_inside_measured_3db_edges=in_passband,
            tested_bits=len(bit_rows),
            passed_bits=sum(r["passes"] for r in bit_rows),
            prefix_lengths=prefix_lengths(bit_rows),
            fixed_mask_null_max_abs_change=(
                None if null is None else float(np.max(abs(null - alt_null)))
            ),
            decisions=bit_rows,
        )

    output["cross_capture_checks"] = replication_check(output["rates"])
    # Freeze rooftop decisions before the reference annotations enter.
    rooftop_json = json.dumps(output, sort_keys=True, allow_nan=False)
    output["blind_rooftop_decisions_sha256"] = hashlib.sha256(rooftop_json.encode()).hexdigest()
    raw, digest = reference.nd.load_samples(args.public_iq, "ci16", 0, None)
    if digest != reference.PUBLIC_SHA:
        raise ValueError("expected the published UT exemplar250-257 IQ")
    raw *= np.exp(
        -2j * np.pi * burst.CENTER_BIN * SPACING * np.arange(len(raw)) / reference.SOURCE_RATE
    ).astype("complex64")
    annotated = json.loads(args.public_iq.with_name("sliceInfo.json").read_text())["frameSet"]
    epochs = dict(zip(annotated["index"], annotated["toa_s"], strict=True))
    truth = json.loads(reference.REFERENCE.read_text())["ut_reference"]
    if any(r["failed_code5_parity_checks"] or r["directory_bytes"] != 24 for r in truth):
        raise ValueError("public annotations must describe valid 24-byte Code 5 records")
    words = {r["frame"]: struct.pack("<3d", *r["position_ecef_m"]) for r in truth}
    output["public"] = dict(
        source_sha256=digest,
        frame_annotations_sha256=reference.sha256_file(args.public_iq.with_name("sliceInfo.json")),
        full_band_reference_sha256=reference.sha256_file(reference.REFERENCE),
        projections={},
    )
    for key, rate, width in PANELS:
        projected = project_public(raw, rate, width, profiles[key])
        samples, frames, subbands = track(projected, rate, width)
        rows, products = extract(samples, frames, rate, width)
        output["public"]["projections"][key] = dict(
            sync_candidates=len(frames),
            used_frames=len(rows),
            sync_subbands=subbands,
            **public_score(rows, products, epochs, words),
        )
    args.output.write_text(json.dumps(output, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("public_iq", type=Path)
    parser.add_argument("--rooftop", type=Path, default=ROOF)
    parser.add_argument("--passband", type=Path, default=PASSBAND)
    parser.add_argument("--output", type=Path, required=True)
    run(parser.parse_args())
