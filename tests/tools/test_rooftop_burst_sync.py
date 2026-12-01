import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from rooftop_burst_replay import sync  # noqa: E402


def test_three_timing_probes_recover_known_frequency_and_edge_control():
    rng = np.random.default_rng(400)
    length = 240
    refs = []
    iq = np.zeros(60_000, dtype="complex64")
    times = np.array([400, 56_000])
    cfo = 183_250
    rotation = np.exp(2j * np.pi * cfo * np.arange(length) / sync.RATE)
    for lag in (0, sync.SPS):
        template = rng.normal(size=length) + 1j * rng.normal(size=length)
        refs.append(template / np.linalg.norm(template))
        for t in times:
            start = t + sync.TRIM + lag
            iq[start : start + length] = template * rotation
    frequencies = 185_000 + sync.linear_carrier.MID_OFFSETS
    assert (
        frequencies[np.argmax(sync._frequency_scores(iq, times, refs, frequencies).mean(axis=0))]
        == cfo
    )
    prediction = int(times[-1] * sync.UPSAMPLE + 1)
    actual = sync.measure(iq, prediction, sync.SPS, refs, cfo, 0)
    assert actual["accepted"]
    assert actual["sample_index"] == times[-1]
    null = sync.measure(iq, prediction, sync.SPS, refs, cfo, 20_526)
    assert null["sample_index"] < times[-1] and not null["accepted"]
    assert sync.measure(iq, 0, sync.SPS, refs, cfo, 0) is None


def test_index_includes_missed_arrivals_before_first_seed_and_after_last_seed():
    ticks, labels = sync.slot_grid([100 + 2 * 80_001, 100 + 4 * 80_001], 80_001, 480_000)
    assert list(labels) == [2, 4]
    assert list(ticks) == list(range(6))


def test_insufficient_training_seeds_abstains_on_the_held_group(monkeypatch):
    period = sync.TICK
    samples = [200, 200 + period]
    seeds = {s: dict(sample_index=s, cfo_hz=0, sync=[0.7, 0.6]) for s in samples}
    iq = np.zeros(8 * period, dtype="complex64")
    templates = [np.ones(240)] * 2
    monkeypatch.setattr(sync.linear_carrier, "fit_line", lambda *args: (0, 0))
    track = sync.refine_track(iq, samples, {"period_samples": period}, seeds, templates)
    seed_folds = {row["fold"] for row in track["slots"] if row["seed"]}
    for fit in track["folds"]:
        expected = "insufficient training seeds" if fit["fold"] in seed_folds else "fitted"
        assert fit["status"] == expected
    for row in track["slots"]:
        if row["fold"] in seed_folds:
            assert row["target"] is None
        else:
            assert row["target"] and not row["target"]["accepted"]


def test_no_blind_seeds_does_not_generate_candidate_frames():
    iq = np.zeros(450, dtype="complex64")
    meta = {"sample_rate_hz": sync.RATE, "center_hz": 1_328_046_875}
    result = sync.recover(iq, meta)
    assert not result["tracks"] and result["seed_count"] == result["seed_wrong_spacing_count"] == 0
    assert result["holdout"]["method"] == "random-frame-linear-v1"
    with pytest.raises(ValueError, match="60 MS/s"):
        sync.recover(iq.real, meta)


def test_random_assignment_is_reproducible_balanced_and_spans_the_window():
    carrier = sync.linear_carrier
    first = carrier.frame_folds(150, "burst-004", 1)
    assert np.array_equal(first, carrier.frame_folds(150, "burst-004", 1))
    assert not np.array_equal(first, carrier.frame_folds(150, "burst-004", 2))
    assert not np.array_equal(first, carrier.frame_folds(150, "burst-005", 1))
    assert sorted(np.bincount(first)) == [37, 37, 38, 38]
    assert all(set(quarter) == {0, 1, 2, 3} for quarter in np.array_split(first, 4))


@pytest.mark.parametrize(("midpoint", "slope"), [(-65000, 12500), (1_200_000, 0)])
def test_line_fits_a_linear_drift_or_a_stationary_carrier_at_the_search_edge(midpoint, slope):
    carrier = sync.linear_carrier
    times = np.linspace(-0.099, 0.099, 71)
    grid = carrier.frequency_grid(midpoint, 0.1)
    difference = grid[None, :] - midpoint - slope * times[:, None]
    scores = 1 - (difference / 100_000) ** 2
    assert carrier.fit_line(scores, times, grid, midpoint, 0.1, 1_200_000) == (midpoint, slope)


