"""Describe the gates actually evaluated on one counter-verified 200 ms recording."""

from math import isfinite

from leo.contracts.starlink_frequency import channel_from_id_if
from tools.rooftop_burst_replay import minute_quality

SCHEMA = "leo.rooftop-minute-quality/v1"
CLOCK_REASONS = {
    "no_refined_pairs": "No refined preamble pairs reached the clock fitter.",
    "too_few_refined_pairs": "Too few refined pairs to fit a clock.",
    "no_period_hypothesis": "No candidate spacing yielded a trial period.",
    "insufficient_coherent_seeds": "Too few pairs shared one timing and frequency solution.",
    "insufficient_span": "The consistent pairs covered too short a time interval.",
    "clock_found": "A set of pairs followed the expected frame period.",
}


def metric(label, value, unit=None, detail=None):
    row = {"label": label, "value": value}
    if unit:
        row["unit"] = unit
    if detail:
        row["detail"] = detail
    return row


def stage(key, label, state, summary, *metrics):
    return dict(key=key, label=label, state=state, summary=summary, metrics=list(metrics))


def verified_gain_metrics(manifest, receipt):
    """Check scheduled gain against the native receipt and the two RFIC snapshots."""
    config = manifest["configuration"]
    mode = config["gain_mode"]
    before = manifest["attestation"]
    after = manifest["post_capture_attestation"]
    if mode not in ("manual", "slow_attack") or any(
        row.get("gain_mode") != mode for row in (receipt, before, after)
    ):
        raise ValueError("unsupported or inconsistent scheduled gain mode")
    snapshots = [row.get("hardware_gain_db") for row in (before, after)]
    if mode == "manual":
        if (config.get("manual_gain_db"), receipt.get("manual_gain_db"), *snapshots) != (30,) * 4:
            raise ValueError("manual mode requires a verified 30 dB setting")
        return [metric("Gain control", "Manual"), metric("Gain", 30, "dB")]
    if receipt.get("manual_gain_db") is not None:
        raise ValueError("slow-attack verification receipt contains a fixed gain")
    for value in snapshots:
        if value is not None and (type(value) not in (int, float) or not isfinite(value)):
            raise ValueError("invalid automatic hardware gain readback")
    return [
        metric("Gain control", "Slow-attack AGC"),
        metric("RFIC gain before capture", snapshots[0], "dB"),
        metric(
            "RFIC gain after download",
            snapshots[1],
            "dB",
            "The two readbacks bracket acquisition and download. Gain can vary during a burst.",
        ),
    ]


