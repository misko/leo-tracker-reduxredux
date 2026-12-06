"""Publish versioned evidence and phase diagnostics for adaptive ID scans."""

import gzip
import hashlib
import json

import numpy as np
from matplotlib.colors import TwoSlopeNorm
from matplotlib.figure import Figure
from matplotlib.lines import Line2D

from leo.storage.fast_scan import immutable_bytes

ALGORITHMS = {"ADAPTID01", "ADAPTID02"}
METHODS = {"same_frame": "same_frame", "shared_dwell": "shared_phase"}
METRICS = {"id": "id", "marker": "markers", "measured_id": "measured_id", "pooled_id": "pooled_id"}


def artifact_names(algorithm):
    if algorithm not in ALGORITHMS:
        raise ValueError(f"unknown adaptiveID algorithm: {algorithm}")
    key = algorithm.lower()
    return f"{key}-evidence.json.gz", (f"{key}-bits.png", f"{key}-phase.png")


def unavailable(reason, algorithm="ADAPTID01"):
    return dict(
        schema=f"leo.{algorithm.lower()}-dwell/v1",
        algorithm=algorithm,
        status="unavailable",
        reason=reason,
    )


def dwell_evidence(identity, recorded, algorithm):
    key = algorithm.lower()
    evidence = identity.get(key)
    if evidence is None:
        if recorded and identity.get("status") == "error":
            evidence = unavailable(
                identity.get("error") or identity.get("reason") or "ID decoder error", algorithm
            ) | {"status": "error"}
        elif recorded:
            raise ValueError(f"completed ID replay lacks {algorithm} evidence")
        else:
            evidence = unavailable("ID dwell unavailable", algorithm)
    if evidence["algorithm"] != algorithm or evidence["schema"] != f"leo.{key}-dwell/v1":
        raise ValueError(f"unrecognized {algorithm} dwell")
    native = {k: v for k, v in identity.items() if k not in (key, "receivers")}
    return dict(native=native, evidence=evidence)


