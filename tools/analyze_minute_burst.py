#!/usr/bin/env python3
"""Publish timing, ID and held-out position-bit and velocity fits for a verified rooftop window."""

import argparse
import hashlib
import importlib
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
if __name__ == "__main__":
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    os.environ["MKL_NUM_THREADS"] = "1"
    os.environ.setdefault("OMP_NUM_THREADS", "4")

from tools.rooftop_burst_replay import (  # noqa: E402
    fullsamp_publication,
    minute_fields,
    minute_pyramid,
    minute_quality,
    recovery_report,
    recovery_sync,
    stable_x_random,
    sync,
    velocity_prior,
    xy_motion,
)
from tools.rooftop_burst_replay.payload import FractionalFields, fields, wide  # noqa: E402
from tools.rooftop_burst_replay.render import (  # noqa: E402
    render_frequency_fits,
    render_sync,
    render_xy_motion,
)
from tools.rooftop_burst_replay.velocity_plots import render_velocity_prior  # noqa: E402

XY_METHOD = "random-frame-xy-motion-v1"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write(path, obj):
    path.write_text(json.dumps(obj, allow_nan=False, sort_keys=True, indent=2) + "\n")


def stable_calls(window):
    calls = {}
    for method, arms in window["methods"].items():
        for row in arms["target"]:
            calls.setdefault(row["bit"], {}).setdefault(row["value"], []).append(method)
    return [
        dict(bit=bit, value=value, methods=methods)
        for bit, choices in sorted(calls.items(), reverse=True)
        if len(choices) == 1
        for value, methods in choices.items()
    ]


LABELS = {
    "fullsamp.json": "FULLSAMP02 primary spacecraft ID and X/Y motion results",
    "fullsamp-bits.png": "FULLSAMP02 spacecraft ID and supported X/Y bits by clock",
    "fullsamp-layout-id.json": "FULLSAMP02 strict-clock layout ID evidence and controls",
    "fullsamp-layout-id.png": "FULLSAMP02 strict-clock layout ID signs",
    "fullsamp-joint-id.json": "FULLSAMP02 strict-clock whole-word ID evidence and controls",
    "fullsamp-joint-id.png": "FULLSAMP02 strict-clock whole-word ID signs",
    "allocation-header.json": "Later coded header blocks, reciprocal generator checks and controls",
    "allocation-header.png": "Four-byte later header decisions by frame",
    "header-fragments.json": "Additional later-header bits, source masks and controls",
    "header-fragments.png": "Additional later-header bits by frame and wire byte",
    "position-bit-sources.png": "Per-frame X/Y bit sources and withheld conflicts",
    "layout-evidence.json": "Marker-selected directory lengths and conditional field measurements",
    "direct-layout-evidence.json": "Directory markers on direct frame starts and duplicate links",
    "donor-evidence.json": "Random-frame ID evidence and causal orbits for same-channel peers",
    "quality.json": "Capture, RF, synchronization and payload quality metrics",
    "overview.png": "Frame synchronization and control placements",
    "random-linear-fits.png": "Random-frame and full-window frequency fits",
    "synchronization.json": "Timing, Doppler estimates and per-frame control scores",
    "stable-x-random.json": "Stable X signs on randomly held-out frames and matched controls",
    "bits.png": "Measured ID and X signs with phase confidence",
    "consistency.png": "Per-frame agreement with bit calls learned on other random folds",
    "motion.png": "X motion predictions on randomly held-out frames",
    "frames.csv": "Frame slots, gates, per-bit measurements and X amplitude ranks",
    "id.json": "Spacecraft number decisions on integer and refined starts",
    "fits.json": "X motion fits and random-frame control scores",
    "xy-motion.png": "X and Y bit agreement on randomly held-out frames",
    "xy-motion.json": "Random-frame X and Y motion analysis",
    "velocity-bits.png": "All 64 X and Y bits · held RF support",
    "velocity-folds.png": "X and Y velocity · random folds and quality checks",
    "velocity-prior.json": "All-64 position bits and velocity fit",
    "recovery-sync.json": "Strict, weaker and folded frame evidence with false-placement controls",
    "recovery-frames.csv": "All frame slots · ID, X, Y and Z tone evidence and coverage",
    "recovery-bits.png": "Measured ID, X, Y and Z tones across all frame slots",
    "recovery-held.png": "Joint fit and FULLSAMP01 · same held tones by X/Y bit",
    "parity-modulation.png": "Binary modulation on OFDM symbol 3 and matched controls",
    "shoulder-z.json": "Z shoulder tones, received frequencies and matched preamble controls",
    "shoulder-z.png": "Conditional Z shoulder measurements by frame",
    "layout-signature.json": "Proposed directory lengths, conditional field signs and six controls",
    "layout-signature.png": "Direct RF signs at proposed directory placements",
    "layout-grammar.json": (
        "Single-frame directory decisions, margins, controls and conditional signs"
    ),
    "layout-grammar.png": "Direct field signs from single-frame alternate directory candidates",
    "layout-grammar-motion.png": "Changing X signs on held carriers at 24 and 32 bytes",
    "layout-id.json": "Pooled ID candidates across directory lengths, random halves and controls",
    "joint-id.json": "Full-word spacecraft ID checks on missing bit positions",
    "joint-id.png": "Direct bit evidence for the additional spacecraft ID candidate",
    "layout-id.png": (
        "Pooled spacecraft ID evidence in six random frame halves and displaced controls"
    ),
    "layout-signature-motion.png": "Two RF readouts compared with held X and Y motion predictions",
    "recovery-spectrum.png": "Verified tuning and visible ID, X, Y and Z frequency map",
    "recovery.json": "Frame recovery, tuning and per-field evidence",
}


