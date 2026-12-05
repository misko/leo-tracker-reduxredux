"""Read sealed science views of continuous rooftop profiles."""

import hashlib
import json
import re

from leo.contracts.starlink_frequency import (
    SECOND_XYZ_IF_HZ,
    SECOND_XYZ_RF_BANDWIDTH_HZ,
    channel_from_id_if,
    second_xyz_tuning,
)
from leo.storage import minute_los

SCHEMA = "leo.rooftop-profile-comparison/v2"
SECOND_SCHEMA = "leo.rooftop-second-fullsamp/v1"
SECOND_FS04_SCHEMA = "leo.rooftop-second-fullsamp/v2"
SECOND_FS05_SCHEMA = "leo.rooftop-second-fullsamp/v3"
SECOND_FS06_SCHEMA = "leo.rooftop-second-fullsamp/v4"
SECOND_FS07_SCHEMA = "leo.rooftop-second-fullsamp/v5"
WITH_FS05_PRODUCTS = {SECOND_FS05_SCHEMA, SECOND_FS06_SCHEMA, SECOND_FS07_SCHEMA}
SECOND_SCHEMAS = {SECOND_SCHEMA, SECOND_FS04_SCHEMA, *WITH_FS05_PRODUCTS}
SCHEMAS = {SCHEMA, "leo.rooftop-profile-comparison/v1", *SECOND_SCHEMAS}
RECEIPT = "spf.fixed-burst-profile-verification/v1"
SECOND_RECEIPT = "spf.fixed-direct-async-verification/v1"
REFILLS = {RECEIPT: 16, SECOND_RECEIPT: 40}
XYZ_IF_HZ = SECOND_XYZ_IF_HZ
VIEWS = {"full": (0, 16), "first_half": (0, 8), "second_half": (8, 16)}
LABELS = {"full": "Full 400 ms", "first_half": "First 200 ms", "second_half": "Last 200 ms"}
DIAGNOSTIC_FILES = {
    "full/carrier-doppler.png": "Received carrier offset and apparent Doppler from frame timing",
    "full/frame-stretch.png": "Frame timing drift and stretch",
    "buffer-timeline.png": "Science buffers and endpoint witness",
    "full/signal-visibility.png": "Signal visibility across the one-second recording",
    "full/models-and-orbit.png": "Velocity and frequency drift by model order",
    "full/curvature-vs-fleet.png": "Frame timing curvature and the visible causal TLE fleet",
    "full/velocity-diagnostics.json": "Per-clock visibility, model fits and orbital comparison",
    "full/fullsamp04-timing.png": "FULLSAMP04 original and additional frame starts",
    "full/fullsamp04-confidence.png": "FULLSAMP04 held forecast coverage and RF agreement",
    "full/fullsamp04-direct.png": "Direct XYZ signs and displaced controls by bit",
    "full/fullsamp04.json": "FULLSAMP04 frame timing, controls and held forecast counts",
}
FS05_FILES = {
    "full/fullsamp05-fusion.png": "Upper XYZ sign estimates from window fusion",
    "full/fullsamp05-motion.png": "Motion-derived XYZ signs",
    "full/fullsamp05-windows.png": "Window length and overlap diagnostics",
    "full/fullsamp05-peers.png": "Overlapping clocks and interference",
    "full/fullsamp05-layout.png": "Record layout and guarded passband",
    "full/fullsamp05-assignment.png": "Frame-start assignment",
    "full/fullsamp05.json": "FULLSAMP05 upper-sign evidence",
    "full/fullsamp05-diagnostics.json": "FULLSAMP05 diagnostic measurements",
}
FS05_OPTIONAL_FILES = {
    "full/xyz-decision-audit.json": "XYZ reader decisions and held-frame evidence",
    "full/xyz-decision-audit.png": "XYZ candidate offsets, bit gains and losses",
    "full/ground-tracks.json": "Satellite ground-track availability",
}
SECOND_COMPARISONS = {
    SECOND_FS04_SCHEMA: ("FULLSAMP03", "FULLSAMP04"),
    SECOND_FS05_SCHEMA: ("FULLSAMP04", "FULLSAMP05"),
    SECOND_FS06_SCHEMA: ("FULLSAMP04", "FULLSAMP05"),
    SECOND_FS07_SCHEMA: ("FULLSAMP04", "FULLSAMP05"),
}
FS06_FILES = {
    "full/fullsamp06.json": "FULLSAMP06 original and selected XYZ trajectories",
    "full/fullsamp06-fallback.json": "FULLSAMP06 added frames, XYZ signs and displaced controls",
    "full/fullsamp06-fallback.png": "FULLSAMP06 frame sources and fallback XYZ bit evidence",
}
FS07_FILES = {
    "full/fullsamp07.json": "FULLSAMP07 trajectories, candidate sources and held XYZ signs",
    "full/fullsamp07-selection.png": "FULLSAMP07 trajectory sources and held XYZ agreement by bit",
}
COMPARISON_FILES = {
    "bits_png": ("fullsamp-comparison.png", "FULLSAMP02 vs FULLSAMP03 · X and Y bit positions"),
    "frames_png": (
        "fullsamp-frame-decisions.png",
        "FULLSAMP02 vs FULLSAMP03 · frame-bit decisions",
    ),
    "ledger": (
        "fullsamp-comparison.json",
        "FULLSAMP02 vs FULLSAMP03 · per-clock counts and bit indices",
    ),
}


