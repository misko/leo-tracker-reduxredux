import hashlib
import json

import numpy as np
import pytest

from tools.fullsample_benchmark import fullsamp06 as benchmark
from tools.rooftop_burst_replay import fullsamp05_windows as windows
from tools.rooftop_burst_replay import fullsamp06 as receiver


def clock(n=90):
    recording = "20261205T051710Z-01"
    ticks = np.arange(n, dtype=np.int64) * 640_000 + 100_000
    fold = windows.receiver_folds(recording, ticks)
    time = ticks / 480_000_000
    rng = np.random.default_rng(29)
    soft = rng.uniform(-1, 1, (n, 2, 4, 3, 64)).astype("f4")
    native = dict(
        recording=recording,
        clock=1,
        slot=np.arange(n),
        counter8=ticks + 8 * 12345,
        time_s=time,
        fold=fold,
        soft=soft,
        source_manifest_sha256="a" * 64,
        seal_sha256="b" * 64,
    )
    cache = dict(
        recipe=receiver.SEED_RECIPE,
        arms=receiver.ARM_NAMES,
        slot=native["slot"],
        counter8=native["counter8"],
        time_s=time,
        fold=fold,
        clean=np.ones(n, bool),
        fold_counts=np.bincount(fold, minlength=4),
        statuses=np.array(["paired"] * 4, dtype="U60"),
        mid_position=np.broadcast_to([2e6, -4e6, 3e6], (2, 4, 3)).copy(),
        mid_velocity=np.broadcast_to([5200.0, 2600.0, -3600.0], (2, 4, 3)).copy(),
        mid_acceleration=np.zeros((2, 4, 3)),
    )
    return native, cache


def run_clock(n, cache, profile="refined"):
    return receiver.analyze_clock(
        n["recording"],
        n["clock"],
        n["slot"],
        n["counter8"],
        n["time_s"],
        n["fold"],
        n["soft"],
        seeds=cache,
        profile=profile,
    )


def test_held_measurements_excluded_from_refinement_and_frame_counts():
    n, c = clock()
    old = run_clock(n, c)
    held = n["fold"] == 2
    n["soft"][held, :, 0] *= -1
    new = run_clock(n, c)
    assert new["states"][2] == old["states"][2]
    assert new["held_rows"] == old["held_rows"] == list(range(len(held)))
    np.testing.assert_array_equal(
        np.array(new["refined_xyz_m"])[held], np.array(old["refined_xyz_m"])[held]
    )
    stats = {k: np.array(v) for k, v in new["held_frame_bit_counts"].items()}
    np.testing.assert_array_equal(
        stats["refined_correct"] - stats["coarse_correct"], stats["gain"] - stats["loss"]
    )
    assert (
        stats["eligible"].shape == (4, 3, 64)
        and (stats["refined_correct"] <= stats["eligible"]).all()
    )
    c["statuses"][2] = "nonfinite_paired_state"
    partial = run_clock(n, c)
    assert partial["held_rows"] == np.flatnonzero(~held).tolist()
    assert partial["states"][2]["status"] == "no_paired_seed"


def test_native_and_cached_counter_and_recipe_provenance(tmp_path):
    n, c = clock()
    raw, seeds = tmp_path / "native.npz", tmp_path / "seeds.npz"
    np.savez(raw, **n)
    c["data_hash"] = hashlib.sha256(raw.read_bytes()).hexdigest()
    np.savez(seeds, **c)
    sha = hashlib.sha256(seeds.read_bytes()).hexdigest()
    r = benchmark.replay(raw, seeds=seeds, seed_sha256=sha, profile="refined")
    assert r["algorithm_name"] == "FULLSAMP06" and r["paired_held_frames"] == 90
    assert r["source_manifest_sha256"] == n["source_manifest_sha256"]
    assert r["seed_cache_sha256"] == sha
    with pytest.raises(ValueError, match="SHA-256"):
        benchmark.replay(raw, seeds=seeds, seed_sha256="0" * 64)
    n["soft"] = -n["soft"]
    np.savez(raw, **n)
    with pytest.raises(ValueError, match="different native input"):
        benchmark.replay(raw, seeds=seeds, seed_sha256=sha)
    c["recipe"] = "other"
    with pytest.raises(ValueError, match="recipe"):
        run_clock(n, c)
    n["fold"] = (n["fold"] + 1) % 4
    with pytest.raises(ValueError, match="receiver folds"):
        run_clock(n, None)
    n, c = clock()
    n["counter8"] = n["counter8"].copy()
    n["counter8"][2] += 8
    with pytest.raises(ValueError, match="counter origin"):
        run_clock(n, None)


@pytest.mark.parametrize("size", [0, 10])
def test_insufficient_and_empty_are_explicit_valid_json(size):
    native, _ = clock(size)
    r = run_clock(native, None)
    assert r["paired_held_frames"] == 0 and not r["refined_xyz_m"]
    assert all(row["status"] == "insufficient_clean_frames" for row in r["states"])
    json.dumps(r, allow_nan=False)


def test_local_refinement_corrects_displaced_linear_track_on_unseen_times():
    from tools.rooftop_burst_replay.velocity_prior import signs

    t = np.linspace(-0.47, 0.47, 109)
    p, v, a = -3810441.288, 3211.045, -1.34
    truth = p + t * v + 0.5 * t * t * a
    train = np.random.default_rng(12).permutation(len(t))[:80]
    train = np.sort(train)
    pp, vv = receiver.refine_axis(p + 0.102, v - 0.215, a, t[train], signs(truth[train]))
    held = np.setdiff1d(np.arange(len(t)), train)
    refined = pp + t[held] * vv + 0.5 * t[held] * t[held] * a
    assert np.max(np.abs(truth[held] - refined)) < 0.002


@pytest.mark.parametrize("profile", [receiver.RECOMMENDED, "both", "carrier_deep"])
def test_factorial_choices_use_only_training_frames_and_preserve_reference(profile):
    n, cache = clock(60)
    baseline = run_clock(n, cache, "refined")
    r = run_clock(n, cache, profile)
    np.testing.assert_array_equal(r["refined_xyz_m"], baseline["candidate_xyz_m"])
    counts = {name: np.asarray(values) for name, values in r["held_frame_bit_counts"].items()}
    np.testing.assert_array_equal(
        counts["candidate_correct"] - counts["refined_correct"],
        counts["candidate_gain_vs_refined"] - counts["candidate_loss_vs_refined"],
    )
    if profile in {"both", "carrier_deep"}:
        direct = {k: np.asarray(v) for k, v in r["conditional_low_direct_counts"].items()}
        assert direct["gained"].shape == (4, 3, 16)
        np.testing.assert_array_equal(
            direct["calibrated_calls"] - direct["previous_calls"], direct["gained"] - direct["lost"]
        )
    held = n["fold"] == 1
    n["soft"][held] *= -1
    changed = run_clock(n, cache, profile)
    assert r["states"][1] == changed["states"][1]
    np.testing.assert_array_equal(
        np.asarray(r["candidate_xyz_m"])[held], np.asarray(changed["candidate_xyz_m"])[held]
    )
