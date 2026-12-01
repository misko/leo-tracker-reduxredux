"""Integration check against the independently analyzed 200 ms burst on the rooftop archive."""

import csv
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = Path("/srv/bulk/leo/research/20261129-roof20-manual-id-200ms/burst-004")


@pytest.mark.real_corpus
def test_reference_replay_from_iq_through_public_command(tmp_path):
    burst = Path(os.environ.get("LEO_ROOFTOP_REFERENCE_BURST", ARCHIVE))
    receipt = burst / "verified.json"
    assert receipt.is_file(), f"mount the corpus or set LEO_ROOFTOP_REFERENCE_BURST: {burst}"
    dest = tmp_path / "replay"
    subprocess.run(
        [
            sys.executable,
            ROOT / "tools/replay_rooftop_burst.py",
            burst,
            "--output",
            dest,
        ],
        check=True,
    )
    data = json.loads((dest / "analysis.json").read_bytes())
    assert data["schema"] == "leo.offline-rooftop-burst-replay/v2"
    assert data["synchronization"]["holdout"]["method"] == "random-frame-linear-v1"
    assert data["source"]["manifest_sha256"] == (
        "feec1acc9e8afed07a3c4af002b32ab1e9812c0ae1b24e54652dbe15b0496d57"
    )
    (track,) = data["synchronization"]["tracks"]
    assert track["seed_count"] == 117
    assert len(track["slots"]) == 150
    assert sum(s["target"]["accepted"] for s in track["slots"]) == 149
    controls = [v for s in track["slots"] for v in s["controls"].values()]
    assert len(controls) == 450 and not any(c["accepted"] for c in controls)
    (groups,) = data["payload"]
    assert groups["seeds"]["full_id"]["low16"] == 31334
    id_groups = groups["seeds"]["full_id"]["split"]["groups"]
    assert sorted(map(len, id_groups)) == [58, 59]
    assert not set(id_groups[0]) & set(id_groups[1])
    assert all(min(g) < 30 and max(g) > 120 for g in id_groups)
    assert groups["recovered"]["full_id"]["low16"] is None
    stack = groups["recovered"]["unattributed_stack"]
    assert (stack["used_epochs"], stack["passed"]) == (137, [])
    for slot, group in zip(stack["split"]["slot"], stack["split"]["groups"], strict=True):
        assert group == track["slots"][slot]["fold"] % 2
    assert stack["tested_by_axis"] == {"X": 64, "Y": 64, "Z": 11}
    with (dest / "frames.csv").open() as f:
        assert len(list(csv.DictReader(f))) == 150
    for name in ("synchronization.png", "payload.png"):
        assert (dest / name).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
