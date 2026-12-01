import numpy as np

from tools.rooftop_burst_replay.velocity_plots import _bits, _folds


def test_clock_figures_show_bit_order_and_fold_quality_for_both_axes():
    axes = {
        axis: dict(
            consensus_indices={"supported": [0, 63], "changing": [0]},
            primary_agreement=np.ones((4, 64)),
            fold_velocity_mps=np.ones((3, 4, 4)),
            velocity_mps=1.0,
            published_velocity_mps=2.0,
            quality={"local_mps": 1.0, "fold_span_mps": 0.0, "passes": axis == "X"},
        )
        for axis in "XY"
    }
    result = {"axes": axes}
    bits = _bits("Bit support", "clock 2", result)
    folds = _folds("Velocity", "clock 2", result)
    for axis, panel, speed in zip("XY", bits.axes, folds.axes, strict=True):
        labels = [t.get_text() for t in panel.get_xticklabels()]
        assert labels[0] == f"{axis}63 (MSB)" and labels[-1] == f"{axis}0 (LSB)"
        assert sum(len(series.get_offsets()) for series in speed.collections) == 12
        assert ("passed" if axis == "X" else "failed") in speed.get_title(loc="left")