def test_each_slot_and_control_use_its_held_out_line(monkeypatch):
    n = 20
    samples = 200 + np.arange(n) * sync.TICK
    seeds = {s: dict(sample_index=int(s), cfo_hz=int(-90000 + i)) for i, s in enumerate(samples)}
    clock = {"period_samples": sync.TICK}
    iq = np.zeros(n * sync.TICK, dtype="complex64")
    refs = [np.ones(10)] * 2
    starts_and_seeds = []

    def inspect_profiles(iq, starts, refs, frequencies):
        starts_and_seeds.append((starts.copy(), int(np.median(frequencies))))
        return None

    monkeypatch.setattr(sync, "_frequency_scores", inspect_profiles)
    monkeypatch.setattr(
        sync.linear_carrier, "fit_line", lambda *args: (1000 * len(starts_and_seeds), 20000)
    )
    monkeypatch.setattr(sync, "measure", lambda iq, predicted, lag, refs, hz, off: {"cfo_hz": hz})
    track = sync.refine_track(iq, samples, clock, seeds, refs, burst_key="replay", clock_number=2)
    membership = np.array([r["fold"] for r in track["slots"]])
    for f, (starts, seed_hz) in enumerate(starts_and_seeds[:4]):
        train = membership != f
        np.testing.assert_array_equal(starts, samples[train])
        assert seed_hz == int(np.median([seeds[int(s)]["cfo_hz"] for s in samples[train]]))
    np.testing.assert_array_equal(starts_and_seeds[-1][0], samples)
    assert track["full_window_fit"]["cfo_hz"] == 5000
    for row in track["slots"]:
        fit = track["folds"][row["fold"]]
        seconds = row["predicted_sample"] / sync.RATE - fit["reference_time_s"]
        expected = round(1000 * (1 + row["fold"]) + 20000 * seconds)
        assert row["target"]["cfo_hz"] == expected
        assert [c["cfo_hz"] for c in row["controls"].values()] == [expected] * 3


def test_search_reports_peaks_below_gate_and_preserves_original_decisions():
    rng = np.random.default_rng(8120)
    iq = (rng.normal(size=4000) + 1j * rng.normal(size=4000)).astype("complex64")
    templates = [
        (rng.normal(size=240) + 1j * rng.normal(size=240)).astype("complex64") for _ in range(2)
    ]

    def arm():
        return dict(best_coarse=None, coarse_peaks=0)

    blank = {"target": arm(), "wrong_lag": arm()}
    assert sync.wide.acquisition(iq, templates, 0, diagnostics=blank) == ([], [])
    for values in blank.values():
        assert 0 < values["best_coarse"]["sum"] < sync.wide.COARSE_MIN_SUM
        assert values["coarse_peaks"] == 0
    start = 2000
    for lag, template in zip((0, sync.SPS), templates, strict=True):
        iq[start + lag : start + lag + len(template)] = template
    stats = {"target": arm(), "wrong_lag": arm()}
    original = sync.wide.acquisition(iq, templates, 0)
    assert (
        sync.wide.acquisition(
            iq,
            templates,
            0,
            diagnostics=stats,
            core=(start, start + 1),
            sample_offset=-sync.TRIM,
        )
        == original
    )
    assert stats["target"]["coarse_peaks"] == 1
    assert stats["target"]["best_coarse"]["sample_index"] == start - sync.TRIM
    assert stats["target"]["best_coarse"]["sum"] == pytest.approx(2, abs=1e-5)
    assert len(original[0]) == 1


def test_clock_failure_diagnostics_distinguish_count_span_and_frequency():
    frames = [
        {"sample_index": 100 + slot * sync.TICK, "cfo_hz": 80_000, "sync": [0.4, 0.5]}
        for slot in range(25)
    ]
    for seeds, reason, best in [
        ([], "no_refined_pairs", None),
        (frames[:11], "too_few_refined_pairs", None),
        (frames[:12], "insufficient_span", 12),
        (
            [{**row, "cfo_hz": i * 120_000} for i, row in enumerate(frames)],
            "insufficient_coherent_seeds",
            1,
        ),
        (frames, "clock_found", 25),
    ]:
        diagnostics = {}
        original = sync.clocks(seeds)
        assert sync.clocks(seeds, diagnostics=diagnostics) == original
        assert diagnostics["reason"] == reason
        assert diagnostics["best_group_seeds"] == best
    assert diagnostics["best_group_span_ms"] == pytest.approx(32)
