import hashlib
import json

import pytest

from leo.storage import minute_decision_audit as audit


def document():
    row = dict(
        baseline=11,
        added=2,
        shadow_added=5,
        conflicts=0,
        shadow_conflicts=1,
        new_clock_sites=0,
        added_repeated_folds_sites=1,
    )
    return dict(
        schema=audit.SCHEMA,
        recording="s",
        algorithm_name="FULLSAMP05",
        nominal_directory_bytes=24,
        summary=dict(
            status="evaluated",
            clocks=1,
            opportunities=8,
            accepted_frames=6,
            eligible_frames=5,
            scored_frames=4,
            supported_frames=2,
            fill_frames=2,
            axes={a: row.copy() for a in "XYZ"},
            placement_blank_readings={
                key: {"X": 2, "Y": 0, "Z": 1}
                for key in ("target", "following", "displaced_342us", "displaced_620us")
            },
            partial_x_increment_by_placement={key: 1 for key in audit.PLACEMENTS},
            directories=[dict(directory_bytes=32, frames=2), dict(directory_bytes=36, frames=1)],
        ),
        diagnostic_large_data=[42],
    )


def read(document, *, tamper=False):
    raw = json.dumps(document).encode()
    seal = {"full/" + audit.FILENAME: hashlib.sha256(raw).hexdigest()}

    def file(name):
        assert name == audit.FILENAME
        return raw + b" " if tamper else raw

    clock = dict(accepted_frames=6, upper_sign_estimates={a: {"promoted": 11} for a in "XYZ"})
    return audit.sealed_projection("s", [clock], seal, file)


def test_only_bounded_counts_are_projected_and_directory_counts_may_overlap():
    doc = document()
    doc["summary"]["extra"] = {"native_slots": [1, 2, 3]}
    result = read(doc)
    assert result["status"] == "available"
    assert result["summary"]["directories"] == doc["summary"]["directories"]
    assert result["summary"]["axes"]["X"]["added_repeated_folds_sites"] == 1
    assert result["summary"]["partial_x_increment_by_placement"]["following"] == 1
    assert (
        result["summary"]["placement_blank_readings"] == doc["summary"]["placement_blank_readings"]
    )
    assert "diagnostic_large_data" not in result and "extra" not in result["summary"]


@pytest.mark.parametrize(
    "fault",
    ["seal", "recording", "schema", "clock", "funnel", "negative", "sites", "overlap", "shadow"],
)
def test_optional_invalid_audit_withholds_counts(fault):
    doc = document()
    s = doc["summary"]
    if fault == "recording":
        doc["recording"] = "other"
    if fault == "schema":
        doc["schema"] += "-wrong"
    if fault == "clock":
        s["accepted_frames"] = 7
    if fault == "funnel":
        s["supported_frames"] = 6
    if fault == "negative":
        s["axes"]["Y"]["conflicts"] = -1
    if fault == "sites":
        s["axes"]["X"]["new_clock_sites"] = 3
    if fault == "overlap":
        s["directories"][0]["frames"] = 3
    if fault == "shadow":
        s["axes"]["X"]["shadow_added"] = 0
    assert read(doc, tamper=fault == "seal") == {"status": "unavailable"}
