import json

import numpy as np
import pytest
from PIL import Image

from tools.rooftop_burst_replay import fullsamp07_production as solver
from tools.rooftop_burst_replay import fullsamp07_publication as publication


def clock():
    qualified = np.zeros((4, 3, 64), dtype=int)
    qualified[0, 0, 63] = 2
    qualified[0, 2, 0] = 1
    counts = dict.fromkeys(solver.SOURCES, 0)
    counts.update(alt_XY=1, prefix=1, unavailable=1)
    return dict(
        recording="burst",
        clock=2,
        schema=solver.SCHEMA,
        native_frames=3,
        predicted_frames=2,
        source_frames=counts,
        qualified_counts=qualified.tolist(),
        matched_counts=qualified.tolist(),
    )


def test_seals_source_coverage_and_counts_on_native_frames(tmp_path):
    rows = [clock()]
    summary = publication.publish(tmp_path, "burst", "a" * 64, rows)
    assert summary["source_frames"]["prefix"] == 1
    assert summary["predicted_frames"] == 2
    assert summary["qualified_target_signs"] == 3
    result = json.loads((tmp_path / "fullsamp07.json").read_bytes())
    assert result["clocks"] == rows
    with Image.open(tmp_path / "fullsamp07-selection.png") as image:
        image.verify()


@pytest.mark.parametrize(
    "key,value", [("predicted_frames", 1), ("recording", "other"), ("matched_counts", [])]
)
def test_invalid_coverage_or_evidence_is_rejected(tmp_path, key, value):
    with pytest.raises(ValueError):
        publication.publish(tmp_path, "burst", "a" * 64, [clock() | {key: value}])
