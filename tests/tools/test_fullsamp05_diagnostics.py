import json

import numpy as np
import pytest
from PIL import Image

from tools.rooftop_burst_replay import fs05_diagnostics as diagnostics
from tools.rooftop_burst_replay import fs05_diagnostics_motion as motion
from tools.rooftop_burst_replay import fs05_diagnostics_sources as sources
from tools.rooftop_burst_replay import fullsamp05


def test_shared_layout_forecast_preserves_motion_results_and_skips_second_fit(monkeypatch):
    n = 24
    soft = np.ones((n, 2, 4, 192))
    slots = np.arange(n)
    time = slots / 100.0
    folds = slots % 4
    mask = np.zeros((n, 3), dtype=np.uint64)
    prediction = np.ones((n, 4, 3, 64), dtype=np.int8)
    calls = []

    def forecast(*args):
        calls.append(1)
        return prediction

    monkeypatch.setattr(motion, "held_forecast", forecast)
    original = motion.evaluate(soft, time, folds, slots, mask, mask)
    assert original["status"] == "scored"
    assert motion.evaluate(soft, time, folds, slots, mask, mask, prediction=prediction) == original
    assert len(calls) == 1

SOURCE = dict(
    channel=2, center_hz=1_342_343_750, rf_bandwidth_hz=56_000_000, sample_rate_hz=60_000_000
)


def track(times, *, hz=0):
    return {
        "slots": [
            {
                "slot": i,
                "target": {"sample_index": float(s), "cfo_hz": hz, "accepted": True},
                "seed": {"sample_index": float(s), "cfo_hz": hz},
            }
            for i, s in enumerate(times)
        ]
    }


def test_guard_d24_d40_and_cfo():
    report = sources.layout(SOURCE, [track([1000], hz=-350_000)])
    d24, d40 = (report["layouts"][k] for k in ("24", "40"))
    assert all(all(d24[k]["frames_in_band"]) for k in "XYZ")
    assert all(d40["X"]["frames_in_band"]) and not any(d40["Z"]["frames_in_band"])
    assert sum(d40["Y"]["zero_offset_in_band"]) == 7
    assert sum(d40["Y"]["frames_in_band"]) > sum(d40["Y"]["zero_offset_in_band"])
    assert report["status"] == "geometry_only"


def test_geometry_counts_actual_fft_overlap_separately_from_covisibility():
    offset = int(sources.channel_reference.T[1, 0])
    readings = [track([4000]), track([4000 + offset]), track([40_000])]
    p = sources.peer_geometry(SOURCE, readings)
    assert p["shared_bins"] == 1 and p["max_concurrent_clocks"] == 3
    assert p["target_frames_touched"] == 1
    hit = next(r for r in p["intersections"] if r["field"] == "target")
    assert (hit["clock"], hit["peer_clock"], hit["overlap_samples"]) == (1, 2, p["fft_samples"])
    at_end = [track([4000]), track([4000 + offset + p["fft_samples"]])]
    assert not sources.peer_geometry(SOURCE, at_end)["target_frames_touched"]
    # Peer preamble ends at target+100. Only the PSS portion of the joint reference intersects.
    pss_only = [track([4000]), track([4100 - 2 * sources.frame_prefix.SLOT])]
    reference = next(
        r
        for r in sources.peer_geometry(SOURCE, pss_only)["intersections"]
        if r["clock"] == 1 and r["field"] == "reference"
    )
    assert reference["overlap_samples"] == 100 - sources.channel_reference.TRIM


def test_assignment_held_independent_vacant_slot_and_wrong_lag():
    first = 20_000 + np.arange(100) * 80_000
    times = [track(first, hz=10_000), track(first + 8_000, hz=-110_000)]
    own = times[0]["slots"][17]
    own["seed"] = None
    own["target"] = None
    missing = dict(sample_index=float(first[17]), cfo_hz=10_000)
    direct = dict(
        target=[missing, dict(sample_index=float(first[16]), cfo_hz=10_000)],
        wrong_lag=[dict(missing, cfo_hz=190_000)],
    )
    report = sources.assignment("held-source", times, direct)
    assert report["fitted_folds"] == 4
    assert report["unused"] == dict(target=1, wrong_lag=1)
    assert report["nominated"] == dict(target=1, wrong_lag=0)
    assert (report["nominations"][0]["clock"], report["nominations"][0]["slot"]) == (1, 17)
    assert report["frames_added_to_primary"] == 0