def upper_sign_estimates(clock):
    estimates = clock["upper_sign_estimates"]
    if set(estimates) != {"X", "Y", "Z"}:
        raise ValueError("Upper-sign estimates require all three coordinate axes")
    for axis in estimates.values():
        if (
            set(axis) != {"baseline", "added", "promoted", "strict_added"}
            or any(type(n) is not int or n < 0 for n in axis.values())
            or axis["promoted"] != axis["baseline"] + axis["added"]
            or axis["promoted"] > clock["accepted_frames"] * 64
            or axis["added"] > clock["accepted_frames"] * 16
            or axis["strict_added"] > axis["added"]
        ):
            raise ValueError("Upper-sign estimate counts differ from their frame or field bounds")
    return estimates


def z_bit_masks(item, read):
    """Project conditional signs and observed passband from each sealed clean-frame ledger."""
    assets = {entry["name"]: entry for entry in item["report"]["artifacts"]}
    masks = {}
    for view, result in item["profile"]["views"].items():
        clocks = masks[view] = {}
        for clock in result["clocks"]:
            number = clock["clock"]
            filename = clock.get("z_artifact", f"clock-{number:02d}-z.json")
            if filename not in (
                f"clock-{number:02d}-z.json",
                f"clock-{number:02d}-fullsamp04-z.json",
            ):
                raise ValueError("Unexpected conditional Z artifact for the selected clock")
            entry = assets.get(f"{view}--{filename}")
            if entry is None:
                continue
            raw = read(view, filename)
            if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
                raise ValueError("Z ledger differs from the publication seal")
            ledger = json.loads(raw)
            signs = ledger["constant_sign_candidates"]
            indices = [*signs["zero_indices"], *signs["one_indices"]]
            frames = ledger["frames"]
            if (
                len(set(indices)) != len(indices)
                or len(indices) != clock["z_signs"]
                or any(type(i) is not int or not 0 <= i < 64 for i in indices)
                or len(frames) != ledger["matched_clean_frames"]
            ):
                raise ValueError("Z ledger differs from its reported positions or frames")
            support = sum(1 << i for i in indices)
            coverage = 0
            for frame in frames:
                if not re.fullmatch(r"[0-9a-f]{16}", frame["in_band_mask"]):
                    raise ValueError("Invalid Z passband mask")
                coverage |= int(frame["in_band_mask"], 16)
            if support & ~coverage:
                raise ValueError("Supported Z position outside its recorded passband")
            clocks[number] = {
                "supported": f"{support:016x}",
                "in_band": f"{coverage:016x}" if frames else None,
            }
    return masks


