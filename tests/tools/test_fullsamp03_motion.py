from types import SimpleNamespace

import numpy as np
import pytest

from tools.rooftop_burst_replay import fullsamp03_motion as model
from tools.rooftop_burst_replay import layout_evidence, motion_candidate, velocity_prior
from tools.rooftop_burst_replay.field_soft import BASE, LAYOUT, PN, fields, record_soft

# isort: split
from marker_replay import KNOWN


def test_frozen_channel_template_requires_correct_signs_and_coverage():
    start = 8 * LAYOUT
    frame = np.ones(len(fields.DATA), dtype=complex)
    offsets = np.arange(len(KNOWN))
    sites = BASE + start + offsets
    frame[sites] = (1 - 2 * KNOWN.astype(int)) * (
        1 - 2 * PN[(21465 + ((start + offsets) ^ 7)) % len(PN)].astype(int)
    )
    frame[BASE + start + np.asarray(model.MARKER_FLIPS[4])] *= -1
    units = np.tile(frame, (25, 1))
    mask = np.ones(units.shape, dtype=bool)
    assert model.marker_pass(units, mask, model.MARKER_FLIPS[4])
    assert not model.marker_pass(units, mask, model.MARKER_FLIPS[1])
    mask[4, BASE + start + 55] = False
    assert not model.marker_pass(units, mask, model.MARKER_FLIPS[4])


def test_marker_weighting_is_train_only_and_normalizes_leftovers(monkeypatch):
    slots = np.arange(70)
    train = slots[slots % 5 != 0]
    values = slots[:, None]
    mask = np.ones(values.shape, bool)
    marker = []

    def gate(data, available, flips):
        marker.append(data.copy())
        return len(marker) == 1

    monkeypatch.setattr(model, "marker_pass", gate)
    weights, log = model.training_weights(values, mask, slots, train, 2, "burst.1", 0, 1)
    assert log["active"] and log["pool_pass"] == [True, False]
    for i, group in enumerate(log["pool_slots"]):
        np.testing.assert_array_equal(marker[i][:, 0], group)
    assert not (set(slots[::5]) & set(np.concatenate(marker).ravel()))
    assert len(np.unique(np.concatenate(marker))) == 50
    passed, failed = (np.isin(train, g) for g in log["pool_slots"])
    np.testing.assert_allclose(weights[passed], 2 * weights[failed])
    np.testing.assert_allclose(weights[~(passed | failed)], weights[passed].mean() * 0.75)
    np.testing.assert_allclose(weights.mean(), 1)
    unweighted, unknown = model.training_weights(values, mask, slots, train, 8, "burst.1", 0, 1)
    assert unweighted is None and not unknown["template_available"]


@pytest.mark.parametrize("midpoint", [0.1, 0.2, 0.5])
def test_acceleration_grid_matches_training_signs_and_breaks_ties_at_center(midpoint):
    nominal = np.array([2_304_000.0, 5_023.25, -4.0])
    step = 2.0**-7
    t = np.linspace(-midpoint, midpoint, 30)
    site = int(np.log2(step / np.spacing(nominal[0])))
    state = nominal.copy()
    search = velocity_prior.native().fit_acceleration_grid
    search(t, np.zeros((len(t), 64)), len(t), site - 2, site + 3, midpoint, step, nominal[2], state)
    np.testing.assert_array_equal(state, nominal)
    truth = nominal + [step, 2 * step / midpoint, 2 * step / midpoint**2]
    data = velocity_prior.signs(truth[0] + (truth[1] * t + 0.5 * truth[2] * t * t))
    search(t, data, len(t), site - 2, site + 3, midpoint, step, nominal[2], state)
    np.testing.assert_allclose(state, truth, rtol=0, atol=1e-12)


