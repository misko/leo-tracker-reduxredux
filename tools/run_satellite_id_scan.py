"""Acquire one bounded Code 5 scan, or replay a queued scan from the station RAID."""

import argparse
import fcntl
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

DEFAULT_ROOT = Path("/srv/bulk/leo/satellite-id-scans")
RADIO_LOCK = Path("/run/leo-adaptive-pipeline.lock")
DEFAULT_DECODER = Path("/opt/leo-satellite-id/decoder/current/run")
RATES = {
    10_000_000: (8_000_000, (-71,), 1),
    5_000_000: (4_700_000, (-76, -72, -66), 3),
    2_500_000: (2_300_000, (-75, -74, -73, -67, -61), 3),
}
# Matches the existing shared scan scheduler's default capture-space reserve.
RESERVE = 30_000_000_000


def utc():
    return datetime.now(UTC).isoformat()


def write_json(path, value):
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}")
    with temp.open("x") as stream:
        json.dump(value, stream, allow_nan=False, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    temp.replace(path)
    directory = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


@contextmanager
def lock(path, *, wait):
    with path.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        yield


def make_plan(rate, rng, seconds=45):
    width, bins, cycles = RATES[rate]
    duration = seconds / (len(bins) * cycles)
    visits = []
    for _ in range(cycles):
        for k in rng.sample(bins, len(bins)):
            name = f"id-{len(visits):02d}-k{k}"
            visits.append((2, name, rate, width, k, duration))
    return visits


def publish(root, run, row):
    with lock(root / ".index.lock", wait=True):
        output = root / "index.json"
        previous = json.loads(output.read_text())["scans"] if output.exists() else []
        rows = [r for r in previous if r["scan_id"] != row["scan_id"]]
        rows.append(row)
        rows.sort(key=lambda r: r["started_at"], reverse=True)
        write_json(run / "summary.json", row)
        write_json(output, {"schema_version": 1, "updated_at": utc(), "scans": rows[:288]})


def scan_manifest(scan_id, receipt):
    if (
        not receipt["restored"]
        or not receipt["captures"]
        or not all(c["complete"] for c in receipt["captures"])
    ):
        raise ValueError("Unsealed capture or station restoration incomplete")
    segments = [
        dict(
            path="iq/" + c["file"],
            sample_rate_hz=c["readback"]["rate"],
            usable_bandwidth_hz=c["readback"]["width"],
            center_bin=c["bin"],
            center_offset_hz=c["offset_from_zero"],
            center_if_hz=c["readback"]["lo"],
            start_utc=c["started"],
            end_utc=c["ended"],
            channel=c["channel"],
            sha256=c["sha256"],
            sample_count=c["byte_count"] // 4,
            **{k: c[k] for k in ("samples_per_block", "host_monotonic_ns_before_dwell") if k in c},
        )
        for c in receipt["captures"]
    ]
    return {
        "schema_version": 1,
        "scan_id": scan_id,
        "segments": segments,
        "relay_evidence": "Unlogged relay. Each scan requires an independent phase fit.",
    }


def decision_summary(result):
    summary = result["summary"]
    status = summary["status"]
    if status not in ("conditional_id", "fragment", "abstain"):
        raise ValueError("Unrecognized decoder status")
    number = summary.get("number_low15")
    if status == "conditional_id":
        if type(number) is not int or not 0 <= number <= 0x7FFF:
            raise ValueError("Conditional decision needs a valid 15-bit value")
    elif number is not None:
        raise ValueError("Incomplete decision cannot publish a spacecraft number")
    if status == "fragment":
        mask, value = summary.get("id_mask"), summary.get("fragment_value")
        if (
            type(mask) is not int
            or not 0 < mask <= 0x7FFF
            or type(value) is not int
            or value < 0
            or value & ~mask
        ):
            raise ValueError("Invalid masked ID fragment")
    return {
        key: summary[key]
        for key in (
            "status",
            "number_low15",
            "id_mask",
            "fragment_value",
            "relay",
            "relay_evidence",
            "detail",
            "control_frames",
            "doppler_hz",
        )
        if key in summary
    }


def capture_one(root, scan_id, rate, run_radio, radio_lock=RADIO_LOCK, seconds=45):
    run = root / "scans" / scan_id
    run.parent.mkdir(parents=True, exist_ok=True)
    try:
        run.mkdir()
    except FileExistsError:
        return  # Each UTC slot admits at most one capture even after a restart.
    visits = make_plan(rate, random.SystemRandom(), seconds)
    bins = [v[4] for v in visits]
    row = dict(
        scan_id=scan_id,
        started_at=utc(),
        ended_at=None,
        sample_rate_hz=rate,
        bandwidth_hz=visits[0][3],
        channel=2,
        center_if_hz=round(1_325_117_187.5 + bins[0] * 234375),
        signed_bin=bins[0],
        tuning_bins=bins,
        status="pending",
        number_low15=None,
        id_mask=None,
        fragment_value=None,
        relay=None,
        relay_evidence="No voltage readback",
        detail="Capture starting",
    )
    write_json(run / "plan.json", {"scan_id": scan_id, "visits": visits})
    queue = root / "queue"
    queue.mkdir(exist_ok=True)
    publish(root, run, row)
    (queue / scan_id).touch()
    try:
        expected = int(seconds * rate * 4)
        if shutil.disk_usage(root).free < expected + RESERVE:
            raise RuntimeError("Insufficient RAID capture reserve")
        try:
            with lock(radio_lock, wait=False):
                run_radio(run / "iq", visits)
        except BlockingIOError as exc:
            raise RuntimeError("Station radio is occupied") from exc
        receipt = json.loads((run / "iq" / "receipt.json").read_text())
        manifest = scan_manifest(scan_id, receipt)
        first = manifest["segments"][0]
        row.update(
            ended_at=receipt["ended"],
            center_if_hz=first["center_if_hz"],
            bandwidth_hz=first["usable_bandwidth_hz"],
            detail="Capture sealed and queued for replay",
        )
        publish(root, run, row)
        write_json(run / "manifest.json", manifest)
    except Exception as exc:
        row.update(status="error", ended_at=utc(), detail=str(exc))
        publish(root, run, row)
        raise


def decode_one(root, decoder, relay_tool=None):
    queue = root / "queue"
    if not queue.is_dir():
        return
    with lock(root / ".decoder.lock", wait=False):
        for ticket in sorted(queue.iterdir()):
            if ticket.name.startswith("."):
                continue
            run = root / "scans" / ticket.name
            row = json.loads((run / "summary.json").read_text())
            manifest = run / "manifest.json"
            if row["status"] != "pending":
                ticket.unlink()
                continue
            if not manifest.is_file():
                if time.time() - ticket.stat().st_mtime <= 180:
                    continue
                row.update(status="error", detail="Capture interrupted before sealing")
                publish(root, run, row)
                ticket.unlink()
                continue
            attempt = int(ticket.read_text().strip() or "0") + 1
            if attempt > 3:
                row.update(status="error", detail="Replay interrupted on three attempts")
                publish(root, run, row)
                ticket.unlink()
                continue
            write_json(ticket, attempt)
            try:
                decoder_entry = Path(decoder).resolve()
                relay_entry = Path(relay_tool).resolve() if relay_tool else None
                write_json(
                    run / "replay.json",
                    {
                        "scan_id": ticket.name,
                        "attempt": attempt,
                        "started_at": utc(),
                        "decoder": str(decoder_entry),
                        "relay_tool": str(relay_entry) if relay_entry else None,
                    },
                )
                command = [str(decoder_entry), str(manifest), str(run / "decision.json")]
                if relay_tool:
                    mask = run / "relay.json"
                    subprocess.run([str(relay_entry), str(manifest), str(mask)], check=True)
                    command.extend(["--relay-intervals", str(mask)])
                subprocess.run(command, check=True)
                result = json.loads((run / "decision.json").read_text())
                row.update(decision_summary(result))
                publish(root, run, row)
            except Exception as exc:
                row.update(
                    status="error" if attempt == 3 else "pending",
                    detail=f"Replay attempt {attempt} of 3 failed: {exc}",
                )
                publish(root, run, row)
                if attempt == 3:
                    ticket.unlink()
                raise
            ticket.unlink()
            return


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("capture", "decode"))
    p.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    p.add_argument("--decoder", type=Path, default=DEFAULT_DECODER)
    p.add_argument("--relay-tool", type=Path)
    p.add_argument(
        "--manual-rate",
        type=int,
        choices=RATES,
        help="Make a separate commissioning scan at this rate",
    )
    args = p.parse_args()
    if args.action == "decode":
        decode_one(args.root, args.decoder, args.relay_tool)
        return

    def interrupted(signum, frame):
        raise RuntimeError(f"Capture interrupted by signal {signum}")

    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    # Development checkout and the flat, versioned station release both expose roof_dwell.
    if not (Path(__file__).parent / "roof_dwell.py").exists():
        sys.path.insert(
            0, str(Path(__file__).resolve().parents[1] / "reports/2026_11_26_codeword_capture")
        )
    # Debian supplies libiio and the deployed acquisition runtime supplies authority contracts.
    sys.path.append("/usr/lib/python3/dist-packages")
    from roof_dwell import SERIAL, capture_visits

    now = int(time.time())
    scheduled = not args.manual_rate
    slot = now - now % 300 if scheduled else now
    stamp = datetime.fromtimestamp(slot, UTC).strftime("%Y%m%dT%H%M%SZ")
    scan_id = stamp + ("-scheduled" if scheduled else "-manual-" + uuid.uuid4().hex[:8])
    rate = args.manual_rate or random.SystemRandom().choice(tuple(RATES))

    def leased_capture(path, visits):
        from leo.acquisition.authority import CaptureTaskKind, LocalCaptureAuthority, RadioResource

        authority = LocalCaptureAuthority(
            DEFAULT_ROOT.parent / "control", (RadioResource(SERIAL, SERIAL, "ip:192.168.1.20"),)
        )
        with authority.claim((SERIAL,), task_id=scan_id, task_kind=CaptureTaskKind.SCANNER_SWEEP):
            capture_visits(path, visits)

    capture_one(args.root, scan_id, rate, leased_capture)


if __name__ == "__main__":
    main()
