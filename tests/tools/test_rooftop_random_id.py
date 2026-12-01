import numpy as np
import pytest

from tools.rooftop_burst_replay import minute_fields, random_id
from tools.rooftop_burst_replay.payload import wide

# isort: split
import id_anchor as anchor


def test_native_id_gates_use_identical_random_frames_including_odd_extension(monkeypatch):
    slots = np.arange(19)
    t = np.r_[0, np.arange(1, 18) * 1600, 39_000]
    cfo = slots + 50000.0
    iq = np.zeros(40_000)
    monkeypatch.setattr(anchor, "prepare", lambda: ("sss", None, None))
    seen = []

    def extract(raw, times, carriers, _, **kwargs):
        # Extraction remains chronological and phase scrambling remains tied to the same frames.
        np.testing.assert_array_equal(carriers, cfo[1:-1])
        is_off = np.array_equal(times, t[1:-1] + 3200)
        if not is_off:
            np.testing.assert_array_equal(times, t[1:-1])
        signal = carriers + (200 if is_off else 300 if kwargs.get("phase_null") else 0)
        return signal, carriers + 100, carriers + 400

    def full_fit(z, q, wrong, off, null):
        seen.append(z.copy())
        for series, offset in [(q, 400), (wrong, 100), (off, 200), (null, 300)]:
            np.testing.assert_array_equal(series, z + offset)
        return dict(decision=dict(number=72), fits={})

    def extra(z, carriers, quality, number, *, first_group_size):
        assert number == 72 and first_group_size == 8
        np.testing.assert_array_equal(carriers, seen[-1])
        np.testing.assert_array_equal(quality, carriers + 400)
        assert any(np.array_equal(z, carriers + delta) for delta in [0, 100, 200])
        return [[dict(epochs=n, bit=1, sync_weighted_bit=1)] for n in (8, 9)]

    monkeypatch.setattr(anchor.rs.pool, "extract", extract)
    monkeypatch.setattr(anchor.rs.scan_decode, "full_fit", full_fit)
    monkeypatch.setattr(anchor.extension, "read_extra", extra)
    raw_starts = t * wide.SOURCE_RATE / wide.mr.RATE

    def evaluate(index):
        return random_id.evaluate(iq, raw_starts[index], cfo[index], slots[index], "b004", 1)

    read = evaluate(np.arange(len(slots)))
    assert read["epochs"] == 17 and read["low16"] == 72 + (1 << 15)
    groups = read["split"]["groups"]
    assert [len(g) for g in groups] == [8, 9]
    assert set(groups[0]).isdisjoint(groups[1])
    assert set(groups[0] + groups[1]) == set(slots[1:-1])
    assert all(min(group) < 9 < max(group) for group in groups)
    np.testing.assert_array_equal(seen[0], cfo[groups[0] + groups[1]])
    assert evaluate(np.arange(len(slots))[::-1]) == read


def test_extension_default_and_random_groups_retain_all_odd_frames():
    z = np.ones((17, len(anchor.rs.pool.PHYSICAL_BINS)), dtype=complex)
    cfo, quality = np.zeros(len(z)), np.ones(len(z))
    default = anchor.extension.read_extra(z, cfo, quality, 72)
    aligned = anchor.extension.read_extra(z, cfo, quality, 72, first_group_size=8)
    assert [g[0]["epochs"] for g in default] == [9, 8]
    assert [g[0]["epochs"] for g in aligned] == [8, 9]


def test_number_decision_random_groups_abstain_when_underpopulated():
    sample = dict(accepted=True, sample_index=10_000, cfo_hz=0.0)
    track = dict(slots=[dict(slot=19, target=sample, seed=None)])
    read = minute_fields.number_decision(np.zeros(40000), track, burst="b004", track_number=1)
    assert read["status"] == "abstain"
    assert read["reads"]["fractional_starts"]["split"]["groups"] == [[], [19]]
    assert read["reads"]["integer_seeds"]["split"]["groups"] == [[], []]
    with pytest.raises(ValueError, match="unique physical"):
        random_id.evaluate(np.zeros(40000), [10000, 11000], [0, 0], [4, 4], "b004", 1)
