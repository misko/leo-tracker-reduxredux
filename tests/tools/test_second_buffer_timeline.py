import hashlib
import json

import pytest

from tools.rooftop_burst_replay import buffer_timeline as timeline


def capture(tmp_path):
    name = "20261203T025543Z-02"
    burst = tmp_path / name
    burst.mkdir()
    hashes = [f"{i:064x}" for i in range(41)]
    frames = [
        dict(
            iq_sha256=h,
            returned_monotonic_ns=100 + i * 20,
            host_copy_finished_monotonic_ns=101 + i * 20,
        )
        for i, h in enumerate(hashes)
    ]
    manifest = dict(
        frames=frames,
        arm_monotonic_ns=40,
        open_returned_monotonic_ns=80,
        buffer_closed_monotonic_ns=1000,
        context_closed_monotonic_ns=1050,
    )
    raw = json.dumps(manifest).encode()
    (burst / "capture.json").write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    origin = 8_700_000_000_123
    end = origin + 60_000_000
    receipt = dict(
        verified=True,
        source_capture_sha256=digest,
        frames=40,
        acquired_frames=41,
        sample_rate_hz=60_000_000,
        configuration=dict(samples_per_frame=1_500_000),
        first_sample_sequence=origin,
        end_sample_sequence=end,
        first_buffer_sequence=28,
        iq_sha256=hashes[:-1],
        witness=dict(buffer_sequence=68, first_sample_sequence=end, iq_sha256=hashes[-1]),
        missing_samples=0,
        gap_boundaries=0,
    )
    bracket = dict(
        source_capture_sha256=digest,
        before_arm_utc_ns=3_000_000_000,
        after_acquisition_close_utc_ns=4_500_000_000,
    )
    (burst / "host-utc-bracket.json").write_text(json.dumps(bracket))
    return burst, receipt


def test_triplet_context_carries_utc_bounds_without_extending_science(tmp_path):
    burst, receipt = capture(tmp_path)

    def handoff(index, start):
        return {
            str(index): dict(
                fields=dict(
                    before_arm_utc_ns=start,
                    after_acquisition_close_utc_ns=start + 1_500_000_000,
                    capture_manifest_sha256=receipt["source_capture_sha256"],
                )
            )
        }

    rows = timeline.cycle_rows_from_handoff(
        "20261203T025413Z", handoff(1, -81_000_000_000) | handoff(3, -75_000_000_000)
    )
    rows += timeline.cycle_rows_from_handoff(
        "20261203T025543Z", handoff(1, 0) | handoff(2, 3_000_000_000) | handoff(3, 6_000_000_000)
    )
    d = timeline.timeline_data(burst, receipt, rows)
    assert [r["id"][-2:] for r in d["bracket_rows"]] == ["03", "01", "02", "03"]
    assert len(d["returned_s"]) == 41 and d["count"] == 40
    assert d["origin"] + 60_000_000 == d["endpoint"]
    assert d["returned_s"][10] == pytest.approx(260e-9)
    assert (
        timeline.publish(tmp_path, burst, receipt, cycle_rows=rows)
        .read_bytes()
        .startswith(b"\x89PNG")
    )


@pytest.mark.parametrize("failure", ["witness", "manifest", "sibling", "utc"])
def test_mismatched_provenance_and_witness_fail(tmp_path, failure):
    burst, receipt = capture(tmp_path)
    rows = []
    if failure == "manifest":
        (burst / "capture.json").write_text("{}")
    elif failure == "witness":
        receipt["witness"]["first_sample_sequence"] -= 1
    elif failure == "utc":
        doc = json.loads((burst / "host-utc-bracket.json").read_text())
        (burst / "host-utc-bracket.json").write_text(
            json.dumps(dict(doc, source_capture_sha256="bad"))
        )
    else:
        rows = [
            dict(
                id=burst.name,
                before_arm_utc_ns=3_000_000_000,
                after_acquisition_close_utc_ns=4_500_000_000,
                capture_manifest_sha256="bad",
            )
        ]
    with pytest.raises(ValueError):
        timeline.timeline_data(burst, receipt, rows)
