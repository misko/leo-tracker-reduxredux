import json

import matplotlib.pyplot as plt
import pytest
from PIL import Image

from tools.rooftop_burst_replay import fullsamp04_plots as plots


def sample():
    axis = dict(
        tested_by_bit=[4] + [0] * 63, added_by_bit=[2] + [0] * 63, joint_matches=3, common_matches=2
    )
    return dict(
        clock=1,
        baseline_starts=1,
        added_starts=1,
        slots=[
            dict(time_s=0.02, accepted=True, baseline=True),
            dict(time_s=0.03, accepted=True, baseline=False),
            dict(time_s=None, accepted=False, baseline=False),
        ],
        controls=dict(wrong_lag=0, time_342us=1, time_620us=0),
        direct_signs_artifact="clock-01-direct-signs.json",
        axes=dict(X=axis, Y=axis),
    )


@pytest.mark.parametrize("acquired", (False, True))
def test_per_capture_pngs_include_empty_windows(tmp_path, acquired):
    clocks = [sample()] if acquired else []
    if acquired:
        row = dict(
            in_band_and_clean_by_bit=[2] * 64,
            counts_by_placement_and_bit=[[1] * 64, *([[0] * 64] * 3)],
        )
        (tmp_path / clocks[0]["direct_signs_artifact"]).write_text(
            json.dumps({"axes": dict.fromkeys("XYZ", row)})
        )
    plots.render(tmp_path, dict(recording="test-window", clocks=clocks))
    for name in (plots.TIMING, plots.CONFIDENCE, plots.DIRECT):
        with Image.open(tmp_path / name) as image:
            assert "FULLSAMP04 · test-window · 1 s" in image.info["Title"]
            image.verify()
    fig = plots._confidence(clocks)
    try:
        for ax in fig.axes:
            ticks = [label.get_text() for label in ax.get_xticklabels()]
            assert ticks[0] == "MSB 63" and ticks[-1] == "LSB 0"
            assert (
                "2 confirmed / 4 tested" if acquired else "0 confirmed / 0 tested"
            ) in ax.get_title()
    finally:
        plt.close(fig)


def test_short_replay_uses_actual_time_range_and_duration(tmp_path):
    plots.render(tmp_path, dict(recording="short", clocks=[], source=dict(duration_s=0.2)))
    with Image.open(tmp_path / plots.TIMING) as image:
        assert "200 ms" in image.info["Title"]
    fig = plots._timing([sample()], 0.2)
    try:
        assert fig.axes[0].get_xlim() == (0.0, 0.2)
    finally:
        plt.close(fig)
