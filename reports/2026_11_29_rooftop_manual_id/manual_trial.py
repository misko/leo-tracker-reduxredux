"""One bounded rooftop gain comparison using the existing sealed 200 ms recorder."""

import argparse
import errno
import json
import sys
import time
import urllib.request
from functools import partial
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "2026_11_29_v065_rooftop"))
import rooftop_capture as roof  # noqa: E402

GAINS = (30, 40, 40, 30) * 6
CADENCE = 15
BASELINE = Path("/srv/bulk/leo/research/20261129-radio20-v065-xyz/baseline-50m")


def paused():
    base = "http://127.0.0.1:8090/api/v1/"

    def get(path):
        with urllib.request.urlopen(base + path, timeout=4) as response:
            return json.load(response)

    general = get("capture-control")
    xyz = get("xyz-fast-scans/schedule")
    if (general.get("desired_state"), general.get("observed_state"), xyz.get("enabled")) != (
        "paused",
        "paused",
        False,
    ):
        raise RuntimeError("WebUI capture controls must still be paused")
    return dict(general=general, xyz=xyz)


def rejected_overflow(exc, burst):
    if exc.errno != errno.EOVERFLOW:
        return False
    manifest = json.loads((burst / "capture.json").read_bytes())
    return (
        manifest["restoration"]["verified"] is True
        and not manifest["frames"]
        and manifest["ddr_admission"]["admitted_bytes"] == 54_000_000
        and not (burst / "verified.json").exists()
    )


def run(root):
    root = root.resolve()
    bench, verify, capture = roof.rooftop_release()
    start_state = paused()
    proof = verify.verify_capture(BASELINE)
    root.mkdir(parents=True, exist_ok=False)
    marker = root / "prior-50-verified.json"
    marker.write_text(json.dumps(proof, indent=2) + "\n")
    plan = dict(
        serial=roof.SERIAL,
        if_hz=roof.MARKER_IF_HZ,
        rate_hz=60_000_000,
        width_hz=56_000_000,
        science_ms=200,
        witness_ms=25,
        cadence_s=CADENCE,
        manual_gain_db=GAINS,
        pause_before=start_state,
    )
    (root / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    record = partial(capture._capture_reference, reference_lo_hz=roof.MARKER_IF_HZ, dwell_ms=200)
    ledger = root / "budget.json"
    bench.initialize(ledger)
    start = time.monotonic()
    try:
        for number, gain in enumerate(GAINS):
            due = start + CADENCE * number
            if time.monotonic() > due + CADENCE:
                raise RuntimeError("missed fixed cadence; closing manual campaign")
            time.sleep(max(0, due - time.monotonic()))
            paused()
            burst = root / f"burst-{number:03}"
            try:
                receipt = roof.record_science_burst(
                    record, burst, ledger, marker, manual_gain_db=gain
                )
            except OSError as exc:
                if not rejected_overflow(exc, burst):
                    raise
                print(burst.name, gain, "rejected overflow", flush=True)
                continue
            print(burst.name, gain, receipt["samples_per_rx"], "verified", flush=True)
    finally:
        with bench.ledger_lock(ledger):
            doc = json.loads(ledger.read_bytes())
            doc["closed_utc"] = bench.utc()
            bench.save(ledger, doc)
        (root / "pause-after.json").write_text(json.dumps(paused(), indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("new_campaign_directory", type=Path)
    run(parser.parse_args().new_campaign_directory)