def artifacts(seal, schema):
    """Expose sealed view files through the existing flat artifact URL."""
    assets = {}
    labels = {}
    window_labels = {"full": "Full 1 s"} if schema in SECOND_SCHEMAS else LABELS
    if schema == SCHEMA or schema in SECOND_SCHEMAS:
        baseline, candidate = SECOND_COMPARISONS.get(schema, ("FULLSAMP02", "FULLSAMP03"))
        for filename, label in COMPARISON_FILES.values():
            labels[filename] = label.replace(
                "FULLSAMP02 vs FULLSAMP03", f"{baseline} vs {candidate}"
            )
    if schema in WITH_FS05_PRODUCTS:
        labels.update(FS05_FILES)
        labels.update(FS05_OPTIONAL_FILES)
        labels.update(minute_los.FILES)
    if schema == SECOND_FS06_SCHEMA:
        labels.update(FS06_FILES)
    if schema == SECOND_FS07_SCHEMA:
        labels.update(FS07_FILES)
    if schema == SCHEMA:
        labels["window-comparison.png"] = "FULLSAMP02 · full 400 ms versus two 200 ms halves"
    for path, digest in sorted(seal.items()):
        if path in minute_los.FILES and (
            schema not in WITH_FS05_PRODUCTS or not minute_los.FILES.keys() <= seal.keys()
        ):
            continue
        *parent, name = path.split("/")
        if len(parent) > 1 or (parent and parent[0] not in window_labels):
            raise ValueError("Unexpected profile artifact directory")
        if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,75}\.(?:png|csv|json)", name) or "--" in name:
            raise ValueError("Invalid profile artifact name")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("Invalid profile artifact seal")
        alias = "--".join([*parent, name])
        track = re.fullmatch(r"clock-(\d+)-ground-track(?:-(global|local))?\.(png|json)", name)
        track_label = None
        if track and parent == ["full"]:
            product = {"global": "global map", "local": "local map", None: "data and causal TLE"}[
                track[2]
            ]
            track_label = f"Clock {int(track[1])} ground track · {product}"
        assets[alias] = dict(
            name=alias,
            path=path,
            label=DIAGNOSTIC_FILES.get(path)
            or labels.get(path)
            or track_label
            or (f"{window_labels[parent[0]]} · {name}" if parent else name),
            kind=name.rsplit(".", 1)[1],
            sha256=digest,
        )
    return assets