def test_native_numpy_frequency_and_sample_values_serialize_in_all_source_diagnostics():
    """Live scanner seeds carry NumPy scalars until a native report is first sealed."""
    source = dict(SOURCE)
    for key in ("center_hz", "sample_rate_hz", "rf_bandwidth_hz"):
        source[key] = np.int64(source[key])
    first = 20_000 + np.arange(100, dtype=np.int64) * 80_000
    tracks = [track(first, hz=np.int64(10_000)), track(first + 8_000, hz=np.int64(-110_000))]
    for tr in tracks:
        for row in tr["slots"]:
            row["seed"]["sample_index"] = np.int64(row["seed"]["sample_index"])
            row["target"]["sample_index"] = np.float32(row["target"]["sample_index"])
    for i in (17, 22):
        tracks[0]["slots"][i].update(seed=None, target=None)
    direct = dict(
        target=[dict(sample_index=first[17], cfo_hz=np.int64(10_500))],
        wrong_lag=[dict(sample_index=first[22], cfo_hz=np.float32(9000.75))],
    )
    report = json.loads(
        json.dumps(
            dict(
                layout=sources.layout(source, tracks),
                peers=sources.peer_geometry(source, tracks),
                assignment=sources.assignment("native-diagnostics", tracks, direct),
            ),
            allow_nan=False,
        )
    )
    assert report["layout"]["received_cfo_range_hz"] == [-110_000, 10_000]
    assert report["peers"]["sample_rate_hz"] == 60_000_000
    assert report["assignment"]["nominated"] == {"target": 1, "wrong_lag": 1}
    assert sorted((r["slot"], r["cfo_hz"]) for r in report["assignment"]["nominations"]) == [
        (17, 10_500),
        (22, 9000.75),
    ]


def test_paired_motion_witness_requires_both_signs_both_readers_and_no_reference_conflict():
    n, bit = 4, 37
    slot = np.arange(n) * 25
    folds = np.zeros(n, dtype=int)
    soft = np.zeros((n, 2, 4, 3, 64))
    expected = np.zeros((n, 4, 3, 64), dtype="i1")
    expected[:, 0, 2, bit] = [1, -1, 1, -1]
    soft[..., 2, bit] = 0.7
    soft[:, :, 0, 2, bit] = expected[:, 0, 2, bit, None] * 0.8
    mask = np.zeros((n, 3), dtype=np.uint64)
    mask[3, 2] = 1 << bit
    stat = motion.score(slot, folds, expected, soft, mask, np.zeros_like(mask))
    np.testing.assert_array_equal(stat[0, 2, bit], [2, 2, 2, 0, 1, 2])
    # Consume neither endpoint after a single weak read.
    soft[0, 1, 0, 2, bit] = 0.2
    stat = motion.score(slot, folds, expected, soft, mask, np.zeros_like(mask))
    assert stat[0, 2, bit, -1] == 0


def test_overlapping_windows_corroborate_blank_without_counting_covered_baseline():
    n = 120
    t = (np.arange(n) + 0.5) / n
    folds = np.arange(n) % 4
    soft = np.zeros((n, 2, 4, 192))
    soft[:, :, 0, 5] = -0.8
    base = np.zeros((n, 3), np.uint64)
    base[:8, 0] = 1 << 5
    scored = diagnostics.broad_windows(soft, t, folds, base, np.zeros_like(base))
    for width, hop in (("300", 75), ("400", 100)):
        row = scored[width]["axes"]["X"]
        assert scored[width]["hop_ms"] == hop
        assert row["added_by_bit"][5] == n - 8 and row["opposite_by_bit"][5] == 8
        assert [arm[5] for arm in row["raw_by_bit"]] == [n, 0, 0, 0]


@pytest.mark.parametrize("count", [0, 3])
def test_pngs_are_per_recording_and_include_no_clock_windows(tmp_path, count):
    tracks = [track([1000, 81_000, 161_000])] if count else []
    clocks = [{"accepted_frames": count}] if count else []
    entries = []
    if count:
        base = np.zeros((count, 3), dtype=np.uint64)
        read = np.zeros((count, 4, 48), dtype=np.int8)
        axes = fullsamp05.summarize(
            base, base, np.arange(count), read, read, np.ones((count, 3, 64), dtype=bool)
        )
        exp = diagnostics.experimental(
            np.zeros((count, 2, 4, 192)),
            np.arange(count) / 750,
            np.arange(count),
            np.arange(count),
            base,
            base,
        )
        entries = [dict(accepted_frames=count, axes=axes, experimental=exp)]
    diagnostics.publish(
        tmp_path,
        SOURCE,
        dict(tracks=tracks),
        clocks,
        dict(recording="scan-example", clocks=entries),
        direct=dict(target=[], wrong_lag=[]),
    )
    for key in diagnostics.NAMES:
        with Image.open(tmp_path / f"fullsamp05-{key}.png") as image:
            assert "scan-example" in image.info["Title"]
            image.verify()
    report = json.loads((tmp_path / diagnostics.DIAGNOSTICS).read_bytes())
    assert report["layout"]["frames"] == count
    assert report["assignment"]["status"] == "requires_two_measured_clocks"
    fig = diagnostics._layout("fixture", report["layout"])
    labels = [[t.get_text() for t in ax.get_xticklabels()] for ax in fig.axes[:4]]
    assert labels[0][0] == "MSB 15" and labels[0][-1] == "LSB 0"
    assert all(v[0] == "MSB 63" and v[-1] == "LSB 0" for v in labels[1:])