def build(receipt, measured, clocks, id_reads, cp, gain_metrics, *, stable_x_method=None):
    rf = minute_quality.quality(receipt, measured)
    tuning = []
    if "actual_if_hz" in receipt:
        center = receipt["actual_if_hz"]
        tuning = [
            metric("Starlink channel", channel_from_id_if(center)),
            metric("Measured IF", center / 1e6, "MHz"),
        ]
    acquisition = measured.get("acquisition", {})
    target = acquisition.get("target", {})
    best = target.get("best_coarse") or {}
    clock_fit = acquisition.get("clock", {})
    gates = acquisition.get("gates", {})
    seeds = measured["seed_count"]
    n = len(clocks)
    opportunities = sum(c["expected_slots"] for c in clocks)
    accepted = sum(c["accepted_frames"] for c in clocks)
    eligible = sum(c["eligible_frames"] for c in clocks)
    tracks = measured["tracks"]
    slots = [s for t in tracks for s in t["slots"]]
    tested = sum(s["target"] is not None for s in slots)
    controls = [v for s in slots for v in s["controls"].values()]
    assigned = sum(t["seed_count"] for t in tracks)
    full_ids = [c["confirmed_id"] for c in clocks if c["confirmed_id"] is not None]
    id_bits = [
        16 if c["confirmed_id"] is not None else 15 if c["low15"] is not None else 0 for c in clocks
    ]
    stable = sum(len(c["stable_bits"]) for c in clocks)
    words = sum(len(c["single_frame_x_words"]) for c in clocks)

    if not seeds:
        diagnosis = "No preamble pair passed the blind search."
        coarse = target.get("coarse_peaks")
        if coarse == 0:
            diagnosis = "No coarse peak passed the preamble thresholds."
        elif coarse:
            noun = "peak" if coarse == 1 else "peaks"
            diagnosis = f"{coarse} coarse {noun} passed the first check. No refined pair passed."
    elif not n:
        noun = "pair" if seeds == 1 else "pairs"
        diagnosis = f"{seeds} candidate preamble {noun} passed. No qualifying frame clock."
        if clock_fit.get("reason") in CLOCK_REASONS:
            diagnosis = f"{seeds} candidate {noun}. " + CLOCK_REASONS[clock_fit["reason"]]
        elif seeds < 12:
            diagnosis = f"{seeds} candidate {noun} passed. The clock fit requires at least 12."
    elif not accepted:
        diagnosis = "A periodic clock was found. No predicted frame start passed refinement."
    else:
        diagnosis = f"{accepted} of {opportunities} predicted frame starts passed refinement."

    stages = [
        stage(
            "capture",
            "IQ capture",
            "pass",
            "Sample counters and endpoint witness verified.",
            metric("Science samples", receipt["samples_per_rx"]),
            metric("Sample rate", receipt["sample_rate_hz"] / 1e6, "MS/s"),
            *tuning,
            *gain_metrics,
        ),
        stage(
            "rf",
            "Received power",
            "info",
            "Total digital power includes noise and interference.",
            metric("Mean ADC power", rf["power_dbfs"], "dBFS"),
            metric("Peak component", rf["peak_dbfs"], "dBFS"),
            metric("Clipped samples", rf["clipped_samples"]),
            metric(
                "Cyclic prefix above controls",
                f"{cp['positive_quarters']} / {cp['tested_quarters']} time intervals"
                if cp["tested_quarters"]
                else None,
                detail="Each 50 ms interval compares the received cyclic-prefix pattern with five "
                "displaced controls measured in that interval. This count describes when the "
                "pattern is present. Other signals can share it.",
            ),
        ),
        stage(
            "preambles",
            "Blind preamble search",
            "pass" if seeds else "stop",
            "Search for the two known preambles at their expected separation.",
            metric("Coarse peaks", target.get("coarse_peaks")),
            metric(
                "Best coarse score (sum)",
                best.get("sum"),
                detail="Normalized correlation summed over both preambles across the blind search.",
            ),
            metric("Coarse sum threshold", gates.get("coarse_min_sum")),
            metric("Individual coarse threshold", gates.get("coarse_min_each")),
            metric("Refined sum threshold", gates.get("refined_min_sum", 0.70)),
            metric("Individual refined threshold", gates.get("refined_min_each", 0.25)),
            metric("Refined pairs", seeds),
            metric("Wrong-spacing pairs", measured["seed_wrong_spacing_count"]),
        ),
        stage(
            "clock",
            "Periodic frame clock",
            "pass" if n else "stop" if seeds else "unreached",
            CLOCK_REASONS.get(
                clock_fit.get("reason"),
                "Fit candidate timing and frequency offsets to the 750 Hz frame schedule.",
            ),
            metric("Clocks found", n),
            metric("Assigned pairs", assigned),
            metric("Largest candidate group", clock_fit.get("best_group_seeds")),
            metric("Group span", clock_fit.get("best_group_span_ms"), "ms"),
            metric(
                "Median carrier offset per clock",
                ", ".join(f"{t['clock']['cfo_hz_median'] / 1000:g}" for t in tracks)
                if tracks
                else None,
                "kHz",
            ),
            metric("Minimum group size", clock_fit.get("min_seeds", 12)),
            metric("Minimum span", clock_fit.get("min_span_ms", 24), "ms"),
        ),
    ]
    frame_metrics = [
        metric("Predicted opportunities", opportunities if n else None),
        metric("Timing tested", tested if n else None),
        metric("Synchronized frames", accepted if n else None),
        metric("Control placements passed", sum(v["accepted"] for v in controls) if n else None),
        metric("Control placements tested", len(controls) if n else None),
        metric(
            "Preamble SINR (est.)",
            rf["preamble_sinr_proxy_db"],
            "dB",
            "Known-preamble energy above paired off-time controls, relative to residual energy. "
            "Uses subthreshold slots too. Residual includes interference and waveform mismatch.",
        ),
        metric("Target / off-time energy", rf["preamble_control_contrast_db"], "dB"),
    ]
    stages.append(
        stage(
            "frames",
            "Frame verification",
            "unreached"
            if not n
            else "stop"
            if not accepted
            else "pass"
            if accepted == opportunities
            else "partial",
            "Frame times and linear frequency corrections are fitted on three random frame "
            "groups and tested on the fourth."
            if measured.get("holdout", {}).get("method") == "random-frame-linear-v1"
            else "Timing trained on three quarters predicts frame starts in the fourth.",
            *frame_metrics,
        )
    )
    id_metrics = [
        metric(
            "Gated ID bits per clock",
            ", ".join(map(str, id_bits)) if n else None,
            detail="0, 15 or 16 bits per clock after ID-specific checks.",
        ),
        metric("Confirmed 16-bit IDs", ", ".join(map(str, full_ids)) or ("None" if n else None)),
    ]
    for idx, reads in enumerate(id_reads, 1):
        for mode, r in reads["reads"].items():
            status = r.get("status") or r.get("decision", {}).get("status", "untested")
            reasons = r.get("decision", {}).get("reasons", [])
            id_metrics.append(
                metric(
                    f"Clock {idx} · {mode.replace('_', ' ')}",
                    f"{r['epochs']} epochs · {status.replace('_', ' ')}",
                    detail=". ".join(reasons),
                )
            )
    stages.append(
        stage(
            "id",
            "Spacecraft ID",
            "unreached" if not n else "pass" if full_ids else "partial" if any(id_bits) else "stop",
            "Each clock has separate ID reads using seed starts and refined starts.",
            *id_metrics,
        )
    )
    stages.append(
        stage(
            "x",
            "X coordinate",
            "unreached" if not accepted else "pass" if words else "partial" if stable else "stop",
            "Repeated-bit tests and single-frame word checks use separate criteria.",
            metric("Frames eligible for repeated-bit tests", eligible if n else None),
            metric(
                "Stable X bits per clock",
                ", ".join(str(len(c["stable_bits"])) for c in clocks) if n else None,
                detail="Each estimator learns a bit value from training frames. Across all three "
                "random splits, every held-out fold must favor that value over all three controls. "
                "Each placement also has a multiple-testing check across bits, estimators and "
                "clocks. Qualifying estimators agree on the value."
                if stable_x_method == "random-frame-stable-x-v1"
                else "64 possible positions per clock. Qualifying estimators agree on the value.",
            ),
            metric(
                "Frames passing record markers",
                sum(c["record_marker_passes"] for c in clocks) if n else None,
            ),
            metric(
                "Frames passing X phase check",
                sum(c["x_phase_passes"] for c in clocks) if n else None,
            ),
            metric("Complete 64-bit X words", words if n else None),
        )
    )
    return dict(
        schema=SCHEMA,
        manifest_sha256=receipt["source_capture_sha256"],
        rf_dbfs=rf["power_dbfs"],
        preamble_sinr_db=rf["preamble_sinr_proxy_db"],
        seed_pairs=seeds,
        diagnosis=diagnosis,
        stages=stages,
        rf=rf,
        cyclic_prefix=cp,
        acquisition=acquisition or None,
    )
