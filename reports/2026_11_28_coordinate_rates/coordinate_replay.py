"""Fold PSS/SSS and measure guarded XYZ signs and three nulls on arbitrary-rate captures."""

import argparse
import hashlib
import json
import math
import struct
import sys
from bisect import bisect_left
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

import numpy as np
from scipy import ndimage

from leo.analysis.starlink.interior_waveform import (
    RATE,
    SLOT,
    SPACING,
    TRIM,
    convert,
    project,
    resource_phase,
    sync_templates,
)
from leo.analysis.starlink.position_probe import axis_model
from leo.analysis.starlink.position_sync import SOURCE_RATE, search_folded_sync
from leo.scanner.position_scan import position_targets

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "2026_11_27_xyz_wide"))
from marker_replay import DATA, refine_slot  # noqa: E402

LABELS = ("first_symbol", "next_symbol", "time_342us", "time_620us", "next_carrier")
T = np.arange(1, 4)[:, None] * SLOT + 8 + np.arange(256)
GUARD = 100000
BIN_ZERO_IF = {
    int(t.target_id.split("-")[0][2:]): t.if_center_hz - 26.5 * SPACING
    for t in position_targets()
    if t.target_id.endswith("-X")
}


def field_model(axis, c, width):
    sss, pn = axis_model("X")[1::2]
    base = 228 + 192 + 60 + 64 * "XYZ".index(axis)
    bins = DATA[base : base + 65]
    scramble = 1 - 2 * pn[(21465 + ((base - 228 + np.arange(64)) ^ 7)) % 32767].astype(int)
    return dict(
        bins=bins,
        sss=sss[bins % 1024],
        resource=resource_phase(bins, pn),
        scramble=scramble,
        rot=np.exp(2j * np.pi * (c - math.floor(c)) * np.arange(256) / 256),
        fft_bins=(bins - math.floor(c)) % 256,
        center=c,
        width=width,
        offsets=(bins - c) * SPACING,
    )


def field(w, start, cfo, m):
    rotation = np.exp(2j * np.pi * (m["center"] * SPACING * T[:, :1] - cfo * T) / RATE)
    spectra = np.fft.fft(w[start + T] * rotation * m["rot"], axis=-1)[:, m["fft_bins"]]
    channel = spectra[0] * m["sss"].conj()
    ok = abs(m["offsets"] + cfo) <= m["width"] / 2 - GUARD
    eligible = np.flatnonzero(ok)
    smooth = np.zeros_like(channel)
    for ix in np.split(eligible, np.flatnonzero(np.diff(m["bins"][eligible]) != 1) + 1):
        if len(ix):
            part = channel[ix]
            slope = np.angle(np.vdot(part[:-1], part[1:]))
            ramp = np.exp(-1j * slope * np.arange(len(ix)))
            smooth[ix] = ndimage.gaussian_filter1d(part * ramp, 1.4) / ramp
    z = -spectra[1:] * smooth.conj() / m["resource"]
    z /= np.maximum(abs(z), 1e-20)
    z[:, ~ok] = np.nan
    return np.array([z[0, :64], z[1, :64], z[0, 1:]]) * m["scramble"]