@pytest.mark.parametrize("duration", [0.2, 1.0])
def test_fullsamp03_models_both_ends_of_window_on_shuffled_folds(duration):
    count = 12
    t = (np.arange(count) + 0.5) * duration / count
    folds = np.stack(
        [np.random.default_rng(seed).permutation(np.arange(count) % 4) for seed in range(3)]
    )
    position, velocity = np.array([2_450_000.0, -3_125_000.0]), np.array([-2_000.0, 4_000.0])
    centers = np.tile(
        np.stack((position, velocity), axis=-1)[:, None, None, None, :], (1, 3, 4, 4, 1)
    )
    acceleration = model.curved_motion.acceleration_xy(position, velocity)
    dt = t[:, None] - duration / 2
    soft = np.zeros((count, 2, 4, 64))
    soft[:, :, 0] = velocity_prior.signs(position + velocity * dt + 0.5 * acceleration * dt**2)
    markers = np.zeros((count, len(fields.DATA)), dtype=complex)
    inputs = dict(
        midpoint=duration / 2,
        slot=np.rint(t * 750).astype(int),
        time_s=t,
        folds=folds,
        centers=centers,
        common=soft,
        joint=soft,
        marker_products=markers,
        marker_masks=np.ones_like(markers, dtype=bool),
    )
    result = model.fit(inputs, "second-test", 1, 2, return_held_votes=(duration == 1.0))
    if duration == 1.0:
        votes = result["held_votes"]
        assert votes.shape == (2, 3, count, 4, 64)
        # Every held sign can be reversed without changing that fold's predictions.
        changed = soft.copy()
        held = folds[0] == 0
        changed[held] *= -1
        other = model.fit(
            dict(inputs, common=changed, joint=changed), "second-test", 1, 2,
            return_held_votes=True,
        )
        np.testing.assert_array_equal(votes[:, 0, held], other["held_votes"][:, 0, held])
    else:
        assert "held_votes" not in result
    for i, axis in enumerate("XY"):
        states = result["axes"][axis]["states"]
        np.testing.assert_allclose(states[:, :, 0], position[i], rtol=0, atol=1)
        assert result["axes"][axis]["decisions"].shape == (count, 64)
    with pytest.raises(ValueError, match="full-window"):
        model.fit(dict(inputs, midpoint=0.15), "bad-epoch", 1, 2)


def test_native_inputs_use_matching_frame_slots_and_following_symbol_pn(monkeypatch):
    # Encode the placement, readout and symbol in an artificial complex tone grid.
    slots = np.arange(3)
    offsets = np.tile([2_000, 4_000], (3, 1))
    starts = [8_000, 15_000, 24_000]
    track = dict(slots=[dict(target=dict(sample_index=s, cfo_hz=0)) for s in starts])
    mask = np.ones(len(fields.DATA), bool)
    reader = SimpleNamespace(
        samples=np.empty(40_000),
        rails=np.array([], int),
        arc=SimpleNamespace(covered=lambda data, cfo: mask),
    )
    data = dict(eligible=np.ones(3, bool), times=slots / 750, control_shifts=offsets)
    calls = []

    def grid(samples, pos, cfo, arc):
        calls.append(pos)
        return pos

    def project(pos, mask, mode="joint-129"):
        z = np.exp(1j * (np.arange(len(mask)) * 0.2 + pos * 0.0001 + (mode == "sss-17") * 0.4))
        return np.stack((z, z * 1j))

    monkeypatch.setattr(motion_candidate.channel_reference, "grids", grid)
    monkeypatch.setattr(motion_candidate.channel_reference, "masked_products", project)
    obs = motion_candidate.read_observations(
        reader, track, data, collect_fullsamp03=True, collect_fullsamp04=True
    )
    assert len(calls) == 9
    from tools.fullsample_benchmark.fullsamp07_iq import four_placements

    for i, start in enumerate(starts):
        expected = four_placements(reader, start + np.r_[0, offsets[i]], 0)
        primary = np.stack([obs["fields"][a][i] for a in "xyz"], axis=1)
        np.testing.assert_array_equal(primary.astype(np.float32), expected[0])
        np.testing.assert_array_equal(obs["bounded_secondary_placements"][i], expected[1])
        np.testing.assert_array_equal(obs["bounded_secondary"][i], expected[1, 0])
    result = dict(
        status="analyzed",
        slot=[0, 2],
        folds=[[0, 1]],
        time_s=[0.0, 2 / 750],
        midpoint_s=0.2,
        axes={a: dict(vote_center_midpoint_m=[0.0], vote_center_velocity_mps=[0.0]) for a in "XY"},
    )
    d = model.inputs(result, data, obs)
    legacy_receipt = {key: value for key, value in result.items() if key != "midpoint_s"}
    assert model.inputs(legacy_receipt, data, obs)["midpoint"] == 0.1
    np.testing.assert_array_equal(d["slot"], [0, 2])
    for j, i in enumerate([0, 2]):
        for mode, key in [("joint-129", "following_joint"), ("sss-17", "following_common")]:
            target = project(starts[i], mask, mode)
            expected = record_soft(
                target[1] * layout_evidence.FOLLOWING_CORRECTION, mask, bounded=mode == "joint-129"
            )
            np.testing.assert_array_equal(d[key][j], np.stack([expected[a] for a in "xy"]))
        np.testing.assert_array_equal(d["marker_products"][j], project(starts[i], mask)[0])
