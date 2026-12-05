import hashlib
import json
import sys

import numpy as np
import pytest

from tools.fullsample_benchmark import fullsamp07 as cli
from tools.rooftop_burst_replay import fullsamp07 as draft


def roster(n=40):
    recording = "symmetric-synthetic-clock"
    slots = np.arange(n)
    ticks = slots * 12_000_000
    return (
        recording,
        slots,
        8_000 + ticks,
        ticks / 480_000_000,
        draft.windows.receiver_folds(recording, ticks),
    )


def test_only_training_rows_reach_the_xyz_search_and_only_target_trains(monkeypatch):
    recording, slots, counters, t, folds = roster()
    rng = np.random.default_rng(8943)
    primary = rng.uniform(-2, 2, (len(t), 4, 3, 64)).astype("f4")
    secondary = rng.uniform(-2, 2, primary.shape).astype("f4")
    # A bad control measurement must remove the same frame on every axis and placement.
    secondary[5, 3, 2, 28] = np.nan
    calls = []

    def search(train_time, signs, offsets, steps):
        k = len(calls)
        train = (folds != k) & (slots != 5)
        np.testing.assert_array_equal(train_time, t[train] - 0.5)
        expected = np.clip((primary[train, 0] + secondary[train, 0]) / 2, -1, 1)
        np.testing.assert_array_equal(signs, expected)
        calls.append(k)
        return None if k == 1 else np.ones((3, 3))

    monkeypatch.setattr(draft.symmetric, "fit", search)
    result = draft.analyze_clock(recording, 1, slots, counters, t, folds, primary, secondary)
    assert calls == list(range(4))
    assert result["per_fold"][1]["status"] == "no_symmetric_fit"
    assert result["held_rows"] == slots[(folds != 1) & (slots != 5)].tolist()


def test_all_placements_and_every_bit_grade_equivariantly(monkeypatch):
    recording, slots, counters, t, folds = roster()
    state = np.array([[-2_153_104.11, 3_204_291.25, -545_043.40], [83, -5, 20], [2, -1, 3]])
    dt = (t - 0.5)[:, None]
    xyz = state[0] + dt * state[1] + 0.5 * dt * dt * state[2]
    bits = (xyz.view("<u8")[..., None] >> np.arange(64, dtype="u8")) & 1
    primary = np.repeat((1 - 2 * bits.astype("f4"))[:, None], 4, axis=1)
    primary[:, 1] *= -1
    secondary = primary.copy()
    secondary[:, 2, 1, 63] *= -1
    secondary[:, 3, 0, 0] *= 0.549
    secondary[:, 2, 2, 31] *= 0.55

    def grade(axes):
        monkeypatch.setattr(draft.symmetric, "fit", lambda *args: state[:, axes])
        result = draft.analyze_clock(
            recording, 1, slots, counters, t, folds, primary[:, :, axes], secondary[:, :, axes]
        )
        return np.array(result["qualified_counts"]), np.array(result["matched_counts"])

    eligible, matches = grade([0, 1, 2])
    assert np.all(matches[0] == len(slots)) and np.all(matches[1] == 0)
    assert eligible[2, 1, 63] == eligible[3, 0, 0] == 0
    assert eligible[2, 2, 31] == len(slots)
    for axes in ([2, 0, 1], [1, 2, 0]):
        rotated = grade(axes)
        np.testing.assert_array_equal(rotated, [eligible[:, axes], matches[:, axes]])


