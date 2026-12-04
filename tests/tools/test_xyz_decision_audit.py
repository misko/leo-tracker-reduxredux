import json

import pytest

from tools.rooftop_burst_replay import xyz_decision_audit as audit


def fixture():
    signal = dict(sample_index=10.125, accepted=True, cfo_hz=-4, sync=[0.8, 0.9])
    weak = dict(signal, accepted=False, sync=[0.1, 0.15])
    track = dict(
        slots=[
            dict(
                fold=3,
                predicted_sample=10,
                target=signal,
                controls={"time_342us": weak, "time_620us": weak},
            ),
            dict(fold=2, predicted_sample=None, target=None, controls={}),
        ]
    )
    axes = {a: {"counts_by_bit": {"promoted": [1, 1]}} for a in "XYZ"}
    witness = dict(scored_frames=1, witnesses=[dict(slot=0, directory_bytes=32)])
    counts = {a: dict.fromkeys(audit.COUNTS, 0) for a in "XYZ"}
    counts["X"].update(added=1, shadow_added=2)
    placements = [dict(blank_on_held_bank=word) for word in ("01", "00", "03", "00")]
    return (
        2,
        dict(first_sample_sequence=100),
        track,
        axes,
        witness,
        dict(frames=[dict(slot=0, banks=[])]),
        {},
        dict(
            counts=counts,
            fill_slots=[0],
            conflicting_address_slots=[],
            by_directory={"32": counts},
            frames=[
                dict(slot=0, candidates=[dict(axes={"X": dict(alternate_by_placement=placements)})])
            ],
        ),
    )


def test_published_baseline_and_unique_clock_frame_denominators(tmp_path):
    clock = audit.clock(*fixture())
    audit.publish(tmp_path, "scan", [clock])
    summary = json.loads((tmp_path / "xyz-decision-audit.json").read_bytes())["summary"]
    assert [summary[k] for k in audit.STAGES] == [2, 1, 1, 1, 1, 1]
    assert [(d["directory_bytes"], d["frames"]) for d in summary["directories"]] == [(32, 1)]
    assert [summary["axes"]["X"][k] for k in ("baseline", "added", "shadow_added")] == [2, 1, 2]
    assert [row["X"] for row in summary["placement_blank_readings"].values()] == [1, 0, 2, 0]
    rows = json.loads((tmp_path / "clock-02-xyz-decision-audit.json").read_bytes())["opportunities"]
    assert rows[0]["counter8"] == 881 and rows[0]["preamble_sinr_proxy_db"] > 0
    assert rows[1]["counter8"] is None and rows[1]["preamble_sinr_proxy_db"] is None


def test_fill_requires_a_witness_on_the_same_frame():
    parts = fixture()
    parts[-1]["fill_slots"] = [1]
    with pytest.raises(ValueError, match="held address evidence"):
        audit.clock(*parts)