def publish_xy_clock(staging, source, number, result):
    stem = f"clock-{number:02d}-xy-motion"
    write(
        staging / f"{stem}.json",
        {
            **result,
            "schema": "leo.rooftop-xy-motion-clock/v1",
            "method": XY_METHOD,
            "manifest_sha256": source["manifest_sha256"],
            "clock": number,
        },
    )
    render_xy_motion(staging / f"{stem}.png", source, number, result)
    compact = {k: result[k] for k in ("status", "eligible_frames", "reason") if k in result}
    compact["axes"] = {
        axis: {
            key: values[key]
            for key in (
                "midpoint_m",
                "velocity_mps",
                "bands",
                "consensus_supported_bits",
                "consensus_changing_bits",
                "consensus_moving_only_bits",
            )
        }
        for axis, values in result["axes"].items()
    }
    return compact


def publish_velocity_clock(staging, source, number, result):
    write(
        staging / f"clock-{number:02d}-velocity-prior.json",
        {
            **result,
            "schema": velocity_prior.SCHEMA,
            "method": velocity_prior.METHOD,
            "algorithm_name": velocity_prior.ALGORITHM_NAME,
            "clock": number,
            "manifest_sha256": source["manifest_sha256"],
        },
    )
    render_velocity_prior(staging, source, number, result)
    compact = {
        k: result[k] for k in ("status", "clean_frames", "eligible_frames", "reason") if k in result
    }
    compact["axes"] = {
        axis: {
            **{
                key: values[key]
                for key in (
                    "consensus_supported_bits",
                    "consensus_changing_bits",
                    "primary_exact_64",
                    "velocity_mps",
                    "quality",
                )
            },
            "lower_supported_bits": sum(b < 37 for b in values["consensus_indices"]["supported"]),
            "reproducible_bits": len(values["reproducible_indices"]["supported"]),
            "reproducible_changing_bits": len(values["reproducible_indices"]["changing"]),
        }
        for axis, values in result["axes"].items()
    }
    return compact


