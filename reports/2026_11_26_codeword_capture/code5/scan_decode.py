"""Read a single acquisition's CI16 files using only its recorded bandwidth."""

import argparse
import hashlib
import json
import os
import time
from datetime import datetime
from pathlib import Path

import dwell_id
import dwell_screen
import narrow_directory as nd
import numpy as np
import pooled_decision
import pooled_id as pool
import ten_msps as ten
from scan_fragments import evaluate_lower, observations
from scipy import io


def read_manifest(path):
    manifest = json.loads(path.read_text())
    segments = []
    previous_end = -float("inf")
    for source in manifest["segments"]:
        entry = dict(source)
        iq = (path.parent / entry["path"]).resolve()
        rate = entry["sample_rate_hz"]
        width = entry["usable_bandwidth_hz"]
        center = entry["center_bin"]
        start = datetime.fromisoformat(entry["start_utc"].replace("Z", "+00:00"))
        if start.tzinfo is None:
            raise ValueError("segment start_utc needs a timezone")
        if rate not in ten.WIDTH or not 0 < width <= rate or not isinstance(center, int):
            raise ValueError("unsupported bandwidth, sample rate or carrier")
        if abs(entry.get("center_offset_hz", center * nd.SPACING) - center * nd.SPACING) > 100:
            raise ValueError("actual center differs from the requested carrier by more than 100 Hz")
        if rate == 10_000_000 and (center, width) != (-71, 8_000_000):
            raise ValueError("the frozen 10 MS/s reader requires bin -71 and 8 MHz")
        size = iq.stat().st_size
        if (
            size == 0
            or size % 4
            or entry.get("sample_count", entry.get("samples", size // 4)) != size // 4
        ):
            raise ValueError("CI16 sample count and file length must agree")
        if start.timestamp() < previous_end - 1e-6:
            raise ValueError("time intervals must be independently recorded and in order")
        with iq.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != entry["sha256"]:
            raise ValueError(f"IQ digest mismatch for {iq.name}")
        if any(old["sha256"] == digest or old["absolute_path"] == iq for old in segments):
            raise ValueError("duplicate segment would repeat samples in this scan")
        entry.update(absolute_path=iq, samples=size // 4, timestamp=start.timestamp())
        previous_end = start.timestamp() + entry["samples"] / rate
        segments.append(entry)
    if not segments or len({(s["sample_rate_hz"], s["channel"]) for s in segments}) != 1:
        raise ValueError("a scan needs segments from a single rate and channel")
    return manifest["scan_id"], segments


def acquire(raw, rate, width, center, block, sss):
    refs = nd.sync_templates(sss, center, width)
    fine = [r[::4] for r in refs]
    native = [r[:: nd.RATE // rate] for r in refs]
    banks = [
        [
            np.ascontiguousarray(
                t * np.exp(2j * np.pi * f * np.arange(len(t)) / rate) / np.linalg.norm(t),
                dtype=np.complex64,
            )
            for t in native
        ]
        for f in (-250000, 0, 250000)
    ]
    seeds = []
    for i in range(0, len(raw), block):
        row = raw[i : i + block]
        if len(row) < rate * 0.008:
            continue
        data = row[:, 0].astype("float32") + 1j * row[:, 1].astype("float32")
        for index, cfo in dwell_screen.screen(data, rate, banks, candidate_gate=0.90):
            left = index - round(6.2e-6 * rate)
            size = round(25.6e-6 * rate)
            if left < 0 or left + size > len(data):
                continue
            win = nd.convert(data[left : left + size], rate, 0, width)[::4]
            pos, freq, quality = dwell_id.refine(win, 90, cfo, fine)
            seeds.append([(i + left) * 1e7 / rate + pos * 1e7 / ten.RATE, freq, quality])
    return seeds


def fine_sync_seeds(raw, rate, width, center, block, sss):
    """Test at most three fixed DMA blocks for an isolated, oversampled 750 Hz fold."""
    refs = [r[::4] for r in nd.sync_templates(sss, center, width)]
    seeds = []
    nblock = len(raw) // block
    if not nblock:
        return seeds
    for b in sorted({0, (nblock - 1) // 2, nblock - 1}):
        low = b * block
        v = raw[low : low + block]
        iq = nd.convert(v[:, 0].astype("float32") + 1j * v[:, 1], rate, 0, width)[::4]
        hits, peaks, _, _ = ten.cadence_search(iq, refs, 400000, 100000, 1.15)
        if peaks[0][1] <= 3 * peaks[1][1]:
            continue
        for group, pos, cfo, _ in hits:
            if group or pos < 5 or pos + 160 >= len(iq):
                continue
            start, freq, quality = dwell_id.refine(iq, pos, cfo, refs)
            seeds.append([low * 1e7 / rate + start * 1e7 / ten.RATE, freq, quality])
    return seeds


def relay_states(model, time_s):
    labels = np.full(len(time_s), -1, dtype=np.int8)
    if model and model["status"] == "qualified":
        period = float(model["period_s"])
        guard = float(model["edge_guard_s"])
        if (
            period <= 0
            or not (0 <= guard < period / 4)
            or model["sample_origin"] != "first_complex_sample"
        ):
            raise ValueError("invalid relay model")
        phase = ((time_s - float(model["first_state0_edge_s"])) / period) % 1
        distance = np.minimum(phase % 0.5, 0.5 - phase % 0.5) * period
        keep = (
            (time_s >= model.get("local_start_s", 0))
            & (time_s < model["end_s"])
            & (distance > guard)
        )
        labels[keep] = (phase[keep] >= 0.5).astype(np.int8)
    return labels


def full_fit(z, q, wrong, off, null):
    group = {
        "correct": pool.fit(z, q),
        **{f"shift_{s:+d}": pool.fit(z, q, s) for s in (-2, -1, 1, 2)},
        "wrong_slot": pool.fit(wrong, q),
        "wrong_time": pool.fit(off, q),
        "phase_null": pool.fit(null, q),
    }
    return {
        "decision": pooled_decision.assess({"groups": {"all": group}}),
        "fits": {
            name: {k: row[k] for k in ("all_words_equal_weight", "all_words_sync_weight")}
            for name, row in group.items()
        },
    }


def full_reports(raw, t, f, sss, labels):
    z, wrong, q = pool.extract(raw, t, f, sss)
    off, _, _ = pool.extract(raw, t + 3200, f, sss)
    null, _, _ = pool.extract(raw, t, f, sss, phase_null=True)
    info = full_fit(z, q, wrong, off, null)
    info["relay_state_checks"] = {}
    for number, name in enumerate(("A", "B")):
        keep = labels == number
        evidence = {"epochs": int(keep.sum())}
        if keep.sum() >= 16:
            evidence.update(full_fit(z[keep], q[keep], wrong[keep], off[keep], null[keep]))
        info["relay_state_checks"][name] = evidence
    return info


def full_decision(infos):
    evidence = []
    for i, info in enumerate(infos):
        mixed = info.get("decision", {})
        if mixed.get("number") is not None:
            evidence.append((mixed["number"], i, "mixed"))
        states = info.get("relay_state_checks", {})
        state_controls = any(
            row.get("decision", {}).get("qualified_controls") for row in states.values()
        )
        for name, row in states.items():
            number = row.get("decision", {}).get("number")
            if number is not None:
                evidence.append((number, i, name))
        if (
            state_controls
            and mixed.get("number") is None
            and any(seg == i for _, seg, _ in evidence)
        ):
            return None, "Another relay state's independently fitted control also qualifies."
    numbers = {number for number, _, _ in evidence}
    if len(numbers) > 1:
        return None, "Independently qualifying segments or relay states disagree on the field."
    if not numbers:
        return (
            None,
            "No primary or guarded state result cleared the shifted-map and null controls.",
        )
    sources = ", ".join(f"segment {i + 1} {name}" for _, i, name in evidence)
    return (
        numbers.pop(),
        f"Supported by {sources} under the L=24 map. The directory CRC lies outside the passband.",
    )


def lower_decision(obs, midpoint, many, shared_relay):
    primary, details = evaluate_lower(obs, midpoint)
    if not obs:
        return primary, details
    candidates = []

    def gather(group, name):
        if not group:
            return
        # Compare earlier and later RF observations on one tuning. Different tuned bins
        # can sample different spacecraft or physically opposite relay states.
        unique = sorted({int(s["center"][0]) for s in group})
        for center in unique:
            visits = [s for s in group if int(s["center"][0]) == center]
            if many and (
                sum(bool(np.all(s["time"] < midpoint)) for s in visits) < 1
                or sum(bool(np.all(s["time"] >= midpoint)) for s in visits) < 1
            ):
                continue
            res, checks = evaluate_lower(visits, midpoint)
            details.setdefault("same_tuning_checks", {}).setdefault(name, {})[str(center)] = {
                "decision": res,
                "evidence": checks,
                "visits": len(visits),
            }
            if res["status"] == "fragment" and res["id_mask"].bit_count() >= 4:
                candidates.append((res, center, name))

    gather(obs, "mixed")
    for label, name in enumerate(("A", "B")):
        group = [
            {k: v[s["relay"] == label] for k, v in s.items()}
            for s in obs
            if (s["relay"] == label).any()
        ]
        if shared_relay or not many:
            gather(group, name)
    primary.update(
        status="abstain",
        number_low15=None,
        id_mask=None,
        fragment_value=None,
        detail="No same-tuning fragment with four ID bits cleared both halves and controls.",
    )
    if candidates:
        for (a, _, _), (b, _, _) in ((a, b) for a in candidates for b in candidates):
            if (a["fragment_value"] ^ b["fragment_value"]) & a["id_mask"] & b["id_mask"]:
                primary["detail"] = (
                    "Repeated fragment signs on the same or overlapping carriers disagree."
                )
                return primary, details
        # Publish one directly repeated mask at one tuning.
        primary, center, name = max(candidates, key=lambda item: item[0]["id_mask"].bit_count())
        primary = {
            **primary,
            "relay": name if name in ("A", "B") else None,
            "detail": f"Earlier and later {name} epochs repeat this L=24 fragment at bin {center}.",
        }
    return primary, details


def read_segment(entry, sss, model):
    rate = entry["sample_rate_hz"]
    center = entry["center_bin"]
    width = entry["usable_bandwidth_hz"]
    raw = np.memmap(entry["absolute_path"], dtype="<i2", mode="r").reshape(-1, 2)
    block = int(entry.get("samples_per_block", round(rate * 0.025 / 1024) * 1024))
    if block < rate * 0.008:
        raise ValueError("DMA block must contain at least eight milliseconds")
    seeds = acquire(raw, rate, width, center, block, sss)
    info = {k: entry[k] for k in ("path", "sha256", "samples", "center_bin", "start_utc")}
    info.update(sync_proposals=len(seeds), samples_per_block=block, epochs=0)
    if rate == 2_500_000:
        fine = fine_sync_seeds(raw, rate, width, center, block, sss)
        info["fine_sync_proposals"] = len(fine)
        if len(fine) >= 8:
            try:
                fine_t, _, _, _ = pool.timing_track(fine, len(raw) * 1e7 / rate)
            except ValueError:
                pass
            else:
                if len(fine_t) >= 16:
                    seeds = fine
                    info["timing_source"] = "independently isolated oversampled PSS/SSS fold"
    if len(seeds) < 8:
        info["reason"] = "fewer than eight PSS/SSS proposals"
        return info, None
    try:
        t, f, _, track = pool.timing_track(seeds, len(raw) * 1e7 / rate)
    except ValueError as exc:
        info["reason"] = str(exc)
        return info, None
    info.update(track=track, epochs=len(t))
    if len(t) < 16:
        info["reason"] = "fewer than sixteen track epochs"
        return info, None
    labels = relay_states(model, t / 1e7)
    if rate == 10_000_000:
        info.update(full_reports(raw, t, f, sss, labels))
        return info, None
    rows = observations(raw, t, f, sss, center, rate, width, entry["timestamp"])
    rows["relay"] = labels
    return info, rows


def decode(path, sss_path, model_path=None):
    began = time.monotonic()
    scan, entries = read_manifest(path)
    models = {}
    shared_relay = False
    if model_path:
        masks = json.loads(model_path.read_text())
        if (
            masks["scan_id"] != scan
            or masks["input_manifest_sha256"] != hashlib.sha256(path.read_bytes()).hexdigest()
        ):
            raise ValueError("relay masks do not match this scan")
        models = {row["iq_sha256"]: row for row in masks["segments"]}
        joint = masks.get("joint_model") or {}
        shared_relay = joint.get("status") == "qualified" and all(
            m.get("source") == "joint_visit_power"
            for m in models.values()
            if m["status"] == "qualified"
        )
        if set(models) != {e["sha256"] for e in entries}:
            raise ValueError("relay masks do not cover exactly this scan's segments")
    if hashlib.sha256(sss_path.read_bytes()).hexdigest() != nd.SSS_SHA:
        raise ValueError("SSS reference digest mismatch")
    sss = io.loadmat(sss_path)["sssVecFull"].ravel()
    infos, obs = [], []
    for entry in entries:
        info, rows = read_segment(entry, sss, models.get(entry["sha256"]))
        infos.append(info)
        if rows is not None:
            obs.append(rows)
    rate = entries[0]["sample_rate_hz"]
    summary = dict(status="abstain", number_low15=None, id_mask=None, fragment_value=None)
    details = {}
    if rate == 10_000_000:
        number, detail = full_decision(infos)
        if number is not None:
            summary.update(status="conditional_id", number_low15=number, id_mask=32767)
            states = {
                name
                for row in infos
                for name, group in row.get("relay_state_checks", {}).items()
                if group.get("decision", {}).get("number") == number
            }
            if len(states) == 1:
                summary["relay"] = states.pop()
        summary["detail"] = detail
    else:
        midpoint = (
            entries[0]["timestamp"] + entries[-1]["timestamp"] + entries[-1]["samples"] / rate
        ) / 2
        summary, details = lower_decision(obs, midpoint, len(entries) > 1, shared_relay)
    qualified = sum(m["status"] == "qualified" for m in models.values())
    summary.setdefault("relay", None)
    freq = infos[0].get("track", {}).get("cfo_median") if len(infos) == 1 else None
    summary.update(
        scan_id=scan,
        sample_rate_hz=rate,
        channel=entries[0]["channel"],
        doppler_hz=freq,
        doppler_metric="Measured CFO including receiver/LO error.",
        independent_segments=len(entries),
        epochs=sum(r["epochs"] for r in infos),
        relay_evidence=(
            f"{qualified}/{len(entries)} segments have independently fitted power-state masks; "
            "voltage unassigned. The primary fit includes both states."
            if qualified
            else "Unknown relay phase; primary fit includes every available epoch."
        ),
    )
    return dict(
        schema_version=1,
        summary=summary,
        segments=infos,
        lower_rate_checks=details,
        elapsed_s=round(time.monotonic() - began, 3),
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("manifest", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--sss", type=Path, default=Path(__file__).with_name("sssVec.mat"))
    p.add_argument(
        "--relay-intervals",
        type=Path,
        help="independent per-segment power models bound to this manifest",
    )
    a = p.parse_args()
    report = decode(a.manifest, a.sss, a.relay_intervals)
    tmp = a.output.with_name(f".{a.output.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    tmp.replace(a.output)
    print(json.dumps(report["summary"]))


if __name__ == "__main__":
    main()
