import json

import numpy as np
import pytest
from PIL import Image

from tools.rooftop_burst_replay import fullsamp06_publication as publication


def make_clock():
    qualified = np.zeros((4, 3, 64), dtype=int)
    qualified[0, 0, [0, 63]] = 1
    matched = qualified.copy()
    matched[0, 0, 0] = 0
    trajectory = dict(
        row_source=["original", "unavailable", "symmetric_fallback"],
        fallback_rows=[2],
        held_rows=[0, 2],
        xyz_m=[[1, 2, 3], [-1, 1, 1]],
        original_frames=1,
        fallback_frames=1,
        unavailable_frames=1,
        fallback_target_qualified_hex=[["8000000000000001", "0" * 16, "0" * 16]],
        fallback_target_matched_hex=[["8000000000000000", "0" * 16, "0" * 16]],
        fallback_qualified_counts=qualified.tolist(),
        fallback_matched_counts=matched.tolist(),
    )
    return dict(
        clock=3,
        recording="burst",
        placements=["target", "next", "early", "late"],
        slot=[2, 9, 82],
        fold=[0, 1, 2],
        time_s=[0.1, 0.2, 0.35],
        trajectory=trajectory,
    )


@pytest.mark.parametrize("clocks", [[], [make_clock()]])
def test_png_and_crosschecked_evidence(tmp_path, clocks):
    publication.publish(tmp_path, "burst", clocks)
    data = json.loads((tmp_path / "fullsamp06-fallback.json").read_text())
    assert data["schema"] == publication.SCHEMA
    with Image.open(tmp_path / "fullsamp06-fallback.png") as image:
        image.verify()
    if clocks:
        clock = data["clocks"][0]
        assert clock["fallback"][0]["slot"] == 82
        assert clock["fallback"][0]["matched_hex"][0] == "8000000000000000"
        assert clock["fallback"][0]["matched_ones_hex"][0] == "8000000000000000"
        assert (
            clock["original_frames"],
            clock["fallback_frames"],
            clock["unavailable_frames"],
        ) == (1, 1, 1)
    else:
        assert data["clocks"] == []


@pytest.mark.parametrize("alter", ["rows", "masks", "counts"])
def test_inconsistent_fallback_ledger_fails_closed(tmp_path, alter):
    clock = make_clock()
    trajectory = clock["trajectory"]
    if alter == "rows":
        trajectory["fallback_rows"] = [1]
    elif alter == "masks":
        trajectory["fallback_target_matched_hex"][0][2] = "ffffffffffffffff"
    else:
        trajectory["fallback_matched_counts"][0][0][63] = 0
    with pytest.raises(ValueError):
        publication.publish(tmp_path, "burst", [clock])
