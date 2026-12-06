"""Publish a terminal adaptiveID run and its measured frame ledger for the station UI."""

import argparse
import hashlib
import io
import json
import math
from datetime import UTC, datetime
from pathlib import Path

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.lines import Line2D

from leo.storage.fast_scan import immutable_bytes, immutable_json
from tools import adaptid01_report
from tools.analyze_adaptive_id import replay

ARTIFACTS = ("timeline.png", "yield.png")
SCHEMA = "leo.adaptive-id-report/v1"
DUAL_SCHEMA = "leo.adaptive-id-report/v2"
TERMINAL = {"complete", "stopped", "failed", "time_limit"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def arm_time(receipt):
    ns = (receipt or {}).get("arm_utc_ns")
    return datetime.fromtimestamp(ns / 1e9, UTC).isoformat() if ns is not None else None


def single_visit(raw, measured, rate):
    if any(raw[key] != measured[key] for key in ("channel", "pair_index", "status")):
        raise ValueError("replay and capture pair differ")
    edge, identity = measured["edge"], measured["id"]
    edge_state = {"detected": "matched", "no_detection": "quiet"}.get(edge["status"], "unusable")
    if edge.get("quality_flags"):
        edge_state = "unusable"
    state = identity["activity_state"]
    number = identity.get("number_low15") if state == "id_confirmed_active" else None
    if state == "id_confirmed_active" and (
        type(number) is not int or not 0 <= number <= 0x7FFF or identity["training_label"] != 1
    ):
        raise ValueError("invalid confirmed low-15 ID")
    count = identity.get("measured_epochs", 0)
    epochs = identity.get("epochs", 0)
    starts = identity.get("measured_starts", [])
    frames = []
    for start in starts:
        offset = start["sample_offset"]
        slot = start["epoch"]
        if (
            not 0 <= slot < epochs
            or not 0 <= offset < raw["id"]["sample_count"]
            or (
                frames
                and (slot <= frames[-1]["epoch"] or offset * 1000 / rate <= frames[-1]["offset_ms"])
            )
        ):
            raise ValueError("invalid measured frame ledger")
        frames.append(
            dict(
                epoch=slot,
                offset_ms=offset * 1000 / rate,
                sample_counter=str(raw["id"]["first_sample_counter"] + round(offset)),
            )
        )
    if len(frames) != count:
        raise ValueError("measured frame tally differs from saved frame starts")
    eligible = (
        raw["status"] == "complete"
        and edge_state != "unusable"
        and (
            number is not None
            or (identity["status"] == "abstain" and state in {"sync_only", "unknown"})
        )
    )
    return dict(
        pair_index=raw["pair_index"],
        channel=raw["channel"],
        status=raw["status"],
        edge_at=arm_time(raw.get("edge")),
        id_at=arm_time(raw.get("id")),
        edge_if_hz=edge.get("actual_if_hz"),
        id_if_hz=identity.get("actual_if_hz"),
        edge_state=edge_state,
        id_state=state,
        id=number,
        eligible=eligible,
        measured_frames=count,
        clock_epochs=epochs,
        frames=frames,
        gap_ms=measured.get("edge_end_to_id_start_ms"),
        id_reason=identity.get("reason") or "; ".join(identity.get("reasons", [])) or None,
        edge_reason=edge.get("error") or ", ".join(edge.get("quality_flags", [])) or None,
    )


def visit(raw, measured, rate, *, dual=False):
    row = single_visit(raw, measured, rate)
    if not dual:
        return row
    receivers = {}
    for leg in ("edge", "id"):
        if raw.get(leg) and set(measured[leg].get("receivers", {})) != {"0", "1"}:
            raise ValueError(f"dual receiver {leg} evidence missing a receiver")
    for rx in ("0", "1"):
        sides = {
            leg: measured[leg]["receivers"][rx] if raw.get(leg) else measured[leg]
            for leg in ("edge", "id")
        }
        lane = single_visit(raw, measured | sides, rate)
        lane.update(
            edge_quality_flags=sides["edge"].get("quality_flags", []),
            id_quality_flags=sides["id"].get("quality_flags", []),
            edge_power_dbfs=sides["edge"].get("power_dbfs_ci16"),
        )
        receivers[rx] = lane
    numbers = sorted({lane["id"] for lane in receivers.values() if lane["id"] is not None})
    if row["id"] is not None and numbers != [row["id"]]:
        raise ValueError("aggregate ID differs from receiver decisions")
    if numbers and raw["status"] == "complete" and row["edge_state"] != "unusable":
        row["eligible"] = True
    row.update(
        receivers=receivers, ids=numbers, selected_receiver=measured["id"].get("selected_receiver")
    )
    return row


def summarize(visits):
    counts = {k: {"decoded": 0, "eligible": 0} for k in ("matched", "quiet")}
    ids = {}
    for row in visits:
        numbers = (
            row.get("ids", [])
            if "receivers" in row
            else ([row["id"]] if row["id"] is not None else [])
        )
        for number in numbers:
            item = ids.setdefault(number, dict(id=number, visits=0, measured_frames=0))
            item["visits"] += 1
            lanes = row.get("receivers", {"0": row}).values()
            item["measured_frames"] += max(
                lane["measured_frames"] for lane in lanes if lane["id"] == number
            )
        if row["eligible"]:
            group = counts[row["edge_state"]]
            group["eligible"] += 1
            group["decoded"] += int(bool(numbers))
    return dict(
        pairs=len(visits),
        complete_pairs=sum(r["status"] == "complete" for r in visits),
        decoded_visits=sum(bool(r["ids"]) if "ids" in r else r["id"] is not None for r in visits),
        ids=sorted(ids),
        by_id=[ids[k] for k in sorted(ids)],
        measured_frames=sum(r["measured_frames"] for r in visits),
        clock_epochs=sum(r["clock_epochs"] for r in visits),
        excluded_pairs=sum(not r["eligible"] for r in visits),
        **counts,
    )


def build_report(run, analysis, manifest_hash):
    dual = run["schema"] == "leo.adaptive-id-scan/v2"
    if (
        analysis["schema"] != ("leo.adaptive-id-replay/v2" if dual else "leo.adaptive-id-replay/v1")
        or (dual and run.get("receiver_ids") != [0, 1])
        or analysis["run_id"] != run["run_id"]
        or analysis["source_manifest_sha256"] != manifest_hash
    ):
        raise ValueError("replay does not belong to the terminal scan")
    visits = [
        visit(raw, scored, run["sample_rate_hz"], dual=dual)
        for raw, scored in zip(run["pairs"], analysis["pairs"], strict=True)
    ]
    targets = sorted(int(k) for k in run["targets"])
    if any(r["channel"] not in targets for r in visits):
        raise ValueError("pair channel is outside this scan's bank")
    start = datetime.strptime(run["run_id"].split("-")[2], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    keys = (
        "run_id",
        "status",
        "bank",
        "edge",
        "selection_mode",
        "sample_rate_hz",
        "rf_bandwidth_hz",
        "edge_ms",
        "id_ms",
        "gain_db",
    )
    report = dict(
        schema=DUAL_SCHEMA if dual else SCHEMA,
        started_at=start.isoformat(),
        source_manifest_sha256=manifest_hash,
        **{k: run[k] for k in keys},
        error=run.get("error"),
        totals=summarize(visits),
        channels=[
            dict(channel=ch, **summarize([v for v in visits if v["channel"] == ch]))
            for ch in targets
        ],
        visits=visits,
        artifacts=list(ARTIFACTS),
    )
    if dual:
        report.update(
            receiver_ids=[0, 1],
            receiver_totals={
                rx: summarize([v["receivers"][rx] for v in visits]) for rx in ("0", "1")
            },
            different_id_visits=sum(len(v["ids"]) > 1 for v in visits),
        )
    return report


EDGE = {
    "matched": ("Matched edge", "#00778a", "o"),
    "quiet": ("Quiet edge", "#667684", "o"),
    "unusable": ("Unusable edge", "#bf601d", "x"),
}
ID = {
    "id_confirmed_active": ("ID decoded", "#006a52", "D"),
    "sync_only": ("Frame lock only", "#25669e", "^"),
    "unknown": ("No lock", "#82929f", "."),
    "other": ("Unusable / missing", "#bf601d", "x"),
}


def timeline(report):
    fig = Figure(figsize=(12, 7.8), layout="constrained")
    top, middle, bottom = fig.subplots(3, 1, gridspec_kw={"height_ratios": [1, 1.1, 1.5]})
    rows = report["visits"]
    t0 = datetime.fromisoformat(report["started_at"])
    channels = [c["channel"] for c in report["channels"]]
    for ax, leg, colors in ((top, "edge", EDGE), (middle, "id", ID)):
        for row in rows:
            timestamp = row[f"{leg}_at"]
            if timestamp is None:
                continue
            x = (datetime.fromisoformat(timestamp) - t0).total_seconds()
            for rx, lane in row.get("receivers", {"0": row}).items():
                key = lane[f"{leg}_state"]
                _, color, marker = colors.get(key, colors.get("other"))
                ch = row["channel"]
                if "receivers" in row:
                    ch += (-0.14, 0.14)[int(rx)]
                ax.scatter(x, ch, s=40, c=color, marker=marker, zorder=3)
                if (
                    leg == "id"
                    and lane["id"] is not None
                    and report["totals"]["decoded_visits"] <= 16
                ):
                    ax.annotate(
                        str(lane["id"]),
                        (x, ch),
                        xytext=(3, 3),
                        textcoords="offset points",
                        color=color,
                        fontsize=8,
                    )
        ax.set_yticks(channels)
        ax.set_ylim(channels[0] - 0.7, channels[-1] + 0.9)
        ax.set_ylabel(
            "Channel\nLower row RX0 · upper RX1" if "receiver_ids" in report else "Channel"
        )
        ax.grid(axis="y", alpha=0.2)
        ax.legend(
            handles=[
                Line2D([], [], ls="", marker=m, color=c, label=t) for t, c, m in colors.values()
            ],
            loc="upper left",
            ncols=len(colors),
            frameon=False,
            fontsize=8,
            bbox_to_anchor=(0, 1.27),
        )
    middle.sharex(top)
    top.tick_params(labelbottom=False)
    middle.set_xlabel("Host arm time (seconds from scan start)")
    bottom.set_xlim(0, report["id_ms"])
    bottom.set_ylim(max(1, len(rows)) + 0.5, 0.5)
    indices = range(0, len(rows), max(1, math.ceil(len(rows) / 10)))
    bottom.set_yticks(
        [i + 1 for i in indices], [f"{i + 1}  ·  Ch {rows[i]['channel']}" for i in indices]
    )
    for i, row in enumerate(rows, 1):
        for rx, lane in row.get("receivers", {"0": row}).items():
            times = [frame["offset_ms"] for frame in lane["frames"]]
            y = i + ((-0.15, 0.15)[int(rx)] if "receivers" in row else 0)
            bottom.scatter(
                times,
                [y] * len(times),
                marker="|",
                s=35,
                color="#006a52" if lane["id"] is not None else "#25669e",
            )
    if not report["totals"]["measured_frames"]:
        bottom.text(0.5, 0.5, "No measured frame starts", ha="center", transform=bottom.transAxes)
    bottom.set_title("Measured frame starts inside each ID dwell", fontsize=11, loc="left")
    bottom.set_xlabel("Time from first ID science sample (ms)")
    bottom.set_ylabel(
        "Visit · channel\nUpper row RX0 · lower RX1"
        if "receiver_ids" in report
        else "Visit · channel"
    )
    fig.suptitle(f"Edge and ID timing  ·  {report['started_at'][:19].replace('T', ' ')} UTC")
    return fig


def yields(report):
    fig = Figure(figsize=(8.6, 4.7), layout="constrained")
    ax = fig.subplots()
    for index, ch in enumerate(report["channels"]):
        for delta, key in ((-0.2, "matched"), (0.2, "quiet")):
            x = index + delta
            numerator, denominator = ch[key]["decoded"], ch[key]["eligible"]
            if denominator:
                percent = 100 * numerator / denominator
                ax.bar(x, percent, width=0.35, color=EDGE[key][1])
                ax.text(x, percent + 2, f"{numerator}/{denominator}", ha="center", fontsize=9)
            else:
                ax.text(x, 2, "—", color="#536271", ha="center")
    ax.set(
        xlim=(-0.55, len(report["channels"]) - 0.45),
        ylim=(0, 114),
        ylabel="ID decodes per eligible visit (%)",
        title="Conditional ID yield by preceding edge result",
    )
    ax.set_xticks(
        range(len(report["channels"])), [f"Ch {c['channel']}" for c in report["channels"]]
    )
    ax.legend(
        handles=[
            Line2D([], [], color=EDGE[k][1], lw=7, label=EDGE[k][0]) for k in ("matched", "quiet")
        ],
        loc="upper center",
        ncols=2,
        frameon=False,
    )
    ax.grid(axis="y", alpha=0.2)
    exc = report["totals"]["excluded_pairs"]
    noun = "pair" if exc == 1 else "pairs"
    fig.supxlabel(
        f"Decoded / eligible visits. A dash means zero eligible visits.  ·  {exc} {noun} excluded.",
        fontsize=9,
    )
    return fig


def publish(directory):
    directory = Path(directory)
    manifest = (directory / "run.json").read_bytes()
    run = json.loads(manifest)
    if (
        run["status"] not in TERMINAL
        or run["schema"] not in {"leo.adaptive-id-scan/v1", "leo.adaptive-id-scan/v2"}
        or run["run_id"] != directory.name
    ):
        raise ValueError("a terminal adaptiveID scan with matching identity is required")
    source = digest(manifest)
    path = directory / "report.json"
    if path.exists():
        report = json.loads(path.read_bytes())
        expected = DUAL_SCHEMA if run["schema"].endswith("/v2") else SCHEMA
        if report["schema"] != expected or report["source_manifest_sha256"] != source:
            raise ValueError("published report differs from capture")
        names = list(ARTIFACTS)
        if "algorithm" in report:
            download, plots = adaptid01_report.artifact_names(report["algorithm"])
            if report.get("artifacts") != [*ARTIFACTS, *plots] or report.get("downloads") != [
                download
            ]:
                raise ValueError(f"published {report['algorithm']} artifact manifest differs")
            names.extend((*plots, download))
        for name in names:
            if digest((directory / name).read_bytes()) != report["artifact_sha256"][name]:
                raise ValueError(f"published image changed or download corrupted: {name}")
        return report
    analysis_path = directory / "analysis.json"
    if analysis_path.exists():
        analysis = json.loads(analysis_path.read_bytes())
        if any(
            r["id"].get("measured_epochs") and "measured_starts" not in r["id"]
            for r in analysis["pairs"]
        ):
            # Preserve an older sealed replay and recover individual frame starts from its IQ.
            analysis_path = directory / "frame-replay.json"
            analysis = (
                json.loads(analysis_path.read_bytes())
                if analysis_path.exists()
                else replay(directory)
            )
    else:
        analysis = replay(directory)
    report = build_report(run, analysis, source)
    evidence, analysis = adaptid01_report.prepare_evidence(directory, analysis, run)
    if not analysis_path.exists():
        immutable_json(analysis_path, analysis)
    report["analysis_sha256"] = digest(analysis_path.read_bytes())
    report["artifact_sha256"] = {}
    plots = {ARTIFACTS[0]: lambda: timeline(report), ARTIFACTS[1]: lambda: yields(report)}
    if evidence is not None:
        adaptid01_report.add_summaries(report, evidence)
        download, phase_plots = adaptid01_report.artifact_names(report["algorithm"])
        report["artifact_sha256"][download] = analysis[
            f"{report['algorithm'].lower()}_evidence_sha256"
        ]
        plots.update(
            {
                phase_plots[0]: lambda: adaptid01_report.bit_agreement(report, evidence),
                phase_plots[1]: lambda: adaptid01_report.frame_phase(report, evidence),
            }
        )
    for name, render in plots.items():
        data = io.BytesIO()
        FigureCanvasAgg(render()).print_png(data)
        content = data.getvalue()
        immutable_bytes(directory / name, content)
        report["artifact_sha256"][name] = digest(content)
    immutable_json(path, report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_directory", type=Path)
    args = parser.parse_args(argv)
    report = publish(args.run_directory)
    print(json.dumps({"run_id": report["run_id"], **report["totals"]}))


if __name__ == "__main__":
    main()
