import csv
from pathlib import Path

import pytest

from tools.rooftop_burst_replay.render import _frequency_figure, _xy_motion_figure, render


def source():
    return dict(
        path="/corpus/example",
        center_hz=1_328_046_875,
        sample_rate_hz=60_000_000,
        first_sample_sequence=10,
        end_sample_sequence=12_000_010,
    )


def test_random_motion_figure_uses_measured_bit_order_and_labels_msb_and_offscreen_lsb():
    bits = list(range(29, 64))
    curve = [b / 100 for b in bits]
    models = {m: {"score": curve} for m in ("static", "moving", "free_bit")}
    result = dict(
        status="analyzed",
        bit_indices_lsb0=bits,
        eligible_frames=35,
        axes={axis: {"per_bit": models} for axis in ("X", "Y")},
    )
    fig = _xy_motion_figure(source(), 2, result)
    for axis, panel in zip(("X", "Y"), fig.axes, strict=True):
        assert panel.get_title(loc="left") == f"{axis}63 (MSB)"
        assert f"{axis}0 (LSB) outside view" in panel.get_title(loc="right")
        assert panel.xaxis_inverted()
        moving = next(line for line in panel.lines if line.get_label() == "Constant velocity")
        assert list(moving.get_xdata()) == bits and list(moving.get_ydata()) == curve
    assert any("Clock 2" in text.get_text() for text in fig.texts)


def test_no_track_produces_four_legible_artifacts(tmp_path):
    render(tmp_path, source(), dict(tracks=[], seed_count=2), [])
    assert sorted(x.name for x in tmp_path.iterdir()) == [
        "frames.csv",
        "payload.png",
        "summary.md",
        "synchronization.png",
    ]
    assert "No frame clock qualified" in (tmp_path / "summary.md").read_text()
    assert list(csv.DictReader((tmp_path / "frames.csv").read_text().splitlines())) == []
    for image in tmp_path.glob("*.png"):
        assert image.read_bytes().startswith(b"\x89PNG") and image.stat().st_size > 5_000


def test_partial_multiple_tracks_and_empty_control_slots(tmp_path):
    hit = dict(sample_index=32.125, cfo_hz=-83_500, sync=[0.5, 0.4], accepted=True)
    miss = dict(hit, sync=[0.1, 0.1], accepted=False)
    slots = [
        dict(
            slot=0,
            predicted_sample=32,
            seed=None,
            target=hit,
            controls=dict(wrong_lag=miss, off_time=None),
        ),
        dict(slot=1, predicted_sample=None, seed=hit, target=None, controls={}),
    ]
    recovered = dict(
        detections=1,
        full_id=dict(low16=None),
        unattributed_stack=dict(
            used_epochs=1,
            passed=[],
            tested_by_axis=dict(X=1, Y=0, Z=0),
            decisions=[dict(axis="X", bit_lsb0=63, passes=False)],
        ),
    )
    groups = dict(recovered=recovered, seeds=dict(detections=1, full_id=dict(low16=42)))
    render(tmp_path, source(), dict(tracks=[dict(slots=slots)] * 2, seed_count=2), [groups] * 2)
    rows = list(csv.DictReader((tmp_path / "frames.csv").read_text().splitlines()))
    assert len(rows) == 4 and rows[-1]["track"] == "2"
    assert float(rows[0]["correction_hz"]) == 83_500
    assert float(rows[0]["timing_adjustment_ns"]) == pytest.approx(2.08333333333)
    assert rows[0]["controls_tested"] == "1" and rows[0]["wrong_lag_accepted"] == "False"
    assert rows[1]["controls_tested"] == "0" and rows[1]["accepted"] == ""
    summary = (tmp_path / "summary.md").read_text()
    assert summary.count("**1/1 tested slots passed**") == 2
    assert "| Original starts | 1 | 42 |" in summary
    assert "| All recovered | 1 | — | 1 | 0 / 0 / 0 | 1 / 0 / 0 |" in summary


def test_mismatched_track_groups_are_rejected_before_writing(tmp_path: Path):
    with pytest.raises(ValueError, match="corresponding payload"):
        render(tmp_path, source(), dict(tracks=[{}], seed_count=0), [])
    assert not list(tmp_path.iterdir())


def test_random_frequency_figure_uses_held_frames_and_full_window_digital_sign():
    track = dict(
        slots=[
            dict(fold=0, predicted_sample=60_000, target=dict(cfo_hz=-83_000, accepted=False)),
            dict(fold=2, predicted_sample=120_000, target=dict(cfo_hz=-85_000, accepted=True)),
            dict(fold=2, predicted_sample=180_000, target=None),
        ],
        full_window_fit=dict(
            status="fitted", cfo_hz=-83_500, slope_hz_s=12_500, reference_time_s=0.1
        ),
    )
    curve, strips = _frequency_figure(source(), dict(tracks=[track])).axes
    assert list(curve.lines[0].get_xdata()) == [1]
    assert list(curve.lines[0].get_ydata()) == [83]
    assert list(curve.lines[2].get_ydata()) == [85]
    assert list(strips.lines[2].get_ydata()) == [3]
    full = curve.lines[-1]
    assert full.get_label() == "Full-window fit"
    assert list(full.get_xdata()) == [0, 200]
    assert list(full.get_ydata()) == [84.75, 82.25]


def test_random_no_clock_replay_includes_fit_png_in_report(tmp_path):
    render(
        tmp_path,
        source(),
        dict(tracks=[], seed_count=0, holdout={"method": "random-frame-linear-v1"}),
        [],
    )
    assert "random-linear-fits.png" in (tmp_path / "summary.md").read_text()
    assert (tmp_path / "random-linear-fits.png").read_bytes().startswith(b"\x89PNG")
