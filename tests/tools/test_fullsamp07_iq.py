from types import SimpleNamespace

import numpy as np

from tools.fullsample_benchmark import fullsamp07_iq as raw


def test_preamble_sequence_is_identical_for_all_physical_fields():
    # The shared legacy accessor also returns axis-specific coordinate tones. Timing
    # uses only its *common* secondary synchronization sequence.
    for axis in "XYZ":
        np.testing.assert_array_equal(raw.sync.wide.axis_model(axis)[1], raw.channel_reference.SSS)


def test_both_phase_readers_use_bounded_amplitudes_and_all_four_placements(monkeypatch):
    size = len(raw.fields.DATA)
    mask = np.arange(size) % 7 != 0
    reader = SimpleNamespace(arc=SimpleNamespace(covered=lambda data, cfo: mask), samples=None)
    placements = [100, 400, 800]
    rng = np.random.default_rng(7)
    grids = {
        (start, method): rng.normal(size=(2, size)) + 1j * rng.normal(size=(2, size))
        for start in placements
        for method in raw.READERS
    }
    monkeypatch.setattr(raw.channel_reference, "grids", lambda samples, start, cfo, arc: start)
    monkeypatch.setattr(
        raw.channel_reference, "masked_products", lambda grid, mask, mode: grids[grid, mode]
    )
    result = raw.four_placements(reader, placements, 0.0)
    assert result.shape == (2, 4, 3, 64)
    for r, method in enumerate(raw.READERS):
        for p, (start, symbol) in enumerate([(100, 0), (100, 1), (400, 0), (800, 0)]):
            expected = raw.field_soft.record_soft(grids[start, method][symbol], mask, bounded=True)
            for a, axis in enumerate("xyz"):
                np.testing.assert_array_equal(result[r, p, a], expected[axis].astype("float32"))


def test_acceptance_only_uses_preambles_and_clip_free_placements(monkeypatch):
    # Only Z has signal here. Missing X and Y must not reject a frame.
    size = 240_000
    evidence = np.full((2, 4, 3, 64), np.nan, dtype="float32")
    evidence[:, :, 2] = 1.2
    reader = SimpleNamespace(samples=range(size), rails=np.array([90_300]))
    source = dict(
        sample_rate_hz=60_000_000, first_sample_sequence=87, capture_first_sample_sequence=87
    )
    targets = [(10_000.125, True), (90_000.5, True), (170_000.375, False)]
    track = dict(
        slots=[
            dict(slot=i, target=dict(accepted=accept, sample_index=t, cfo_hz=2040))
            for i, (t, accept) in enumerate(targets)
        ]
    )
    monkeypatch.setattr(raw, "four_placements", lambda reader, placements, cfo: evidence)
    result = raw.extract_clock(reader, track, source, "burst", 1)
    np.testing.assert_array_equal(result["slot"], [0])
    assert result["counter8"].tolist() == [8 * 87 + 80_001]
    assert result["time_s"].tolist() == [10_000.125 / 60_000_000]
    np.testing.assert_array_equal(result["soft"], evidence[None])
    track["slots"] = []
    empty = raw.extract_clock(reader, track, source, "burst", 1)
    assert empty["soft"].shape == (0, 2, 4, 3, 64)
    assert empty["displacements"].shape == (0, 2)


def test_verified_but_unacquired_scan_publishes_a_zero_clock_denominator(monkeypatch, tmp_path):
    source = dict(
        first_sample_sequence=0,
        end_sample_sequence=60_000_000,
        sample_rate_hz=60_000_000,
        center_hz=1_342_343_750,
        manifest_sha256="abc",
        verified_sha256="def",
        iq_sha256=["ghi"],
    )
    pairs = np.zeros((12, 2), dtype="<i2")
    receipt = dict(schema=raw.profile_source.SECOND_SCHEMA, rf_bandwidth_hz=56_000_000)

    def read(path, *, include_fleet_context):
        assert include_fleet_context is False
        return pairs, source, receipt

    monkeypatch.setattr(raw.profile_source, "read", read)
    monkeypatch.setattr(raw.profile_source, "views", lambda *_: iter([("full", pairs, source, {})]))
    monkeypatch.setattr(
        raw.sync,
        "recover",
        lambda iq, source: dict(seed_count=2, seed_wrong_spacing_count=1, tracks=[]),
    )
    result = raw.analyze(tmp_path / "example", tmp_path)
    assert result["clocks"] == [] and result["seeds"] == 2 and result["wrong_spacing_seeds"] == 1
    assert [p.name for p in tmp_path.iterdir()] == ["manifest.json"]