def prepare_evidence(directory, analysis, run):
    """Seal the full evidence before the compact replay. Resume from either state."""
    algorithm = analysis.get("algorithm")
    if algorithm is None:
        return None, analysis
    filename, _ = artifact_names(algorithm)
    dual = run.get("schema") == "leo.adaptive-id-scan/v2"
    schema = f"leo.{algorithm.lower()}-evidence/v{2 if dual else 1}"
    key = algorithm.lower()
    receipt_key = f"{key}_evidence_sha256"
    if analysis.get("run_id") != run["run_id"]:
        raise ValueError(f"{algorithm} replay identity differs from capture")
    path = directory / filename
    if receipt_key in analysis:
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != analysis[receipt_key]:
            raise ValueError(f"sealed {algorithm} evidence differs from replay")
        evidence = json.loads(gzip.decompress(content))
        if (
            evidence["algorithm"],
            evidence["schema"],
            evidence["run_id"],
            evidence["source_manifest_sha256"],
        ) != (
            algorithm,
            schema,
            run["run_id"],
            analysis["source_manifest_sha256"],
        ):
            raise ValueError(f"{algorithm} evidence identity differs from replay")
        return evidence, analysis

    visits, compact_pairs = [], []
    for raw, row in zip(run["pairs"], analysis["pairs"], strict=True):
        identity = row["id"]
        # The exact integer sample origin and the slot offset reproduce each native
        # sample time without converting the hardware counter to a floating number.
        leg = raw.get("id") or {}
        item = dict(
            pair_index=row["pair_index"],
            channel=row["channel"],
            status=row["status"],
            edge=row["edge"],
            edge_end_to_id_start_ms=row.get("edge_end_to_id_start_ms"),
            id_arm_utc_ns=str(leg["arm_utc_ns"]) if leg.get("arm_utc_ns") is not None else None,
            first_sample_counter=str(leg["first_sample_counter"])
            if "first_sample_counter" in leg
            else None,
            exclusive_end_sample_counter=str(leg["end_sample_counter"])
            if "end_sample_counter" in leg
            else None,
        )
        compact = {
            k: v for k, v in identity.items() if k not in (key, "frame_holdout", "receivers")
        }
        if dual:
            lanes = identity.get("receivers", {})
            if leg and set(lanes) != {"0", "1"}:
                raise ValueError("dual ID evidence requires both receiver readouts")
            item["receivers"] = {
                rx: dwell_evidence(lanes.get(rx, identity), bool(leg), algorithm)
                for rx in ("0", "1")
            }
            item["selected_receiver"] = identity.get("selected_receiver")
            if lanes:
                compact["receivers"] = {
                    rx: {k: v for k, v in data["native"].items() if k != "frame_holdout"}
                    for rx, data in item["receivers"].items()
                }
        else:
            item.update(dwell_evidence(identity, bool(leg), algorithm))
        visits.append(item)
        compact_pairs.append(row | {"id": compact})
    document = dict(
        schema=schema,
        algorithm=algorithm,
        run_id=run["run_id"],
        source_manifest_sha256=analysis["source_manifest_sha256"],
        sample_rate_hz=run["sample_rate_hz"],
        rf_bandwidth_hz=run["rf_bandwidth_hz"],
        id_ms=run["id_ms"],
        gain_db=run["gain_db"],
        visits=visits,
    )
    raw = json.dumps(document, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    content = gzip.compress(raw, compresslevel=5, mtime=0)
    immutable_bytes(path, content)
    return document, {
        **analysis,
        "pairs": compact_pairs,
        receipt_key: hashlib.sha256(content).hexdigest(),
    }


def visit_summary(dwell):
    metrics = dwell.get("metrics", {})
    summary = dict(
        status=dwell["status"],
        reason=dwell.get("reason"),
        coherent_candidate_low15=dwell.get("coherent_candidate_low15"),
    )
    if dwell["status"] == "scored":
        summary["bits"] = dwell["bits"]
    for name, source in METHODS.items():
        summary[name] = {
            f"{kind}_{count}": metrics.get(source, {}).get(key, {}).get(count, 0)
            for kind, key in METRICS.items()
            for count in ("agree", "total")
        }
    return summary


def holdout_summary(native):
    holdout = native["frame_holdout"]
    primary = holdout["primary"]
    weights = {}
    for method, scores in primary["weightings"].items():
        weights[method] = {
            "supported_bits": scores["supported_bits"],
            "supported_markers": scores["supported_markers"],
            "folds": [
                {
                    k: fold[k]
                    for k in (
                        "fold",
                        "training_slots",
                        "held_slots",
                        "train_word_low15",
                        "training_weight",
                        "held_weight",
                    )
                }
                for fold in scores["folds"]
            ],
        }
    return dict(
        scheme=holdout["scheme"],
        seed=holdout["seed"],
        weightings=weights,
        control_count=len(holdout["controls"]),
        qualified_controls=native["qualified_controls"],
    )


def add_summaries(report, evidence):
    algorithm = evidence["algorithm"]
    key = algorithm.lower()
    download, plots = artifact_names(algorithm)
    for row, visit in zip(report["visits"], evidence["visits"], strict=True):
        if (row["pair_index"], row["channel"]) != (visit["pair_index"], visit["channel"]):
            raise ValueError(f"{algorithm} evidence differs from report visits")
        if "receivers" in visit:
            for rx, data in visit["receivers"].items():
                row["receivers"][rx][key] = dwell_summary(data)
            selected = visit["selected_receiver"]
            row[key] = (
                row["receivers"][str(selected)][key]
                if selected is not None
                else visit_summary(unavailable("ID dwell unavailable", algorithm))
            )
        else:
            row[key] = dwell_summary(visit)
    scored = [v for v in report["visits"] if v[key]["status"] == "scored"]
    summary = dict(
        scored_visits=len(scored),
        measured_frames=sum(v["measured_frames"] for v in scored),
        fitted_slots=sum(v["clock_epochs"] for v in scored),
    )
    candidates = [
        v[key]["coherent_candidate_low15"]
        for v in scored
        if v[key]["coherent_candidate_low15"] is not None
    ]
    summary.update(
        coherent_candidate_visits=len(candidates),
        coherent_candidate_ids_low15=sorted(set(candidates)),
    )
    for name in METHODS:
        summary[name] = {
            f"{kind}_{count}": sum(v[key][name][f"{kind}_{count}"] for v in scored)
            for kind in METRICS
            for count in ("agree", "total")
        }
    report[key] = summary
    report.update(
        algorithm=algorithm, downloads=[download], artifacts=[*report["artifacts"], *plots]
    )


def dwell_summary(data):
    summary = visit_summary(data["evidence"])
    if "frame_holdout" in data["native"]:
        summary["frame_holdout"] = holdout_summary(data["native"])
    return summary


def _receiver_views(evidence):
    for visit in evidence["visits"]:
        if "receivers" in visit:
            for rx, data in visit["receivers"].items():
                yield dict(
                    pair_index=visit["pair_index"], channel=visit["channel"], receiver=rx, **data
                )
        else:
            yield visit


def _scored(evidence):
    return [v for v in _receiver_views(evidence) if v["evidence"]["status"] == "scored"]


def _empty(title, evidence):
    fig = Figure(figsize=(10, 3.1), layout="constrained")
    ax = fig.subplots()
    ax.axis("off")
    ax.set_title(title, loc="left", fontsize=15, weight="bold")
    locked = sum(v["native"].get("measured_epochs", 0) >= 8 for v in _receiver_views(evidence))
    errors = sum(v["evidence"]["status"] == "error" for v in _receiver_views(evidence))
    ax.text(
        0.02, 0.61, "No ID dwell produced scored bit evidence.", fontsize=14, transform=ax.transAxes
    )
    ax.text(
        0.02,
        0.39,
        f"{len(evidence['visits'])} visits  ·  {locked} measured clocks"
        f"  ·  {errors} diagnostic errors",
        fontsize=10,
        transform=ax.transAxes,
    )
    return fig


def bit_agreement(report, evidence):
    scored = _scored(evidence)
    if not scored:
        return _empty(f"{evidence['algorithm']} held-out bit agreement", evidence)
    fig = Figure(figsize=(12, max(5.1, 0.43 * len(scored) + 3.8)), layout="constrained")
    grid = fig.add_gridspec(2, 2, width_ratios=(2.5, 1))
    labels = [
        f"V{v['pair_index'] + 1} · Ch {v['channel']}"
        + (f" · RX{v['receiver']}" if "receiver" in v else "")
        for v in scored
    ]
    bits = list(range(14, -1, -1))
    panels = []
    for idx, (method, name) in enumerate(
        (("same_frame", "Same-frame reference"), ("shared_phase", "Cross-frame reference"))
    ):
        ax = fig.add_subplot(grid[idx, 0])
        panels.append(ax)
        values = np.full((len(scored), 15), np.nan)
        for row, visit in enumerate(scored):
            for bit in visit["evidence"]["bits"]:
                score = bit[method]
                if score["total"]:
                    values[row, 14 - bit["bit"]] = 100 * score["agree"] / score["total"]
        ax.set_facecolor("#d9dde2")
        im = ax.imshow(
            values,
            cmap="BrBG",
            norm=TwoSlopeNorm(50, 0, 100),
            aspect="auto",
            interpolation="nearest",
        )
        ax.set_yticks(range(len(labels)), labels, fontsize=8)
        ax.set_xticks(range(15), ["MSB 14", *map(str, bits[1:-1]), "LSB 0"], fontsize=8)
        ax.set_title(name, loc="left", fontsize=11, weight="bold")
    fig.colorbar(
        im,
        ax=panels,
        orientation="horizontal",
        shrink=0.70,
        pad=0.07,
        label="Frames agreeing with the training word (%)",
    )
    ax = fig.add_subplot(grid[:, 1])
    totals = report[report["algorithm"].lower()]
    for name, mark, color, dy in (
        ("same_frame", "o", "#637588", -0.10),
        ("shared_dwell", "D", "#00645d", 0.10),
    ):
        for i, key in enumerate(("marker", "id", "measured_id", "pooled_id")):
            value = totals[name]
            if value[f"{key}_total"]:
                pct = 100 * value[f"{key}_agree"] / value[f"{key}_total"]
                ax.scatter(pct, i + dy, c=color, marker=mark, s=36, zorder=2)
    ax.set(
        xlim=(-2, 102),
        ylim=(3.6, -0.6),
        xlabel="Held-out agreement (%)",
        yticks=range(4),
        yticklabels=["Known markers", "All ID signs", "Measured-start ID", "Pooled ID signs"],
    )
    if "receiver_ids" in report:
        ax.set_title("Selected receiver per visit", fontsize=10)
    ax.axvline(50, color="#899399", ls="--", lw=0.8)
    ax.grid(axis="y", alpha=0.2)
    ax.legend(
        handles=[
            Line2D([], [], ls="", marker=m, color=c, label=label)
            for m, c, label in (("o", "#637588", "Same-frame"), ("D", "#00645d", "Cross-frame"))
        ],
        loc="upper center",
        bbox_to_anchor=(0.5, -0.12),
        ncols=2,
        fontsize=8,
        frameon=False,
    )
    fig.suptitle(
        f"{evidence['algorithm']} · Held-out agreement by ID bit and visit",
        fontsize=15,
        weight="bold",
    )
    return fig


def _disputed(visit):
    native = visit["native"]
    if "frame_holdout" in native:
        words = [
            f["train_word_low15"]
            for w in native["frame_holdout"]["primary"]["weightings"].values()
            for f in w["folds"]
            if f["train_word_low15"] is not None
        ]
    else:
        words = [
            w[k]
            for w in native.get("marker_checks", {}).values()
            for k in ("subset_a_number", "subset_b_number")
            if w.get(k) is not None
        ]
    return {b for b in range(15) if len({(w >> b) & 1 for w in words}) > 1}


def frame_phase(report, evidence):
    scored = _scored(evidence)
    if not scored:
        return _empty(f"{evidence['algorithm']} per-frame carrier phase", evidence)
    # Deterministic display selection. Preserve all frames and bits in the download.
    visits = sorted(
        scored,
        key=lambda v: (
            not bool(_disputed(v)),
            -v["native"].get("measured_epochs", 0),
            v["pair_index"],
        ),
    )[:3]
    fig = Figure(figsize=(12.3, 2.45 * len(visits) + 1.75), layout="constrained")
    axes = fig.subplots(len(visits), 2, squeeze=False, sharex=True, sharey=True)
    for row, visit in enumerate(visits):
        ev = visit["evidence"]
        candidates = _disputed(visit)
        pool = [b for b in ev["bits"] if not candidates or b["bit"] in candidates]

        def margin(bit):
            stat = bit["same_frame"]
            return abs(stat["ones"] / stat["total"] - 0.5) if stat["total"] else 1.0

        bit = min(pool, key=lambda b: (margin(b), b["bit"]))["bit"]
        native_id = visit["native"].get("number_low15")
        receiver = f" · RX{visit['receiver']}" if "receiver" in visit else ""
        entry = f"Visit {visit['pair_index'] + 1} · Ch {visit['channel']}{receiver} · bit {bit}"
        if native_id is not None:
            entry += f" · ID {native_id}"
        elif candidates:
            entry += " · joint fits disagree"
        else:
            entry += " · no accepted ID"
        if bit == 0:
            endpoints = "LSB 0 shown · MSB 14 outside view"
        elif bit == 14:
            endpoints = "MSB 14 shown · LSB 0 outside view"
        else:
            endpoints = "MSB 14 and LSB 0 outside view"
        for col, (field, method) in enumerate(
            (("same_frame_deg", "Same-frame"), ("shared_phase_deg", "Cross-frame"))
        ):
            ax = axes[row, col]
            ax.set_title(
                f"{entry}\n{method} reference · {endpoints}", fontsize=10, loc="left", weight="bold"
            )
            ax.axhspan(-90, 90, color="#eaf4f6")
            ax.axhspan(90, 270, color="#fff2df")
            ax.axhline(90, ls="--", lw=0.75, color="#767f81")
            for measured in (False, True):
                points = [
                    f
                    for f in ev["frames"]
                    if bool(f["measured"]) == measured and f[field][bit] is not None
                ]
                angles = (np.asarray([f[field][bit] for f in points]) + 90) % 360 - 90
                ax.scatter(
                    [f["sample_offset"] * 1000 / report["sample_rate_hz"] for f in points],
                    angles,
                    s=15 if measured else 9,
                    alpha=0.9 if measured else 0.65,
                    color="#006559" if measured else "#8b98a6",
                    linewidth=0,
                )
            ax.set(ylim=(-90, 270), xlim=(0, report["id_ms"]), yticks=(-90, 0, 90, 180, 270))
            if col == 0:
                ax.set_ylabel("Phase (°)")
            if row == len(visits) - 1:
                ax.set_xlabel("Time in ID dwell (ms)")
    fig.suptitle(
        f"{evidence['algorithm']} · Per-frame phase on selected ID carriers",
        fontsize=15,
        weight="bold",
    )
    fig.supxlabel(
        "Teal marks measured starts, gray marks predicted slots. Blue favors 0, tan favors 1. "
        "Tested word endpoints: MSB 14 and LSB 0. Each panel shows only its named bit.",
        fontsize=8,
    )
    return fig
