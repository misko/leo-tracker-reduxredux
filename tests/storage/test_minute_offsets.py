import hashlib
import json

import pytest

from leo.storage import minute_offsets


def fixture():
    direct = "clock-01-fullsamp04-direct-records.json"
    clock = dict(
        clock=1, accepted_frames=4, direct=dict(artifact=direct, marker_qualified_layout_rows=1)
    )
    data = {
        direct: dict(
            marker_qualified_layout_rows=[
                dict(slot=8, directory_bytes=24, marker=dict(status="marker_gate_passed"))
            ]
        ),
        "fullsamp05.json": dict(
            schema="leo.rooftop-fullsamp05/v1",
            recording="scan",
            clocks=[
                dict(
                    clock=1,
                    accepted_slot=[1, 4, 8, 9],
                    counter8=[100, 200, 300, 400],
                    slot=[4, 8, 9],
                )
            ],
        ),
        minute_offsets.WITNESSES: dict(
            schema="leo.rooftop-xyz-offset-witnesses/v1",
            recording="scan",
            clocks=[
                dict(
                    clock=1,
                    status="scored",
                    native_frames=3,
                    scored_frames=3,
                    eligible_slots=[4, 8, 9],
                    witnesses=[
                        dict(slot=4, counter8=200, parity=0, directory_bytes=32, marker_signs=4),
                        dict(slot=4, counter8=200, parity=1, directory_bytes=32, marker_signs=7),
                        dict(slot=8, counter8=300, parity=0, directory_bytes=32, marker_signs=11),
                        dict(slot=8, counter8=300, parity=1, directory_bytes=40, marker_signs=12),
                    ],
                )
            ],
        ),
    }
    return clock, data


def project(clocks, data, *, tamper=None):
    files = {name: json.dumps(obj).encode() for name, obj in data.items()}
    seal = {"full/" + name: hashlib.sha256(raw).hexdigest() for name, raw in files.items()}
    if tamper:
        files[tamper] += b" "
    return minute_offsets.sealed_projection("scan", clocks, seal, files.__getitem__)


def test_direct_and_alternate_are_counted_by_physical_slot_and_parity_conflicts_abstain():
    clock, data = fixture()
    result = project([clock], data)
    assert result["marker_supported_frames"] == 1 and result["unresolved_frames"] == 3
    assert result["nominal_axis_start_bytes"] == dict(X=31, Y=39, Z=47)
    assert result["clocks"][0]["frames"] == [dict(slot=8, counter8=300, directory_bytes=24)]
    alt = result["held_marker_candidates"]
    assert (alt["eligible_frames"], alt["supported_frames"], alt["conflicting_frames"]) == (3, 1, 1)
    assert alt["layouts"] == [
        dict(directory_bytes=32, delta_bytes=8, axis_start_bytes=dict(X=39, Y=47, Z=55), frames=1)
    ]
    assert alt["clocks"][0]["frames"] == [
        dict(slot=4, counter8=200, directory_bytes=32, parities=[0, 1], marker_signs=[4, 7])
    ]
    c2 = dict(clock=2, accepted_frames=7, direct={})
    del data[minute_offsets.WITNESSES]
    data["fullsamp05.json"]["clocks"].append(dict(clock=2))
    mixed = project([clock, c2], data)
    assert mixed["status"] == "partial" and mixed["marker_supported_frames"] is None
    assert (
        mixed["clocks"][0]["marker_supported_frames"] == 1
        and mixed["clocks"][1]["unresolved_frames"] is None
    )
    assert "held_marker_candidates" not in mixed
    assert project([], {})["unresolved_frames"] == 0


@pytest.mark.parametrize(
    "fault",
    ["seal", "counter", "recording", "roster", "slot", "parity", "duplicate", "signs", "source"],
)
def test_invalid_optional_witness_data_only_withholds_the_held_readout(fault):
    clock, data = fixture()
    ledger = data[minute_offsets.WITNESSES]
    cl = ledger["clocks"][0]
    row = cl["witnesses"][0]
    if fault == "counter":
        row["counter8"] = 99
    if fault == "recording":
        ledger["recording"] = "other"
    if fault == "roster":
        cl["eligible_slots"] = [4, 8]
    if fault == "slot":
        row.update(slot=1, counter8=100)
    if fault == "parity":
        row["parity"] = 2
    if fault == "duplicate":
        cl["witnesses"].append(row.copy())
    if fault == "signs":
        row["marker_signs"] = 3
    if fault == "source":
        cl["clock"] = 2
    result = project([clock], data, tamper=minute_offsets.WITNESSES if fault == "seal" else None)
    assert result["marker_supported_frames"] == 1
    assert result["held_marker_candidates"]["status"] == "unavailable"
    assert result["held_marker_candidates"]["supported_frames"] is None


def test_unscored_clock_has_no_held_exposure_and_missing_direct_ledger_is_unknown():
    clock, data = fixture()
    data[minute_offsets.WITNESSES]["clocks"][0].update(
        status="insufficient_frames", scored_frames=0, eligible_slots=[], witnesses=[]
    )
    result = project([clock], data, tamper=clock["direct"]["artifact"])
    assert result["unresolved_frames"] is None
    assert result["held_marker_candidates"]["eligible_frames"] == 0
    assert result["held_marker_candidates"]["clocks"][0]["status"] == "insufficient_frames"
    clock["direct"]["artifact"] = "clock-02-fullsamp04-direct-records.json"
    assert project([clock], data)["clocks"][0]["status"] == "unavailable"
