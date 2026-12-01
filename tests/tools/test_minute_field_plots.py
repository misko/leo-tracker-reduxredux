import json

import numpy as np

from tools.rooftop_burst_replay import minute_fields as fields
from tools.rooftop_burst_replay import xy_motion


def test_plot_rows_match_random_held_predictions_and_keep_missing_slots(tmp_path, monkeypatch):
    active = np.ones(15, dtype=bool)
    active[[0, 13]] = False
    mask = active.copy()
    mask[[2, 12]] = False
    signed = np.random.default_rng(4321).uniform(-1, 1, (len(mask), 80))
    data = dict(
        signed=signed,
        active=active,
        eligible=mask,
        words=[],
        markers=np.zeros_like(active),
        phases=np.zeros_like(active),
    )
    # The baseline lost one otherwise clean frame to incomplete paired-axis coverage.
    fit_slots = np.flatnonzero(mask)[1:]
    fit_folds = xy_motion.frame_folds("b004", 1, fit_slots, xy_motion.SEED)
    prediction = np.linspace(-5.02e6, -5.019e6, len(fit_slots))
    baseline = dict(
        status="analyzed",
        burst="b004",
        seeds=[xy_motion.SEED],
        slot=fit_slots.tolist(),
        folds=[fit_folds.tolist()],
        fitted_bit_range_lsb0=[37, 63],
        axes=dict(
            X=dict(
                midpoint_m=-5.020e6,
                velocity_mps=5000.0,
                held_target_m=dict(moving=prediction.tolist()),
            )
        ),
    )
    images = {}

    def capture(_, __, values, accepted, eligible, *, mode):
        images[mode] = fields.frame_heatmap.display_data(values, accepted, eligible, mode)[0]

    monkeypatch.setattr(fields.frame_heatmap, "render", capture)
    monkeypatch.setattr(fields, "write_csv", lambda *_: None)
    decision = dict(low15=None, low16=None, status="abstain")
    clock = fields.track_products(tmp_path, 1, {}, data, decision, xy_motion=baseline)
    assert clock["motion"]["split_method"] == "random_frame"
    np.testing.assert_array_equal(images["bits"].mask.all(axis=1), ~active)
    np.testing.assert_array_equal(images["random_static"].mask.all(axis=1), ~mask)
    plot = images["random_held"]
    np.testing.assert_array_equal(np.flatnonzero(~plot.mask.all(axis=1)), fit_slots)
    np.testing.assert_allclose(
        plot[fit_slots, 16:],
        signed[fit_slots, 16:] * fields.fit.signs(prediction, np.arange(63, -1, -1)),
    )
    for f in np.unique(fit_folds):
        training = fit_slots[fit_folds != f]
        held = fit_slots[fit_folds == f]
        np.testing.assert_allclose(
            plot[held, :16], signed[held, :16] * np.sign(signed[training, :16].sum(axis=0))
        )
    fit = json.loads((tmp_path / "clock-01-fits.json").read_text())
    assert fit["fit_slots"] == fit_slots.tolist() and fit["fit_folds"] == fit_folds.tolist()
    assert fit["fit_bits_lsb0"] == list(range(37, 64))
