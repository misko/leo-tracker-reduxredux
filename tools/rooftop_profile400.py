"""Verified fixed-frequency 400 ms captures on the rooftop receiver."""

import argparse
import errno
import hashlib
import json
import math
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from tools.record_rooftop_minute import trial

# isort: split
from leo.contracts.starlink_frequency import ROOFTOP_MINUTE_CHANNELS, id_if_hz

HOST_TOOLS_REV = "84e1bd03d8c2cf3929db34a5136547c509bf13e1"
HOST_TOOLS = Path.home() / ".codex/worktrees/wideband-fixed-v065/firmware/scripts/v065"
HOST_HASHES = {
    "bench": "dd2488c7dd38e5ae13fb7e5852da5fbc4d346d863258513ab63383c4fd68ec64",
    "verify": "f88b977dd73e62066254fe6fac4bf65e759c74a7cf1554f004554d61536cfc98",
    "capture": "7d323b6a94cc70d2b5bdf57db54d3a8df32ea4b5b073608d4433eb1eaaa6db2f",
    "burst_profile": "171b0c4cc6cf4109f72530b7dd6d61fcfe9cd43ff56ad8ac6f574a7e34adf8cb",
    "rooftop_slot": "92054088a5e0fe42be70e19b61f1dae2f551dce6156ee42ffdd59a45f7230542",
}
CENTERS = {"id": trial.roof.MARKER_IF_HZ, "xyz": 1_342_343_750}
RECEIPT_SCHEMA = "spf.fixed-burst-profile-verification/v1"
CAPTURE_SCHEMA = "spf.fixed-burst-profile-capture/v1"
NO_SLOT = 79


def load_tools(scripts):
    scripts = scripts.resolve()
    for name, expected in HOST_HASHES.items():
        path = scripts / f"{name}.py"
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Unexpected {name} source for host-tools revision {HOST_TOOLS_REV}")
    return trial.roof.bind_rooftop_modules(scripts, tuple(HOST_HASHES))


def channel_tuning(requested_if_hz):
    """Resolve the exact requested IF separately from the measured RFIC readback."""
    if type(requested_if_hz) is int:
        for channel in ROOFTOP_MINUTE_CHANNELS:
            if requested_if_hz == id_if_hz(channel):
                return channel, "id"
        if requested_if_hz == CENTERS["xyz"]:
            return 2, "xyz"
    raise ValueError("Expected a scheduled channel 1–4 ID IF or the channel 2 XYZ IF")


def qualified_profile(api, if_hz, mode):
    channel, _ = channel_tuning(if_hz)
    if mode not in {"manual", "slow_attack"}:
        raise ValueError("Select manual or slow-attack gain")
    settings = dict(
        rate=60_000_000,
        bandwidth=56_000_000,
        window_ms=400,
        refill_us=25_000,
        dma_buffers=8,
        gain_mode=mode,
        gain_db=30.0,
    )
    if channel == 2:
        return api.BurstProfile(if_hz=if_hz, **settings)

    # The bench profile approves the transport geometry at its two bench IFs. Supply
    # the same validated geometry with the station's exact channel-specific LO. The
    # native recorder sets this LO and the native verifier compares both RFIC readbacks
    # against self.if_hz. This also permits independent replay with unmodified host tools.
    geometry = api.BurstProfile(if_hz=CENTERS["id"], **settings)

    class StationIdProfile(api.BurstProfile):
        def configuration(self):
            return dict(geometry.configuration(), requested_if_hz=self.if_hz)

    return StationIdProfile(if_hz=if_hz, **settings)


def verified_receipt(directory, api):
    saved = json.loads((directory / "verified.json").read_bytes())
    if saved.get("schema") != RECEIPT_SCHEMA or saved.get("serial") != trial.roof.SERIAL:
        raise ValueError("Expected a rooftop fixed-burst profile receipt")
    profile = qualified_profile(api, saved["requested_if_hz"], saved["gain_mode"])
    fresh = api.verify_burst(directory, profile)
    if any(saved.get(k) != v or k not in saved for k, v in fresh.items()):
        raise ValueError("Stored profile receipt disagrees with independently verified IQ")
    elapsed = saved.get("arm_to_verified_seconds")
    if (
        type(elapsed) not in (float, int)
        or not math.isfinite(elapsed)
        or elapsed < fresh["arm_to_context_closed_seconds"]
    ):
        raise ValueError("Invalid arm-to-verified time")
    return saved


def _verify_directory(directory, host_tools):
    """Select the native verifier in a fresh verifier process."""
    receipt = json.loads((directory / "verified.json").read_bytes())
    if receipt.get("schema") == RECEIPT_SCHEMA:
        return verified_receipt(directory, load_tools(host_tools)[3])
    if receipt.get("schema") != "spf.rooftop-continuous-id-verification/v1":
        raise ValueError("Unrecognized rooftop recording receipt")
    _, legacy, _ = trial.roof.rooftop_release(
        channel_reader=Path("/opt/leo-rooftop-minute/current/v065")
    )
    fresh = legacy._verify_reference_capture(directory, receipt["requested_if_hz"])
    if fresh != receipt:
        raise ValueError("Stored legacy receipt disagrees with independently verified IQ")
    return fresh


def verify_directory(directory, host_tools):
    """Verify either generation without importing the firmware's global modules in the caller."""
    command = [
        sys.executable,
        "-B",
        "-m",
        "tools.rooftop_profile400",
        "verify",
        str(directory.resolve()),
        "--host-tools",
        str(host_tools.resolve()),
    ]
    return json.loads(subprocess.check_output(command, cwd=Path(__file__).resolve().parents[1]))


