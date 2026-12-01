from types import SimpleNamespace

import numpy as np
import pytest

from tools import export_rooftop_x_bits as exporter
from tools.export_rooftop_x_bits import bit_measurements, control_ranks, fields

# isort: split
from layout_probe import PN


def test_frame_events_describes_the_fit_used_by_each_ledger():
    target = dict(accepted=True, cfo_hz=81250)
    sync = {"tracks": [{"slots": [{"slot": 0, "target": target}]}]}
    old, events = exporter.frame_events({"synchronization": sync}, 1)
    sync["holdout"] = {"method": "random-frame-linear-v1"}
    current, new_events = exporter.frame_events({"synchronization": sync}, 1)
    assert events == new_events == [(0, target)]
    assert "constant carrier" in old and "other quarters" in old
    assert "linear carrier" in current and "random folds" in current


def test_known_word_and_phase_on_selected_x_resources():
    word = 0xA2123456789ABCDE
    bit = np.arange(64)
    sites = 228 + 8 * 24 + 60 + bit
    scramble = 1 - 2 * PN[(21465 + ((8 * 24 + 60 + bit) ^ 7)) % 32767].astype(int)
    symbol = np.array([-1 if word >> int(b) & 1 else 1 for b in bit])
    obs = np.ones((2, len(fields.DATA)), dtype=complex)
    obs[0, sites] = -3 * scramble * symbol * np.exp(1j * np.pi / 3)
    obs[1, sites] = -7 * scramble
    visible = np.ones(len(fields.DATA), dtype=bool)
    measured = bit_measurements(obs, visible)
    np.testing.assert_allclose(measured[0], 0.5 * symbol)
    np.testing.assert_allclose(measured[1], 1)
    assert fields.pack_u64(measured[0] < 0) == word
    obs[:, sites[4]] = 0
    visible[sites[5]] = False
    assert np.isnan(bit_measurements(obs, visible)[:, 4:6]).all()


def test_control_percentiles_exclude_same_fold_and_unusable_epochs():
    nominal = np.array([[0.5, np.nan], [0.75, 0.1], [0.25, 0.1], [0.5, 0.1]])
    control = np.array([[0.9, np.nan], [0.7, np.nan], [0.5, np.nan], [0.99, 0.3]])
    folds = np.array([0, 0, 1, 2])
    clean = np.array([True, True, True, False])
    ranks = control_ranks(nominal, control, folds, clean)
    np.testing.assert_allclose(ranks[:, 0], [50, 100, 0, 100 / 6])
    assert np.isnan(ranks[:, 1]).all()


def test_export_calibrates_interleaved_physical_frames_within_each_observation():
    # An aperture larger than the recording skips all expensive symbol extraction.
    reader = SimpleNamespace(samples=np.zeros(10), rails=np.array([], dtype=int))
    events = [(s, dict(sample_index=s / 8, cfo_hz=0, sync=(0.5, 0.5))) for s in range(32)]

    def read(key, rows):
        measured, _, _ = exporter.extract(reader, rows, 60_000_000, burst_key=key)
        return {r["frame_slot"]: r["control_fold"] for r in measured}

    folds = read("burst-a", events)
    assert folds == read("burst-a", events[::-1]) and folds != read("burst-b", events)
    assert sorted(np.bincount(list(folds.values()))) == [8] * 4
    for f in range(4):
        held = [slot for slot, fold in folds.items() if fold == f]
        assert min(held) < 16 < max(held)


def test_matched_ranks_use_amplitude_and_phase_and_exclude_unobserved_sites():
    sites = fields.BASE + 8 * exporter.LAYOUT + fields.AXES[0]
    p = np.zeros((2, len(fields.DATA)), dtype=complex)
    p[0, sites[:5]] = [3.0, -6.0, 50j, 6.0, 999.0]
    mask = np.arange(64) < 4
    ranks = exporter.matched_ranks(p, mask)
    np.testing.assert_array_equal(ranks[:5], [3, 1, 4, 1, 0])


def test_phase_selection_honors_preamble_aperture_and_reports_partial_bits(monkeypatch):
    measured_modes = []

    def products(iq, start, cfo, arc, *, mode):
        measured_modes.append(mode)
        return np.ones((2, len(fields.DATA)), dtype=complex)

    mask = np.zeros(len(fields.DATA), dtype=bool)
    mask[fields.BASE + 8 * exporter.LAYOUT + fields.AXES[0][:3]] = True
    reader = SimpleNamespace(
        samples=np.zeros(60_000),
        rails=np.array([], dtype=int),
        arc=SimpleNamespace(covered=lambda sites, cfo: mask),
    )
    monkeypatch.setattr(exporter.channel_reference, "products", products)
    events = [(0, dict(sample_index=5, cfo_hz=0, sync=(0.5, 0.5)))]
    rows, _, _ = exporter.extract(reader, events, 60_000_000, phase_estimator="sss-17")
    assert measured_modes == ["sss-17"]
    assert rows[0]["x_bits_measured"] == 3
    assert rows[0]["raw_x_hex"] is None
    rows, _, _ = exporter.extract(reader, events, 60_000_000, phase_estimator="joint-129")
    assert measured_modes == ["sss-17"]
    assert rows[0]["x_bits_measured"] == 0
    assert rows[0]["stack_eligible"] is False
    with pytest.raises(ValueError, match="phase estimator"):
        exporter.extract(reader, events, 60_000_000, phase_estimator="invalid")
