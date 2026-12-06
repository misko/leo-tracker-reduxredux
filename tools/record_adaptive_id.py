"""Run a bounded adaptive edge/ID scan on a single physical RX0 at 10 MS/s."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import secrets
import shutil
import signal
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import Event

import numpy as np

from leo.acquisition.adaptive_id import (
    BANKS,
    BLOCK_BYTES,
    BLOCK_MS,
    RATE,
    WIDTH,
    frequencies,
    open_receiver,
)
from leo.acquisition.ppu_quality import signed12_ci16_quality
from tools.run_satellite_id_scan import RADIO_LOCK, lock, write_json

DEFAULT_ROOT = Path("/srv/bulk/leo/rooftop-minute/adaptive-id")
SERIALS = {
    "192.168.1.20": "1040005e0b100007100010000bf33a5d4d",
    "192.168.1.15": "104000b29905000e17000800065934759d",
}


class PairScheduler:
    """Select whole pairs, with either ID-confirmed revisits or balanced blocks."""

    def __init__(self, channels, seed, selection="id-weighted"):
        self.channels = tuple(channels)
        self.rng = random.Random(seed)
        self.selection = selection
        self.remaining = []
        self.last_visit = {}
        self.last_detection = {}

    def select(self, index, now):
        if self.selection == "balanced":
            if not self.remaining:
                self.remaining = list(self.channels)
            probability = 1 / len(self.remaining)
            ch = self.remaining.pop(self.rng.randrange(len(self.remaining)))
            return ch, {
                "reason": "balanced_block",
                "block": index // len(self.channels),
                "selection_probability": probability,
            }
        weights = {
            ch: 1 + 2 * max(0, 1 - (now - self.last_detection.get(ch, -math.inf)) / 5.0)
            for ch in self.channels
        }
        unvisited = [ch for ch in self.channels if ch not in self.last_visit]
        probability = 1.0
        if unvisited:
            selected, reason = unvisited[0], "initial_coverage"
        else:
            oldest = min(self.channels, key=self.last_visit.__getitem__)
            if index - self.last_visit[oldest] >= 2 * len(self.channels):
                selected, reason = oldest, "coverage_deadline"
            else:
                (selected,) = self.rng.choices(self.channels, weights=weights.values())
                reason = "weighted"
                probability = weights[selected] / sum(weights.values())
        self.last_visit[selected] = index
        return selected, {
            "reason": reason,
            "weights": weights,
            "selection_probability": probability,
        }

    def feedback(self, channel, evidence, observed_s):
        if evidence["activity_state"] == "id_confirmed_active" and evidence["training_label"] == 1:
            self.last_detection[channel] = observed_s


def plan(*, bank, edge, pairs, seconds, edge_ms, id_ms, gain_db, seed, selection="id-weighted"):
    policies = {
        "id-weighted": "id-confirmed-weighted-pairs-v1",
        "balanced": "balanced-permuted-pairs-v1",
    }
    if selection not in policies:
        raise ValueError("selection must be id-weighted or balanced")
    if pairs < 1 or not math.isfinite(seconds) or not 0 < seconds <= 1800:
        raise ValueError(
            "positive pair count and a wall-time limit of at most 1800 seconds required"
        )
    if any(ms < BLOCK_MS or ms > 1000 or ms % BLOCK_MS for ms in (edge_ms, id_ms)):
        raise ValueError("each dwell must be a 20 ms multiple between 20 and 1000 ms")
    if seconds < (edge_ms + id_ms + 4 * BLOCK_MS) / 1000:
        raise ValueError("time limit cannot fit one full edge/ID pair with guards and witnesses")
    if not math.isfinite(gain_db) or not 0 <= gain_db <= 73:
        raise ValueError("gain outside the AD9361 manual range")
    return {
        "schema": "leo.adaptive-id-scan/v1",
        "bank": bank,
        "edge": edge,
        "targets": frequencies(bank, edge),
        "sample_rate_hz": RATE,
        "rf_bandwidth_hz": WIDTH,
        "receiver_ids": [0],
        "gain_mode": "manual",
        "gain_db": gain_db,
        "edge_ms": edge_ms,
        "id_ms": id_ms,
        "guard_ms": BLOCK_MS,
        "witness_ms": BLOCK_MS,
        "max_pairs": pairs,
        "seconds": seconds,
        "seed": seed,
        "lnb_lo_hypothesis_hz": 9_750_000_000 if bank == "1-4" else 10_600_000_000,
        "selection_mode": selection,
        "policy": policies[selection],
        "pilot_role": "shadow_only",
        "capture_id_algorithm": "ADAPTID02",
    }


def save_dwell(folder, index, role, dwell):
    name = f"pair-{index:05d}-{role}"
    record = dict(dwell.receipt)
    flags, quality = signed12_ci16_quality(np.frombuffer(dwell.iq, dtype="<i2").reshape(-1, 1, 2))
    record.update(quality, quality_flags=list(flags))
    for payload, suffix, key, hash_key in (
        (dwell.iq, ".ci16", "file", "sha256"),
        (dwell.metadata, ".spc1", "metadata_file", "metadata_sha256"),
        (dwell.witness, "-witness.ci16", "witness_file", "witness_sha256"),
    ):
        path = folder / (name + suffix)
        with path.open("xb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        record.update({key: path.name, hash_key: hashlib.sha256(payload).hexdigest()})
    return record


def capture_pairs(
    folder, config, backend, detect_edge, id_reader, *, stop, monotonic=time.monotonic
):
    """Each pair captures the two tunings before either hashing or inference."""
    folder.mkdir(parents=True, exist_ok=False)
    run = dict(config, run_id=folder.name, status="starting", pairs=[], restoration=None)
    manifest = folder / "run.json"
    write_json(manifest, run)
    scheduler = PairScheduler(config["targets"], config["seed"], config["selection_mode"])
    deadline = monotonic() + config["seconds"]
    receiver = None
    try:
        with backend() as receiver:
            run["status"] = "running"
            for index in range(config["max_pairs"]):
                # A new pair includes a guard and a witness on each tuning.
                minimum_s = (config["edge_ms"] + config["id_ms"] + 4 * BLOCK_MS) / 1000
                if stop.is_set() or monotonic() + minimum_s > deadline:
                    break
                pair_bytes = (config["edge_ms"] + config["id_ms"] + 2 * BLOCK_MS) * RATE // 1000 * 4
                if shutil.disk_usage(folder).free < pair_bytes + 2 * BLOCK_BYTES:
                    raise RuntimeError("insufficient space to seal the next pair")
                channel, selection = scheduler.select(index, monotonic())
                f = config["targets"][channel]
                row = {
                    "pair_index": index,
                    "channel": channel,
                    "selection": selection,
                    "edge": None,
                    "id": None,
                    "pilot": None,
                    "id_evidence": None,
                    "activity_state": "incomplete",
                    "training_label": None,
                    "status": "capturing",
                }
                run["pairs"].append(row)
                write_json(manifest, run)
                edge = receiver.capture(f["edge"], config["edge_ms"])
                try:
                    identity = receiver.capture(f["id"], config["id_ms"])
                    observed_s = monotonic()
                finally:
                    # Also retain a verified edge when its ID acquisition fails.
                    row["edge"] = save_dwell(folder, index, "edge", edge)
                row["id"] = save_dwell(folder, index, "id", identity)
                gap = identity.receipt["first_sample_counter"] - edge.receipt["end_sample_counter"]
                minimum_gap = len(edge.witness) // 4 + identity.receipt["guard_samples"]
                if gap < minimum_gap or identity.receipt["stream_id"] == edge.receipt["stream_id"]:
                    raise ValueError(
                        "pair counters must span the edge witness and ID guard on distinct streams"
                    )
                row.update(
                    status="complete",
                    edge_end_to_id_start_samples=gap,
                    observed_monotonic_s=observed_s,
                )
                write_json(manifest, run)
                try:
                    evidence = id_reader(
                        np.frombuffer(identity.iq, dtype="<i2").reshape(-1, 2),
                        channel=channel,
                        actual_if_hz=identity.receipt["actual_if_hz"],
                        quality_flags=row["id"]["quality_flags"],
                    )
                except Exception as exc:
                    evidence = {
                        "status": "error",
                        "activity_state": "error",
                        "training_label": None,
                        "error": str(exc),
                    }
                row.update(
                    id_evidence=evidence,
                    activity_state=evidence["activity_state"],
                    training_label=evidence["training_label"],
                    id_scored_after_observation_ms=(monotonic() - observed_s) * 1000,
                )
                scheduler.feedback(channel, evidence, observed_s)
                write_json(manifest, run)
                try:
                    result = detect_edge(
                        np.frombuffer(edge.iq, dtype="<i2").reshape(-1, 2),
                        channel=channel,
                        edge=config["edge"],
                        actual_if_hz=edge.receipt["actual_if_hz"],
                    )
                except Exception as exc:
                    result = {
                        "status": "detector_error",
                        "detected": False,
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                row["pilot"] = result | {"quality_flags": row["edge"]["quality_flags"]}
                write_json(manifest, run)
        if stop.is_set():
            run["status"] = "stopped"
        elif len(run["pairs"]) < config["max_pairs"]:
            run["status"] = "time_limit"
        else:
            run["status"] = "complete"
    except BaseException as exc:
        run.update(status="failed", error=f"{type(exc).__name__}: {exc}")
        if run["pairs"] and run["pairs"][-1]["status"] == "capturing":
            run["pairs"][-1]["status"] = "incomplete"
        raise
    finally:
        run["restoration"] = receiver.restoration if receiver is not None else None
        write_json(manifest, run)
    return run


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "capture"))
    parser.add_argument("--bank", choices=BANKS, default="1-4")
    parser.add_argument("--edge", choices=("lower", "upper"), default="lower")
    parser.add_argument("--pairs", type=int, default=8)
    parser.add_argument("--seconds", type=float, default=300)
    parser.add_argument("--edge-ms", type=int, default=120)
    parser.add_argument("--id-ms", type=int, default=240)
    parser.add_argument("--gain-db", type=float, default=40)
    parser.add_argument("--seed", type=int)
    parser.add_argument(
        "--selection",
        choices=("id-weighted", "balanced"),
        default="id-weighted",
        help=(
            "weight revisits by lock plus accepted spacecraft ID, "
            "or sample each bank channel once per shuffled block"
        ),
    )
    parser.add_argument("--host", choices=SERIALS, default="192.168.1.20")
    parser.add_argument("--serial", help="additional check against the station serial for --host")
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    args = parser.parse_args(argv)
    serial = SERIALS[args.host]
    if args.serial and args.serial != serial:
        parser.error("supplied serial differs from the station identity")
    try:
        cfg = plan(
            bank=args.bank,
            edge=args.edge,
            pairs=args.pairs,
            seconds=args.seconds,
            edge_ms=args.edge_ms,
            id_ms=args.id_ms,
            gain_db=args.gain_db,
            selection=args.selection,
            seed=args.seed if args.seed is not None else secrets.randbits(63),
        )
    except ValueError as exc:
        parser.error(str(exc))
    cfg.update(host=args.host, serial=serial)
    if args.action == "plan":
        print(json.dumps(cfg, indent=2))
        return
    if args.root.resolve().is_relative_to("/srv/bulk") and not Path("/srv/bulk").is_mount():
        raise RuntimeError("station bulk volume is not mounted")
    from pluto_plus.hardware.preflight import verify_metadata_runtime

    from leo.scanner.adaptive_id_detection import detect_edge
    from leo.scanner.adaptive_id_evidence import analyze_adaptid02_capture_leg

    verify_metadata_runtime(3)
    scripts = os.environ.get("PLUTO_V065_SCRIPTS", "/opt/leo-rooftop-minute/current/v065")
    sys.path.insert(0, scripts)
    try:
        import capture as baseline
    finally:
        sys.path.pop(0)

    @contextmanager
    def backend():
        with (
            lock(RADIO_LOCK, wait=False),
            open_receiver(args.host, serial, args.gain_db, baseline) as rx,
        ):
            yield rx

    stop = Event()
    previous = {
        sig: signal.signal(sig, lambda *_: stop.set()) for sig in (signal.SIGINT, signal.SIGTERM)
    }
    try:
        start = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        folder = args.root / f"adaptive-id-{start}-{uuid.uuid4().hex[:8]}"
        run = capture_pairs(
            folder, cfg, backend, detect_edge, analyze_adaptid02_capture_leg, stop=stop
        )
        print(
            json.dumps({"path": str(folder), "status": run["status"], "pairs": len(run["pairs"])})
        )
    finally:
        for sig, old in previous.items():
            signal.signal(sig, old)


if __name__ == "__main__":
    main()