def test_real_search_tracks_all_axes_in_a_covariantly_relabelled_reference_frame(monkeypatch):
    orbit = draft.symmetric
    joint = orbit.joint
    rng = np.random.default_rng(163)
    t = np.sort(rng.choice(750, 72, replace=False)) / 750 - 0.5
    p = joint.SITE * 1.076
    v = orbit.circular_projection(p[None], np.array([[4200.0, -5000.0, -2200.0]]))[0]
    v = v * 0.993 + 75 * p / np.linalg.norm(p)
    a = joint.acceleration(p, v)
    xyz = np.ascontiguousarray(p + t[:, None] * v + 0.5 * t[:, None] ** 2 * a)
    signs = 1 - 2 * ((xyz.view("u8")[..., None] >> draft.BITS) & 1).astype(float)

    def forbidden(*args, **kwargs):
        pytest.fail("An asymmetric original search was called")

    for fn in ("fit_pair", "seed_bank", "search_arm", "joint_score", "axis_pool"):
        monkeypatch.setattr(joint, fn, forbidden)
    baseline = orbit.fit(t, signs, draft.OFFSETS, draft.STEPS_M)
    # Relabel the receiver, the geodetic/spin prior and all RF measurements together.
    # The Earth-fixed z axis is a physical direction, so merely permuting observed RF
    # while keeping that prior fixed would describe a different orbit.
    axes = [2, 0, 1]
    inverse = np.argsort(axes)
    orig_prior, orig_accel, orig_circular = (
        joint.orbit_prior,
        joint.acceleration,
        orbit.circular_projection,
    )
    site = joint.SITE.copy()
    monkeypatch.setattr(joint, "SITE", site[axes])

    def transformed_prior(states):
        # Prior retains the real receiver location in the unpermuted coordinates.
        with monkeypatch.context() as context:
            context.setattr(joint, "SITE", site)
            return orig_prior(
                np.column_stack((states[:, :3][:, inverse], states[:, 3:][:, inverse]))
            )

    def rotate(fn):
        def transformed(p, v):
            return fn(p[..., inverse], v[..., inverse])[..., axes]

        return transformed

    monkeypatch.setattr(joint, "orbit_prior", transformed_prior)
    monkeypatch.setattr(joint, "acceleration", rotate(orig_accel))
    monkeypatch.setattr(orbit, "circular_projection", rotate(orig_circular))
    relabelled = orbit.fit(t, signs[:, axes], draft.OFFSETS, draft.STEPS_M)
    assert np.linalg.norm(baseline[0] - p) < 0.1
    assert np.linalg.norm(baseline[1] - v) < 0.1
    np.testing.assert_allclose(relabelled[:, inverse], baseline, atol=0.1, rtol=0)
    for j in range(3):
        missing = signs.copy()
        missing[:, j] = 0
        assert orbit.fit(t, missing, draft.OFFSETS, draft.STEPS_M) is None


def test_archived_and_direct_cli_bindings(tmp_path, monkeypatch):
    recording, slot, counter8, time_s, fold = roster(5)
    native = tmp_path / "native.npz"
    reader = tmp_path / "reader.npz"
    result = tmp_path / "result.json"
    common = dict(
        recording=recording,
        clock=1,
        slot=slot,
        counter8=counter8,
        time_s=time_s,
        fold=fold,
        source_manifest_sha256="a" * 64,
        seal_sha256="b" * 64,
    )
    soft = np.ones((len(slot), 2, 4, 3, 64), dtype="f4")
    np.savez(native, soft=soft, **common)
    with pytest.raises(ValueError, match="all-placement bounded"):
        cli.replay(native)
    bind = hashlib.sha256(native.read_bytes()).hexdigest()
    np.savez(reader, **common, sss_bounded=soft[:, 1], native_sha256=bind)
    archived = cli.replay(native, reader)
    assert archived["bounded_reader_sha256"] == hashlib.sha256(reader.read_bytes()).hexdigest()
    assert archived["native_sha256"] == bind
    assert archived["native_frames"] == 5 and archived["predicted_frames"] == 0
    for row in archived["per_fold"]:
        assert row["status"] == "insufficient_clean_frames"
    np.savez(reader, **(common | {"clock": 2}), sss_bounded=soft[:, 1], native_sha256=bind)
    with pytest.raises(ValueError, match="different native clock"):
        cli.replay(native, reader)
    np.savez(reader, **common, sss_bounded=soft[:, 1, 0], native_sha256=bind)
    with pytest.raises(ValueError, match="four placements"):
        cli.replay(native, reader)
    np.savez(native, **common, schema=draft.INPUT_SCHEMA, soft=soft)
    monkeypatch.setattr(sys, "argv", ["fullsamp07", str(native), "--output", str(result)])
    cli.main()
    direct = json.loads(result.read_bytes())
    assert direct["algorithm_name"] == "FULLSAMP07" and direct["bounded_reader_sha256"] is None
    assert direct["schema"] != "leo.rooftop-fullsamp07-draft-clock/v1"
    assert cli.replay(native, prefix_only=True)["schema"] == "leo.rooftop-fullsamp07-draft-clock/v1"
    assert direct["per_fold"] == archived["per_fold"]


@pytest.mark.parametrize("bad", ["fold", "counter", "time", "reader"])
def test_rejects_invalid_labels_counters_time_and_unbounded_reader(bad):
    recording, slot, counter8, time_s, fold = roster(5)
    primary = np.ones((5, 4, 3, 64), dtype="f4")
    second = primary.copy()
    if bad == "fold":
        fold = (fold + 1) % 4
    elif bad == "counter":
        counter8[1] += 1
    elif bad == "time":
        time_s[0] = np.nextafter(time_s[0], 1)
    else:
        second[0, 0, 1, 0] = 2.1
    with pytest.raises(ValueError):
        draft.fit_clock(recording, slot, counter8, time_s, fold, primary, second)