def project(report, raw, receipt, receipt_raw, seal, *, detail):
    source = report["source"]
    first = receipt["first_sample_sequence"]
    width = receipt["configuration"]["samples_per_frame"]
    second = report["schema"] in SECOND_SCHEMAS
    extended_timing = report["schema"] in SECOND_COMPARISONS
    receipt_kind = SECOND_RECEIPT if second else RECEIPT
    refills = REFILLS[receipt_kind]
    views = {"full": (0, refills)} if second else VIEWS
    if second:
        tuning = (2, second_xyz_tuning(receipt["requested_if_hz"], receipt["rf_bandwidth_hz"]))
        if source.get("rf_bandwidth_hz", SECOND_XYZ_RF_BANDWIDTH_HZ) != receipt["rf_bandwidth_hz"]:
            raise ValueError("Reported RF bandwidth differs from the one-second capture")
        if not extended_timing and tuning[1] != "xyz":
            raise ValueError("Legacy one-second reports require the original XYZ tuning")
        if abs(receipt["actual_if_hz"] - receipt["requested_if_hz"]) > 4:
            raise ValueError("One-second capture IF differs from the requested XYZ center")
    else:
        try:
            tuning = (channel_from_id_if(receipt["actual_if_hz"]), "id")
        except ValueError:
            tuning = (2, "xyz")
    if not (
        seal.get("summary.json") == hashlib.sha256(raw).hexdigest()
        and source["verified_sha256"] == hashlib.sha256(receipt_raw).hexdigest()
        and receipt["verified"] is True
        and receipt["schema"] == receipt_kind
        and source["manifest_sha256"] == receipt["source_capture_sha256"]
        and source["center_hz"] == receipt["actual_if_hz"]
        and source["requested_if_hz"] == receipt["requested_if_hz"]
        and abs(source["center_hz"] - source["requested_if_hz"]) <= 10
        and (source["channel"], source["tuning"]) == tuning
        and source["sample_rate_hz"] == receipt["sample_rate_hz"] == 60_000_000
        and width == 1_500_000
        and receipt["frames"] == len(receipt["iq_sha256"]) == refills
        and source["capture_first_sample_sequence"] == first
        and source["capture_end_sample_sequence"]
        == receipt["end_sample_sequence"]
        == receipt["witness"]["first_sample_sequence"]
        == first + refills * width
        and set(report["views"]) == views.keys()
    ):
        raise ValueError("Profile comparison does not match the verified capture")
    display = {}
    for name, (lo, hi) in views.items():
        view = report["views"][name]
        meta = view["source"]
        clocks = view["clocks"]
        ids = sorted(
            {c["identity"]["id_word"] for c in clocks if c["identity"]["id_word"] is not None}
        )
        if not (
            meta["view"] == name
            and meta["manifest_sha256"] == source["manifest_sha256"]
            and meta["center_hz"] == source["center_hz"]
            and meta["channel"] == source["channel"]
            and meta["tuning"] == source["tuning"]
            and meta.get("rf_bandwidth_hz") == source.get("rf_bandwidth_hz")
            and meta["iq_sha256"] == receipt["iq_sha256"][lo:hi]
            and meta["first_sample_sequence"] == first + lo * width
            and meta["end_sample_sequence"] == first + hi * width
            and view["accepted_frames"] == sum(c["accepted_frames"] for c in clocks)
            and ids == view["confirmed_ids"]
        ):
            raise ValueError("Profile view differs from its verified science interval")
        if extended_timing:
            for c in clocks:
                stem = f"clock-{c['clock']:02d}"
                z = c["z"].get("artifact")
                motion = c.get("motion_artifact")
                if (
                    z not in (f"{stem}-z.json", f"{stem}-fullsamp04-z.json")
                    or motion != f"{stem}-fullsamp04-motion.json"
                    or not {f"full/{z}", f"full/{motion}", f"full/{stem}-direct-signs.json"}
                    <= seal.keys()
                ):
                    raise ValueError(
                        "FULLSAMP04 clock evidence is missing from the publication seal"
                    )
        quality = view.get("signal_quality", {})
        search = view["acquisition"]
        display[name] = dict(
            status=view["status"],
            duration_ms=(hi - lo) * 25,
            clock_count=len(clocks),
            accepted_frames=view["accepted_frames"],
            opportunities=view["opportunities"],
            eligible_frames=sum(c["motion"]["eligible_frames"] for c in clocks),
            confirmed_ids=ids,
            seed_pairs=view["seed_count"],
            coarse_peaks=search["target"]["coarse_peaks"],
            best_coarse=(search["target"]["best_coarse"] or {}).get("sum"),
            wrong_spacing_pairs=view["wrong_spacing_seed_count"],
            rf_dbfs=quality.get("power_dbfs"),
            preamble_sinr_db=quality.get("preamble_sinr_proxy_db"),
            bits_png=f"{name}--fullsamp-bits.png",
            clocks=[
                dict(
                    clock=c["clock"],
                    accepted_frames=c["accepted_frames"],
                    identity={
                        k: c["identity"][k]
                        for k in ("id_word", "id_bits", "id_mask", "id_ones", "conflict")
                    },
                    motion=c["motion"],
                    z_signs=c["z"]["constant_sign_candidates"],
                    z_artifact=c["z"].get("artifact", f"clock-{c['clock']:02d}-z.json"),
                    same_frame_xyz=len(c["direct"]["same_frame_complete_xyz_slots"]),
                    **(
                        {"upper_sign_estimates": upper_sign_estimates(c)}
                        if report["schema"] in WITH_FS05_PRODUCTS
                        else {}
                    ),
                )
                for c in clocks
            ],
        )
    full = display["full"]
    status = (
        "measured"
        if any(v["status"] == "measured" for v in display.values())
        else "insufficient_data"
        if any(v["clock_count"] for v in display.values())
        else "no_clock"
    )
    profile = dict(
        algorithm_name=report["views"]["full"]["algorithm_name"],
        views=display,
        comparison=report.get("comparison"),
        tuning=source["tuning"],
    )
    if report["schema"] == SCHEMA or second:
        comparison = report["algorithm_comparison"]
        baseline, candidate = SECOND_COMPARISONS.get(report["schema"], ("FULLSAMP02", "FULLSAMP03"))
        required = (
            DIAGNOSTIC_FILES.keys() | {"full/fullsamp-bits.png"} if extended_timing else set()
        )
        if report["schema"] in WITH_FS05_PRODUCTS:
            required.update(FS05_FILES)
        primary = candidate
        if report["schema"] == SECOND_FS06_SCHEMA:
            primary = "FULLSAMP06"
            required.update(FS06_FILES)
            trajectory = report["trajectory_analysis"]
            if (
                trajectory["algorithm_name"] != primary
                or not isinstance(trajectory["profile"], str)
                or not trajectory["profile"]
                or trajectory["artifact"] != "full/fullsamp06.json"
                or trajectory["evidence"] != "full/fullsamp06-fallback.json"
                or trajectory["figure"] != "full/fullsamp06-fallback.png"
                or report["views"]["full"]["trajectory_analysis"] != trajectory
                or report["views"]["full"]["legacy_clock_metrics_algorithm"] != candidate
            ):
                raise ValueError("Invalid FULLSAMP06 trajectory provenance")
            profile["trajectory_analysis"] = trajectory
        if report["schema"] == SECOND_FS07_SCHEMA:
            primary = "FULLSAMP07"
            required.update(FS07_FILES)
            trajectory = report["trajectory_analysis"]
            counts = trajectory["source_frames"]
            native = trajectory["native_frames"]
            predicted = trajectory["predicted_frames"]
            qualified = trajectory["qualified_target_signs"]
            if (
                trajectory["algorithm_name"] != primary
                or not isinstance(trajectory["profile"], str)
                or not trajectory["profile"]
                or trajectory["artifact"] != "full/fullsamp07.json"
                or trajectory["figure"] != "full/fullsamp07-selection.png"
                or report["views"]["full"]["trajectory_analysis"] != trajectory
                or report["views"]["full"]["legacy_clock_metrics_algorithm"] != candidate
                or set(counts)
                != {"XY", "XZ", "YZ", "alt_XY", "alt_XZ", "alt_YZ", "prefix", "unavailable"}
                or any(
                    type(n) is not int or n < 0
                    for n in (native, predicted, qualified, *counts.values())
                )
                or sum(counts.values()) != native
                or predicted != native - counts["unavailable"]
                or native > full["accepted_frames"]
                or qualified > predicted * 192
            ):
                raise ValueError("Invalid FULLSAMP07 trajectory provenance")
            profile["trajectory_analysis"] = trajectory
        if not (
            comparison["schema"] == "leo.rooftop-fullsamp-comparison/v1"
            and comparison["view"] == "full"
            and comparison["candidate"] == candidate
            and profile["algorithm_name"] == primary
            and comparison["baseline"] == baseline
            and required <= seal.keys()
            and all(
                view["algorithm_name"] == comparison["baseline"]
                for name, view in report["views"].items()
                if name != "full"
            )
            and all(
                comparison[k] == filename and filename in seal
                for k, (filename, _) in COMPARISON_FILES.items()
            )
            and [c["clock"] for c in comparison["clocks"]] == [c["clock"] for c in full["clocks"]]
        ):
            raise ValueError(
                "Full-window decoder comparison differs from its report or artifact seal"
            )
        for name, v in display.items():
            v["algorithm_name"] = report["views"][name]["algorithm_name"]
        if detail:
            profile["algorithm_comparison"] = comparison
    projected = dict(
        status=status,
        profile=profile,
        clock_count=full["clock_count"],
        accepted_frames=full["accepted_frames"],
        eligible_frames=full["eligible_frames"],
        confirmed_ids=full["confirmed_ids"],
        channel=source["channel"],
        fullsamp=dict(
            algorithm_name="FULLSAMP05"
            if report["schema"] in (SECOND_FS06_SCHEMA, SECOND_FS07_SCHEMA)
            else profile["algorithm_name"],
            **{k: full[k] for k in ("clocks", "confirmed_ids", "bits_png", "status")},
        ),
        quality={k: full[k] for k in ("rf_dbfs", "preamble_sinr_db", "seed_pairs")},
    )
    if detail:
        index = artifacts(seal, report["schema"])
        projected["report"] = dict(
            schema=report["schema"], source=source, clocks=[], artifacts=list(index.values())
        )
    return projected