def bit_scores(values):
    result = []
    for bit in range(64):
        rows = values[:, :4, bit].real
        rows = rows[np.isfinite(rows).all(axis=1)]
        if len(rows) < 8:
            continue
        means = np.array([v.mean(axis=0) for v in np.array_split(rows, 2)])
        direction = 1 if means[0, 0] >= 0 else -1
        delta = direction * rows[:, :1] - rows[:, 1:] * np.sign(rows[:, 1:].mean(axis=0))
        blocks = min(16, len(rows) // 4)
        hits = (np.array([b.mean(axis=0) for b in np.array_split(delta, blocks)]) > 0).sum(axis=0)
        p = max(
            min(1.0, 2 * sum(math.comb(blocks, k) for k in range(int(n), blocks + 1)) / 2**blocks)
            for n in hits
        )
        margin = float(delta.mean(axis=0).min())
        result.append(
            dict(
                bit=bit,
                value=int(direction < 0),
                epochs=len(rows),
                early_late=means[:, 0].tolist(),
                margin=margin,
                p=p,
                blocks=blocks,
                provisional=bool(
                    min(direction * means[:, 0]) >= 0.25 and margin >= 0.15 and p <= 0.05 / 64
                ),
            )
        )
    return result


class FrameWindow(NamedTuple):
    tick: float
    start: int
    lags: tuple[int, int]
    kind: str


def plan_frame_windows(sections, rate, samples, *, boundary_recovery=True):
    """Plan nominal and displaced windows inside one physical dwell, in native samples."""
    n = round(25e-6 * rate)
    forward = (round(342.1e-6 * rate), round(620.3e-6 * rate))
    backward = (-forward[0], -forward[1])
    planned = {}
    groups = [[], [], [], []]
    for section in sections:
        left, right = section["start_sample"], section["end_sample"]
        planned[left] = []
        if not section["qualified"]:
            continue
        excluded = set(section.get("boundary_excluded_slot_samples", ()))
        for tick in section["slot_samples"]:
            start = round(tick - 4e-6 * rate)
            if start < 0 or start + n > samples or (boundary_recovery and tick in excluded):
                continue
            if left <= start and start + n + forward[-1] <= right:
                window = FrameWindow(tick, start, forward, "section")
            elif not boundary_recovery:
                continue
            elif start + n + forward[-1] <= samples:
                window = FrameWindow(tick, start, forward, "internal_edge")
            elif start + backward[-1] >= 0:
                window = FrameWindow(tick, start, backward, "reverse_edge")
            else:
                continue
            priority = 2 * ("outer_timing" in section) + (window.kind != "section")
            groups[priority].append((left, window))
    occupied = []
    for priority, group in enumerate(groups):
        remaining = []
        for left, window in sorted(group, key=lambda item: item[1].start):
            # Keep windows from earlier qualified clocks when a new outer-band
            # proposal covers the same physical extraction.
            i = bisect_left(occupied, window.start - n + 1)
            if i == len(occupied) or occupied[i] >= window.start + n:
                remaining.append((left, window))
        for i, (left, window) in enumerate(remaining):
            if priority and (
                (i and window.start - remaining[i - 1][1].start < n)
                or (i + 1 < len(remaining) and remaining[i + 1][1].start - window.start < n)
            ):
                continue
            planned[left].append(window)
            occupied.append(window.start)
        occupied.sort()
    for windows in planned.values():
        windows.sort(key=lambda w: w.start)
    return planned


def analyze(
    raw,
    rate,
    width,
    c,
    axis,
    section_ms=60,
    known_sections=None,
    *,
    boundary_recovery=False,
    window_plan=None,
    section_bounds=None,
):
    sss = axis_model("X")[1]
    refs = sync_templates(sss, c, width)
    fold_refs = sync_templates(sss, c, 8_000_000)
    m = field_model(axis, c, width)
    ns = len(raw)
    if section_bounds is None:
        edges = np.linspace(0, ns, max(1, round(ns / (section_ms * 0.001 * rate))) + 1, dtype=int)
        section_bounds = zip(edges[:-1], edges[1:], strict=True)
    sections = []
    all_frames = []
    previous_end = 0
    for left, right in section_bounds:
        if not previous_end <= left < right <= ns:
            raise ValueError("Section bounds must be ordered within the physical dwell")
        previous_end = right
        if known_sections is None:
            narrow = project(raw[left:right], rate, SOURCE_RATE, 8_000_000)
            fit = search_folded_sync(narrow[None], fold_refs, fold_entire_visit=True)
        elif left in known_sections:
            fit = SimpleNamespace(**known_sections[left])
        else:
            continue
        info = dict(start_sample=int(left), end_sample=int(right))
        sections.append(info)
        if fit is None:
            info.update(qualified=False)
            continue
        info.update(asdict(fit) if known_sections is None else known_sections[left])
        if not info["qualified"] and not hasattr(fit, "slot_samples"):
            continue
        timings = (
            [left + t * rate / SOURCE_RATE for t in fit.slot_samples]
            if known_sections is None
            else fit.slot_samples
        )
        info["slot_samples"] = [float(t) for t in timings]
    if window_plan is None:
        window_plan = plan_frame_windows(sections, rate, ns, boundary_recovery=boundary_recovery)
    n = round(25e-6 * rate)
    for info in sections:
        if not info["qualified"]:
            continue
        cfo = info["cfo_hz"]
        local = window_plan[info["start_sample"]]
        if boundary_recovery:
            kept = {w.tick for w in local}
            info["boundary_excluded_slot_samples"] = [
                t for t in info["slot_samples"] if t not in kept
            ]
            counts = {"section": 0, "internal_edge": 0, "reverse_edge": 0}
            info["frame_window_gated_epochs"] = counts
        values = []
        for t, start, lags, kind in local:
            wave = convert(raw[start : start + n], rate, 0, width)
            proof = refine_slot(wave[None], refs, round((t - start) * RATE / rate) - TRIM, cfo)
            if proof is None:
                continue
            _, pos, _, s = proof
            if sum(s) < 0.70 or min(s) < 0.25:
                continue
            target = field(wave, pos, cfo, m)
            displaced = [
                field(convert(raw[start + j : start + j + n], rate, 0, width), pos, cfo, m)[0]
                for j in lags
            ]
            row = np.array([target[0], target[1], *displaced, target[2]])
            all_frames.append((float(start + pos * rate / RATE), row))
            values.append(row)
            if boundary_recovery:
                counts[kind] += 1
        info["gated_epochs"] = len(values)
        if values:
            a = np.asarray(values)
            info["bit_scores"] = bit_scores(a)
            info["bpsk_axis_means"] = [
                float(np.mean([abs(np.nanmean(v**2)) for v in a[:, i]])) for i in range(len(LABELS))
            ]
        else:
            info.pop("bit_scores", None)
            info.pop("bpsk_axis_means", None)
    return dict(
        axis=axis,
        rate_hz=rate,
        bandwidth_hz=width,
        center_bin=c,
        guard_hz=GUARD,
        control_order=list(LABELS),
        sections=sections,
    ), all_frames


def job(args):
    path, row, section_ms = args
    file = path / row["path"]
    with file.open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != row["sha256"]:
            raise ValueError(f"raw digest mismatch: {file}")
    rec = row["receipt"]
    rate = rec["source_rate_hz"]
    width = rec["analog_bandwidth_hz"]
    if rec["iq_bytes"] != row["samples"] * 4 or rec["iq_bytes"] != file.stat().st_size:
        raise ValueError("expected single receive lane CI16")
    v = np.memmap(file, dtype="<i2", mode="r").reshape(-1, 2)
    c = (row["observed_if_hz"] - BIN_ZERO_IF[row["channel"]]) / SPACING
    r, _ = analyze(
        v[:, 0].astype("float32") + 1j * v[:, 1], rate, width, c, row["axis"], section_ms
    )
    r.update(
        {
            k: row[k]
            for k in (
                "path",
                "sha256",
                "first_sample_counter",
                "last_sample_counter_exclusive",
                "observed_if_hz",
                "channel",
            )
        }
    )
    return r


def public(path, rate, width, c, axis):
    truth = json.loads(
        (HERE.parent / "2026_11_27_multitrack_code5/fields/reference-and-coverage.json").read_text()
    )
    with path.open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != truth["ut_iq_sha256"]:
            raise ValueError("bad public recording")
    v = np.memmap(path, dtype="<i2", mode="r").reshape(-1, 2)
    raw = project(v[:, 0].astype("float32") + 1j * v[:, 1], 250000000, rate, width, c * SPACING)
    report, records = analyze(raw, rate, width, c, axis)
    a = json.loads(path.with_name("sliceInfo.json").read_text())["frameSet"]
    reference = {r["frame"]: r["position_ecef_m"]["XYZ".index(axis)] for r in truth["ut_reference"]}
    report["frame_checks"] = []
    for i, t in zip(a["index"], a["toa_s"], strict=True):
        if not records:
            break
        tag, val = min(records, key=lambda v: abs(v[0] / rate - t))
        if abs(tag / rate - t) > 0.6e-6:
            continue
        word = int.from_bytes(struct.pack(">d", reference[i]), "big")
        bits = np.array([bool((word >> n) & 1) for n in range(64)])
        ok = np.isfinite(val)
        report["frame_checks"].append(
            dict(
                frame=i,
                observed=ok.sum(axis=1).tolist(),
                errors=(((val.real < 0) != bits) & ok).sum(axis=1).tolist(),
            )
        )
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--public", action="store_true")
    p.add_argument("--rate", type=int)
    p.add_argument("--width", type=int)
    p.add_argument("--center-bin", type=float)
    p.add_argument("--axis", choices=("X", "Y", "Z"), default="X")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--section-ms", type=int, default=60)
    a = p.parse_args()
    if a.public:
        result = public(a.source, a.rate, a.width, a.center_bin, a.axis)
    else:
        log = [json.loads(line) for line in (a.source / "capture.jsonl").read_text().splitlines()]
        if log[-1]["event"] != "terminal":
            raise ValueError("wait for sealed capture")
        jobs = [
            (a.source, r, a.section_ms)
            for r in log
            if r["event"] == "capture" and r["axis"] in ("X", "Y", "Z")
        ]
        with ProcessPoolExecutor(max_workers=a.workers) as ex:
            result = list(ex.map(job, jobs))
    a.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
