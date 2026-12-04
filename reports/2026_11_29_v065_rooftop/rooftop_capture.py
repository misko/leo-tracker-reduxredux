"""One guarded channel-2 observation on the v0.65 rooftop Pluto+."""

import argparse
import hashlib
import importlib
import json
import math
import os
import sys
import time
from functools import partial
from pathlib import Path

HOST = "192.168.1.20"
SERIAL = "1040005e0b100007100010000bf33a5d4d"
MARKER_IF_HZ = 1_328_046_875
RELEASE_SHA256 = {
    "bench": "92b6cdb5a4939f58a47a5863fe290ff85e3534259a04ff72fb23756e39f2fd00",
    "verify": "52d0f31aba8db98dbc8af9c9ce74dd7785f8c4af21196f681a047ecf97627833",
    "capture": "914e1f2813f7053324d029022ea69b1f114e52cc6630c7a75c1214ff921dd775",
}
# Both modules must belong to the same recorder/verifier pair.
EXTENDED_SHA256 = {
    **RELEASE_SHA256,
    "capture": "60d79a98710f28003ed9e6d544ad216174be0aaeb77b80341080d29c83420344",
    "verify": "c32aeb938939882ba06a532e5034e0b15cc6e1c26e4f462d5b4e9b5da7e0df77",
}
MANUAL_EXTENDED_SHA256 = {
    **EXTENDED_SHA256,
    "verify": "b76f5750b9312c0fbd40759c6bf711362717193bb7e18b0243d5862d5481e2a1",
}
CHANNEL_EXTENDED_SHA256 = {
    **MANUAL_EXTENDED_SHA256,
    "capture": "ea10a5fd2c224496eb2ad00e09879920bf85b99615f4a7d8b176835e1869e9e7",
    "verify": "9e5114c12859834555da432aecb2afe9852144fd9fd81d7d52e5c54dafc712b2",
}


def source_hashes(scripts):
    return {
        name: hashlib.sha256((scripts / f"{name}.py").read_bytes()).hexdigest()
        for name in RELEASE_SHA256
    }


def rooftop_release(*, channel_reader=None):
    """Bind the three source modules, including the ledger, to the one rooftop serial."""
    default = Path(__file__).resolve().parents[3] / "plutosdr-fw-v065/scripts/v065"
    scripts = Path(os.environ.get("PLUTO_V065_SCRIPTS", default)).resolve()
    if channel_reader is not None and "PLUTO_V065_SCRIPTS" not in os.environ:
        # All four scheduled channels require the extended verifier. Installed
        # source is optional on a replay machine with a qualified sibling checkout.
        try:
            installed = source_hashes(channel_reader)
        except (FileNotFoundError, NotADirectoryError, PermissionError):
            installed = None
        if installed == CHANNEL_EXTENDED_SHA256:
            scripts = channel_reader.resolve()
    observed = source_hashes(scripts)
    if observed not in (
        RELEASE_SHA256,
        EXTENDED_SHA256,
        MANUAL_EXTENDED_SHA256,
        CHANNEL_EXTENDED_SHA256,
    ):
        raise ValueError("Unexpected v0.65 host recorder/verifier source pair")
    return bind_rooftop_modules(scripts, tuple(RELEASE_SHA256))


def bind_rooftop_modules(scripts, names):
    """Bind the caller's source-checked firmware modules to the physical rooftop receiver."""
    return bind_station_modules(scripts, names, HOST, SERIAL)


def bind_station_modules(scripts, names, host, serial):
    """Keep the radio, firmware helpers and station ledger on the same physical receiver."""
    sys.path.insert(0, str(scripts))
    modules = [importlib.import_module(name) for name in names]
    for module in modules:
        if Path(module.__file__).resolve() != scripts / f"{module.__name__}.py":
            raise ValueError("Module already loaded from a different release")
    for module in modules:
        if hasattr(module, "SERIAL"):
            module.SERIAL = serial
        if hasattr(module, "URI"):
            module.URI = f"ip:{host}"
        if module.__name__ == "bench":
            module.HOST = host
    return tuple(modules)


