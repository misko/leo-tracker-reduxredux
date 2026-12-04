import json

import pytest
from PIL import Image

from tools.rooftop_burst_replay import fullsamp_comparison as comparison


def clock(number, positions, decisions):
    return dict(
        clock=number,
        identity={"id_word": 32720},
        motion=dict(
            status="analyzed",
            eligible_frames=150,
            axes={
                "X": dict(supported_indices=positions, bit_frames=decisions),
                "Y": dict(supported_indices=[], bit_frames=0),
            },
        ),
    )


@pytest.mark.parametrize("quiet", [False, True])
def test_publish_matched_counts_and_both_artifacts(tmp_path, quiet):
    before = [] if quiet else [clock(1, [63, 21], 188)]
    after = [] if quiet else [clock(1, [22, 63], 175)]
    result = comparison.publish(tmp_path, "unit-burst", before, after)
    assert json.loads((tmp_path / result["ledger"]).read_bytes()) == result
    for key in ("bits_png", "frames_png"):
        with Image.open(tmp_path / result[key]) as im:
            assert im.format == "PNG" and "FULLSAMP02 and FULLSAMP03" in im.info["Title"]
            im.verify()
    if quiet:
        assert result["status"] == "no_clock" and result["clocks"] == []
    else:
        x = result["clocks"][0]["axes"]["X"]
        assert (x["baseline_bits"], x["candidate_bits"]) == (2, 2)
        assert (x["shared_indices"], x["added_indices"], x["lost_indices"]) == ([63], [22], [21])
        assert (x["baseline_frame_bits"], x["candidate_frame_bits"]) == (188, 175)


def test_unscorable_clocks_and_mismatched_evidence():
    a = clock(1, [], 0)
    a["motion"].update(status="insufficient_frames", axes={})
    assert comparison.compare([a], [a])["status"] == "no_motion_fit"
    with pytest.raises(ValueError, match="identical frame clocks"):
        comparison.compare([a], [dict(a, clock=2)])
    with pytest.raises(ValueError, match="eligibility"):
        comparison.compare([a], [dict(a, motion=dict(a["motion"], eligible_frames=1))])


def test_newer_decoder_can_gain_eligible_frames_and_fit(tmp_path):
    old = clock(1, [], 0)
    old["motion"].update(status="insufficient_frames", axes={}, eligible_frames=23)
    new = clock(1, [20], 6)
    names = dict(baseline_name="FULLSAMP03", candidate_name="FULLSAMP04")
    result = comparison.publish(tmp_path, "one-second", [old], [new], window_ms=1000, **names)
    assert result["clocks"][0]["axes"]["X"]["candidate_frame_bits"] == 6
    for key in ("bits_png", "frames_png"):
        with Image.open(tmp_path / result[key]) as image:
            assert "FULLSAMP03 and FULLSAMP04" in image.info["Title"]
            image.verify()
    with pytest.raises(ValueError, match="eligibility"):
        comparison.compare([new], [old], **names)