def publish_velocity_index(staging, source, clocks):
    measured = [c for c in clocks if c["velocity_prior"]["status"] == "analyzed"]
    summary = dict(
        method=velocity_prior.METHOD,
        algorithm_name=velocity_prior.ALGORITHM_NAME,
        status="measured" if measured else "insufficient_data" if clocks else "no_clock",
        measured_clocks=len(measured),
        supported_by_clock=[
            dict(
                clock=c["clock"],
                **{
                    axis.lower(): values["consensus_supported_bits"]
                    for axis, values in c["velocity_prior"]["axes"].items()
                },
            )
            for c in measured
        ],
    )
    if not clocks:
        render_velocity_prior(staging, source, None, None)
    entries = []
    for c in clocks:
        prefix = f"clock-{c['clock']:02d}-velocity"
        entries.append(
            dict(
                clock=c["clock"],
                status=c["velocity_prior"]["status"],
                json=f"{prefix}-prior.json",
                bits_png=f"{prefix}-bits.png",
                folds_png=f"{prefix}-folds.png",
            )
        )
    write(
        staging / "velocity-prior.json",
        {
            "schema": "leo.rooftop-velocity-prior/v1",
            "manifest_sha256": source["manifest_sha256"],
            **summary,
            "prior": velocity_prior.prior_metadata(),
            "clocks": entries,
            **(
                {"bits_png": "velocity-bits.png", "folds_png": "velocity-folds.png"}
                if not clocks
                else {}
            ),
        },
    )
    return summary


def analyze(burst, staging, pairs, source, receipt, gain_metrics):
    iq = pairs[:, 0].astype("float32") + 1j * pairs[:, 1].astype("float32")
    direct = {}
    measured = sync.recover(iq, source, diagnostics=True, direct=direct)
    acquisition = measured.pop("acquisition")
    tracks = measured["tracks"]
    render_sync(staging / "overview.png", source, measured)
    render_frequency_fits(staging / "random-linear-fits.png", source, measured)
    write(staging / "synchronization.json", {"source": source, "synchronization": measured})
    stable, clocks, id_reads, originals = {}, [], [], []
    burst_key = Path(source["path"]).name
    reader = narrow = None
    if tracks or direct.get("target") or len(iq) >= recovery_sync.MIN_TICKS * sync.TICK:
        reader = FractionalFields(iq, pairs, source, burst)
    if tracks:
        narrow = wide.virtual_receiver(iq, source["center_hz"], wide.mr.RATE, wide.mr.SYNC_BW)
        for n, track in enumerate(tracks, start=1):
            data = minute_fields.read_track(reader, track, source["sample_rate_hz"])
            ident = minute_fields.number_decision(narrow, track, burst=burst_key, track_number=n)
            id_reads.append(ident)
            legacy = xy_motion.analyze(burst_key, n, data)
            clock = minute_fields.track_products(staging, n, track, data, ident, xy_motion=legacy)
            clock["xy_motion"] = publish_xy_clock(staging, source, n, legacy)
            baseline = velocity_prior.analyze(data, legacy)
            clock["velocity_prior"] = publish_velocity_clock(staging, source, n, baseline)
            originals.append((data, baseline, ident))
            stable[str(n)] = stable_x_random.infer_random(
                burst_key,
                n,
                data["eligible"].nonzero()[0],
                data["evidence"],
                source["manifest_sha256"],
                times=data["times"][data["eligible"]],
                clock_count=len(tracks),
            )
            clock["stable_bits"] = stable_calls(stable[str(n)])
            clocks.append(clock)
    cp = minute_quality.cp_quality(iq, sample_rate_hz=source["sample_rate_hz"])
    recovery = recovery_report.publish(
        staging, burst, source, iq, reader, tracks, originals, cp, narrow, direct
    )
    primary = fullsamp_publication.publish(staging, source, recovery, len(tracks))
    quality = minute_pyramid.build(
        receipt,
        {**measured, "acquisition": acquisition},
        clocks,
        id_reads,
        cp,
        gain_metrics,
        stable_x_method=stable_x_random.METHOD,
    )
    write(staging / "quality.json", quality)
    write(
        staging / "stable-x-random.json",
        {
            "method": stable_x_random.METHOD,
            "scope": "Random whole-frame folds per clock, bit, placement and estimator.",
            "clocks": stable,
        },
    )
    supported = [
        dict(
            clock=c["clock"],
            **{
                axis.lower(): result["bands"]["fit"]["moving"]["supported_bits"]
                for axis, result in c["xy_motion"]["axes"].items()
            },
        )
        for c in clocks
        if c["xy_motion"]["status"] == "analyzed"
    ]
    xy_summary = dict(
        method=XY_METHOD,
        status="measured" if supported else "insufficient_data" if clocks else "no_clock",
        measured_clocks=len(supported),
        supported_by_clock=supported,
    )
    if not clocks:
        render_xy_motion(staging / "xy-motion.png", source, None, None)
    write(
        staging / "xy-motion.json",
        {
            "schema": "leo.rooftop-xy-motion/v1",
            "manifest_sha256": source["manifest_sha256"],
            **xy_summary,
            "clocks": [
                {
                    "clock": c["clock"],
                    "status": c["xy_motion"]["status"],
                    "json": f"clock-{c['clock']:02d}-xy-motion.json",
                    "png": f"clock-{c['clock']:02d}-xy-motion.png",
                }
                for c in clocks
            ],
        },
    )
    velocity_summary = publish_velocity_index(staging, source, clocks)
    artifacts = []
    for path in sorted(staging.iterdir()):
        suffix = path.name.split("-", 2)[2] if path.name.startswith("clock-") else path.name
        artifacts.append(
            dict(
                name=path.name,
                label=(
                    f"Clock {int(path.name.split('-')[1])} · {LABELS[suffix]}"
                    if path.name.startswith("clock-")
                    and suffix.startswith(
                        (
                            "fullsamp-",
                            "allocation-header",
                            "header-fragments",
                            "xy-motion.",
                            "velocity-",
                            "recovery",
                            "layout-evidence",
                            "layout-signature",
                            "layout-grammar",
                            "layout-id",
                            "joint-id",
                            "parity-modulation",
                            "shoulder-z",
                        )
                    )
                    else LABELS[suffix]
                ),
                kind=path.suffix[1:],
                sha256=digest(path),
                byte_count=path.stat().st_size,
            )
        )
    return dict(
        schema="leo.rooftop-minute-analysis/v1",
        algorithm_name=primary["algorithm_name"],
        fullsamp=primary,
        source=source,
        status="analyzed" if tracks else "no_clock",
        reason="Fractional timing and displaced controls evaluated."
        if tracks
        else "No periodic frame clock passed the acquisition checks.",
        clock_count=len(clocks),
        accepted_frames=sum(c["accepted_frames"] for c in clocks),
        eligible_frames=sum(c["eligible_frames"] for c in clocks),
        confirmed_ids=sorted({c["confirmed_id"] for c in clocks if c["confirmed_id"] is not None}),
        stable_x_bits=sum(len(c["stable_bits"]) for c in clocks),
        xy_motion=xy_summary,
        velocity_prior=velocity_summary,
        recovery=recovery,
        clocks=clocks,
        artifacts=artifacts,
    )