def observe(
    output,
    baseline,
    *,
    bursts=1,
    span_s=0,
    marker_if=False,
    dwell_ms=50,
    stop_monotonic=None,
    manual_gains_db=(),
):
    if not 1 <= bursts <= 300 or not 0 <= span_s <= 1500:
        raise ValueError("expected 1–300 bursts within a maximum 25-minute span")
    if (bursts == 1 and span_s != 0) or (bursts > 1 and span_s / (bursts - 1) < 3):
        raise ValueError("allow at least three seconds between requested starts")
    if (
        type(dwell_ms) is not int
        or dwell_ms not in (50, 200)
        or (dwell_ms == 200 and not marker_if)
    ):
        raise ValueError("select a 50 ms dwell or a 200 ms dwell at the channel 2 marker IF")
    if any(not math.isfinite(gain) for gain in manual_gains_db):
        raise ValueError("manual gain must be finite")
    bench, verify, capture = rooftop_release()
    if (
        dwell_ms == 200
        and manual_gains_db
        and hashlib.sha256(Path(verify.__file__).read_bytes()).hexdigest()
        not in (MANUAL_EXTENDED_SHA256["verify"], CHANNEL_EXTENDED_SHA256["verify"])
    ):
        raise ValueError("continuous manual gain requires the verifier with RFIC gain readback")
    record = (
        partial(capture._capture_reference, reference_lo_hz=MARKER_IF_HZ)
        if marker_if
        else capture.capture_fixed
    )
    if dwell_ms == 200:
        if not hasattr(capture, "ROOFTOP_MARKER_IF_HZ"):
            raise ValueError("200 ms requires the extended v0.65 host recorder/verifier pair")
        record = partial(record, dwell_ms=200)
    if stop_monotonic is not None and time.monotonic() + span_s + 3 > stop_monotonic:
        raise ValueError("requested span exceeds the shared observation deadline")
    output.mkdir(parents=True, exist_ok=False)
    ledger = output / "budget.json"
    bench.initialize(ledger)
    try:
        if baseline is None:
            baseline = output / "baseline-50m"
            capture.capture_fixed(
                baseline,
                budget_ledger=ledger,
                rate=50_000_000,
                bandwidth=50_000_000,
                gain_mode="slow_attack",
            )
        # Recompute proof from the original IQ and SPC1 metadata even for a prior run.
        proof = verify.verify_capture(baseline)
        marker = output / "prior-50-verified.json"
        marker.write_text(json.dumps(proof, indent=2) + "\n")
        start = time.monotonic()
        receipt = None
        for index in range(bursts):
            offset = span_s * index / max(bursts - 1, 1)
            delay = start + offset - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            elif index and -delay >= span_s / (bursts - 1):
                continue  # An overrun must not turn scheduled gaps into back-to-back bursts.
            if stop_monotonic is not None and time.monotonic() + 3 > stop_monotonic:
                break
            name = "channel2-60m" if bursts == 1 else f"burst-{index:03d}"
            gain = manual_gains_db[index % len(manual_gains_db)] if manual_gains_db else None
            receipt = record_science_burst(
                record, output / name, ledger, marker, manual_gain_db=gain
            )
        return receipt
    finally:
        with bench.ledger_lock(ledger):
            document = json.loads(ledger.read_text())
            document["closed_utc"] = bench.utc()
            bench.save(ledger, document)


def record_science_burst(record, burst, ledger, marker, *, manual_gain_db=None):
    window = {}

    def before_arm(*_args):
        window["before_arm_utc_ns"] = time.time_ns()
        return {"receive_only": True, **window}

    def after_close(_ctx):
        window["after_acquisition_close_utc_ns"] = time.time_ns()

    gain = {"gain_mode": "slow_attack"}
    if manual_gain_db is not None:
        gain = {"gain_mode": "manual", "gain_db": manual_gain_db}
    receipt = record(
        burst,
        budget_ledger=ledger,
        rate=60_000_000,
        bandwidth=56_000_000,
        **gain,
        prior_50_pass=marker,
        before_capture=before_arm,
        before_restore_hook=after_close,
    )
    window["source_capture_sha256"] = receipt["source_capture_sha256"]
    (burst / "verified.json").write_text(json.dumps(receipt, indent=2) + "\n")
    (burst / "host-utc-bracket.json").write_text(json.dumps(window, indent=2) + "\n")
    return receipt


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path, help="new campaign directory")
    prior = p.add_mutually_exclusive_group(required=True)
    prior.add_argument("--prior-50", type=Path, help="existing verified rooftop 50 MS/s capture")
    prior.add_argument("--qualify-50", action="store_true", help="take a prerequisite 50 ms burst")
    p.add_argument("--bursts", type=int, default=1)
    p.add_argument(
        "--manual-gain-db",
        type=float,
        nargs="+",
        default=(),
        help="Cycle through these fixed RFIC gains by burst (default: slow-attack AGC)",
    )
    p.add_argument(
        "--dwell-ms",
        type=int,
        choices=(50, 200),
        default=50,
        help="Continuous science IQ duration; 200 ms includes a separate tail witness",
    )
    p.add_argument("--span-s", type=float, default=0, help="seconds from first to last burst start")
    p.add_argument(
        "--marker-if",
        action="store_true",
        help="Use the separately attested channel 2 marker/ID tuning",
    )
    p.add_argument(
        "--stop-monotonic", type=float, help="Host monotonic deadline for this observation"
    )
    args = p.parse_args()
    print(
        json.dumps(
            observe(
                args.output,
                args.prior_50,
                bursts=args.bursts,
                span_s=args.span_s,
                marker_if=args.marker_if,
                dwell_ms=args.dwell_ms,
                stop_monotonic=args.stop_monotonic,
                manual_gains_db=args.manual_gain_db,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