def rejected_overflow(directory, profile):
    """Recognize the zero-payload, restored failure seen in the qualification captures."""
    if not (directory / "capture.json").is_file():
        return False
    m = json.loads((directory / "capture.json").read_bytes())
    d = m.get("ddr_admission") or {}
    restoration = m.get("restoration") or {}
    plan = profile.plan()
    return (
        m.get("schema") == CAPTURE_SCHEMA
        and m.get("configuration") == plan["configuration"]
        and m.get("failure_stage") == "refill-0"
        and isinstance(m.get("error"), str)
        and m["error"].startswith("OSError(75,")
        and m.get("frames") == []
        and not m.get("cleanup_errors")
        and restoration.get("verified") is True
        and bool(restoration.get("expected"))
        and restoration["expected"] == restoration.get("observed")
        and d.get("requested_bytes") == d.get("admitted_bytes") == plan["requested_iq_bytes"]
        and d.get("frames") == plan["configuration"]["frames"]
        and d.get("requested_dma_buffers") == profile.dma_buffers
        and not any(directory.glob("*.ci16"))
        and not (directory / "verified.json").exists()
    )


def prior_path(ledger):
    return ledger.with_name(ledger.name + ".prior50.json")


class RestoredOverflow(OSError):
    """A native profile DMA overflow with verified receiver restoration."""


def record_profile(directory, ledger, profile, bench, api, guard_factory):
    """Record one bracketed burst under the caller's station lease and the native serial lock."""
    bracket = {}

    @contextmanager
    def guard(path, *, seconds):
        # Same-process UTC bounds enclose the native arm, acquisition, download and RF restore.
        with guard_factory(path, seconds=seconds):
            bracket["before_arm_utc_ns"] = time.time_ns()
            try:
                yield
            finally:
                bracket["after_acquisition_close_utc_ns"] = time.time_ns()

    try:
        receipt = api.capture_burst(
            directory,
            profile,
            budget_ledger=ledger,
            prior_50_pass=prior_path(ledger),
            guard_factory=guard,
        )
    except OSError as exc:
        if exc.errno == errno.EOVERFLOW and rejected_overflow(directory, profile):
            raise RestoredOverflow(exc.errno, exc.strerror) from exc
        raise
    bracket["source_capture_sha256"] = receipt["source_capture_sha256"]
    bench.save(directory / "host-utc-bracket.json", bracket)
    return receipt


def record_worker(directory, ledger, profile, bench, api, slot):
    from pluto_plus.hardware.preflight import verify_metadata_runtime

    verify_metadata_runtime(3)
    try:
        record_profile(directory, ledger, profile, bench, api, slot.child_guard)
    except RestoredOverflow:
        return errno.EOVERFLOW
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("initialize", "close", "capture", "verify", "worker"))
    parser.add_argument("path", type=Path)
    parser.add_argument("--tuning", choices=CENTERS, default="id")
    parser.add_argument("--gain", choices=("manual", "slow_attack"), default="manual")
    parser.add_argument("--ledger", type=Path)
    parser.add_argument(
        "--host-tools",
        type=Path,
        default=Path(os.environ.get("PLUTO_V065_PROFILE_SCRIPTS", HOST_TOOLS)),
    )
    args = parser.parse_args(argv)
    directory = args.path.resolve()
    if args.action == "verify":
        print(json.dumps(_verify_directory(directory, args.host_tools)))
        return 0
    bench, verify, _capture, api, slot = load_tools(args.host_tools)
    if args.action == "initialize":
        proof = verify.verify_capture(trial.BASELINE)
        bench.initialize(directory)
        bench.save(prior_path(directory), proof)
        return 0
    if args.action == "close":
        with bench.ledger_lock(directory):
            doc = json.loads(directory.read_bytes())
            if doc.get("serial") != trial.roof.SERIAL or doc.get("host") != trial.roof.HOST:
                raise ValueError("Ledger identity disagrees with rooftop radio")
            doc.setdefault("closed_utc", bench.utc())
            bench.save(directory, doc)
        return 0
    if args.ledger is None:
        parser.error("capture and worker require --ledger")
    ledger = args.ledger.resolve()
    profile = qualified_profile(api, CENTERS[args.tuning], args.gain)
    if args.action == "worker":
        return record_worker(directory, ledger, profile, bench, api, slot)
    if directory.exists():
        raise FileExistsError(directory)
    command = [
        sys.executable,
        "-B",
        "-m",
        "tools.rooftop_profile400",
        "worker",
        str(directory),
        "--tuning",
        args.tuning,
        "--gain",
        args.gain,
        "--ledger",
        str(ledger),
        "--host-tools",
        str(args.host_tools.resolve()),
    ]
    try:
        slot.run_in_slot(
            command,
            ledger=ledger,
            rf_seconds=profile.plan()["nominal_acquisition_seconds"],
            cwd=Path(__file__).resolve().parents[1],
            ready_seconds=15,
            cleanup_seconds=6,
            wait_seconds=150,
        )
    except slot.NoSlot as exc:
        print(str(exc), file=sys.stderr)
        return NO_SLOT
    except subprocess.CalledProcessError as exc:
        if exc.returncode == errno.EOVERFLOW and rejected_overflow(directory, profile):
            return errno.EOVERFLOW
        raise
    print((directory / "verified.json").read_text(), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