def verify_report(output, source):
    report = json.loads((output / "summary.json").read_bytes())
    seal = json.loads((output / "sha256.json").read_bytes())
    assets = {r["name"]: r for r in report["artifacts"]}
    if (
        report["source"] != source
        or report["schema"] != "leo.rooftop-minute-analysis/v1"
        or set(assets) | {"summary.json"} != set(seal)
        or set(seal) | {"sha256.json"} != {p.name for p in output.iterdir()}
        or any((output / k).is_symlink() or digest(output / k) != v for k, v in seal.items())
        or any(
            row["sha256"] != seal[name] or row["byte_count"] != (output / name).stat().st_size
            for name, row in assets.items()
        )
    ):
        raise ValueError("existing report differs from the verified recording or artifact seal")
    return report


def run(burst, output, *, allow_development=False, station_root=None):
    burst, output = Path(burst).resolve(), Path(output).resolve()
    if (
        output.is_relative_to(burst)
        or burst.is_relative_to(output)
        or output.is_relative_to("/mnt/qnap01")
    ):
        raise ValueError("use a local report directory outside the recording")
    receipt_path = burst / "verified.json"
    if receipt_path.is_file() and json.loads(receipt_path.read_bytes()).get("schema") in {
        "spf.fixed-burst-profile-verification/v1",
        "spf.fixed-direct-async-verification/v1",
    }:
        from tools.analyze_rooftop_profile import run as analyze_profile

        options = {}
        if allow_development:
            options["allow_development"] = True
        if station_root is not None:
            options["station_root"] = station_root
        return analyze_profile(burst, output, **options)
    pairs, source = fields.read_science(burst)
    raw = (burst / "capture.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != source["manifest_sha256"]:
        raise ValueError("capture manifest changed during analysis")
    raw_receipt = (burst / "verified.json").read_bytes()
    if hashlib.sha256(raw_receipt).hexdigest() != source["verified_sha256"]:
        raise ValueError("recording verification receipt changed during analysis")
    receipt = json.loads(raw_receipt)
    gain_metrics = minute_pyramid.verified_gain_metrics(json.loads(raw), receipt)
    if output.exists():
        return verify_report(output, source)
    output.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(prefix=".minute-analysis-", dir=output.parent) as tmp:
        staging = Path(tmp) / "report"
        staging.mkdir()
        report = analyze(burst, staging, pairs, source, receipt, gain_metrics)
        write(staging / "summary.json", report)
        write(staging / "sha256.json", {p.name: digest(p) for p in staging.iterdir()})
        try:
            staging.rename(output)
        except OSError:
            if not output.is_dir():
                raise
            return verify_report(output, source)
    return report


def runtime_files():
    # Stage the profile dispatcher and its transitively imported readers. Only replaying
    # a long profile opens its external, pinned firmware verifier.
    importlib.import_module("tools.analyze_rooftop_profile")
    paths = {Path(__file__).resolve(), ROOT / "reports/2026_11_29_rooftop_motion_fit/grid.cc"}
    paths.add(recovery_report.donor_orbit.SITE)
    module_dir = Path(velocity_prior.__file__).parent
    paths.update(
        module_dir / name
        for name in (
            "velocity_scores.cc",
            "velocity_marginals.json",
            "fullsamp04_calibration.json",
            "fullsamp06.py",
            "fullsamp06_joint.py",
            "fullsamp06_seed.py",
            "fullsamp06_symmetric.py",
            "fullsamp06_trajectory.py",
            "fullsamp06_publication.py",
            "fullsamp06_carrier.py",
            "fullsamp06_scores.cc",
            "fullsamp06_carrier_calibration.json",
            "fullsamp07.py",
            "fullsamp07_pairs.py",
            "fullsamp07_alternate.py",
            "fullsamp07_xyz_velocity_marginals.json",
            "fullsamp07_production.py",
            "fullsamp07_publication.py",
            "ground-track-geography.npz",
            "tle-agreement-v1.npz",
            "tle-agreement-v1.json",
        )
    )
    for module in tuple(sys.modules.values()):
        file = getattr(module, "__file__", None)
        if file:
            path = Path(file).resolve()
            if path.suffix == ".py" and any(
                path.is_relative_to(ROOT / d) for d in ("src", "tools", "reports")
            ):
                paths.add(path)
    return sorted(str(p.relative_to(ROOT)) for p in paths)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("burst", type=Path, nargs="?")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--station-root", type=Path, help="scheduled archive with triplet handoffs")
    parser.add_argument(
        "--allow-development-radio",
        action="store_true",
        help="allow offline replay of a verified development-radio profile",
    )
    parser.add_argument(
        "--runtime-files", action="store_true", help="list relative paths for staging the worker"
    )
    args = parser.parse_args()
    if args.runtime_files:
        print("\n".join(runtime_files()))
        return
    if not args.burst or not args.output:
        parser.error("supply a recording directory and --output")
    report = run(
        args.burst,
        args.output,
        allow_development=args.allow_development_radio,
        station_root=args.station_root,
    )
    print(f"{args.output} {report['status']} {report['accepted_frames']} accepted frames")
    fleet = report.get("fleet_reference", {})
    if fleet.get("status") == "unavailable":
        print(
            f"Causal fleet reference unavailable ({fleet['reason']}). "
            "See RF-only measurements in the summary."
        )


if __name__ == "__main__":
    main()
