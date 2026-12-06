import json
from types import SimpleNamespace

import numpy as np

from leo.scanner import adaptive_id_evidence as evidence
from leo.scanner.adaptid01 import BITS, phase_metrics, supporting_evidence


def setup_carriers():
    bins = np.arange(33)
    carrier_table = np.zeros(512, int)
    carrier_table[416:449] = bins
    training = np.array([0, 2, 3, 5, 6, 8, 10])
    held = np.array([1, 4, 7, 9])
    signs = np.array([1, -1, -1, 1, -1, 1, 1, -1, -1, 1, -1])
    labels = (np.arange(32768)[:, None] >> BITS) & 1
    book = np.column_stack((np.broadcast_to(signs[training], (32768, 7)), 1 - 2 * labels))
    pool = SimpleNamespace(
        PHYSICAL_BINS=bins,
        nd=SimpleNamespace(DATA=carrier_table, pn15=lambda: np.zeros(32767, int)),
        TRAIN=training,
        HELD=held,
        MARKER_SIGNS=signs,
        signs_book=lambda: book.astype("float32"),
    )
    word = 1197
    data = np.zeros((40, 33), complex)
    data[:, 4:15] = signs
    data[:, 15:30] = 1 - 2 * ((word >> BITS) & 1)
    # A different phasor for every slot, all close to the same orientation.
    data *= np.exp(1j * np.linspace(0.3, 0.7, len(data)))[:, None]
    return pool, data


def run(pool, data, *, wrong=None):
    zero = np.zeros_like(data)
    n = len(data)
    control_fits = dict.fromkeys(
        ["shift_-2", "shift_-1", "shift_+1", "shift_+2", "wrong_slot", "wrong_time", "phase_null"],
        {},
    )
    result = supporting_evidence(
        pool,
        (data, zero if wrong is None else wrong, zero, zero),
        np.arange(n) * 10000 / 0.75,
        -5000 + np.arange(n) * 25,
        np.arange(n) % 3 != 0,
        np.full(n, 0.8),
        20261206,
        control_fits,
    )
    json.dumps(result, allow_nan=False)
    return result


def test_known_word_per_bit_orientation_markers_and_matched_denominators():
    pool, data = setup_carriers()
    got = run(pool, data)
    assert got["status"] == "scored"
    assert {r["train_word_low15"] for r in got["folds"]} == {1197}
    assert [r["slots"] for r in got["folds"]] == [10] * 4
    assert [r["bit"] for r in got["bits"]] == list(range(15))
    for method in ("same_frame", "shared_phase"):
        assert got["metrics"][method]["id"] == {"agree": 600, "total": 600}
        assert got["metrics"][method]["markers"] == {"agree": 160, "total": 160}
        assert got["metrics"][method]["measured_id"] == {"agree": 390, "total": 390}
        assert got["metrics"][method]["pooled_id"] == {"agree": 60, "total": 60}
        assert got["bits"][1][method]["ones"] == 0 and got["bits"][2][method]["ones"] == 40
        assert len(got["frames"][0][method + "_reserved_deg"]) == 4
    assert all(c["word_low15"] == 1197 and c["held_correct"] == 4 for c in got["coherent_checks"])
    assert len(got["controls"]) == 7
    assert got["frames"][2]["track_cfo_hz"] == -4950


def test_fold_phase_and_word_are_blind_to_holdout_and_reserved_signs():
    pool, data = setup_carriers()
    original = run(pool, data)
    held = np.array([r["fold"] == 2 for r in original["frames"]])
    changed = data.copy()
    changed[held, 4:15] *= 1j
    changed[held, 16] *= -1
    changed[:, 4 + pool.HELD] *= -1
    altered = run(pool, changed)
    assert original["folds"][2] == altered["folds"][2]
    selected = int(np.flatnonzero(held)[0])
    delta = (
        altered["frames"][selected]["shared_phase_deg"][1]
        - original["frames"][selected]["shared_phase_deg"][1]
    )
    assert abs(abs(delta) - 180) < 0.001
    assert altered["metrics"]["shared_phase"]["markers"]["agree"] < 160


def test_null_observations_and_passing_control_cannot_supply_candidate():
    pool, data = setup_carriers()
    null = run(pool, np.zeros_like(data))
    assert null["frames"][0]["same_frame_deg"] == [None] * 15
    assert null["folds"][0]["train_word_low15"] is None
    assert null["metrics"]["shared_phase"]["id"] == {"agree": 0, "total": 0}
    assert null["coherent_candidate_low15"] is None
    control = run(pool, data, wrong=data)
    assert "wrong_slot" in control["coherent_qualified_controls"]
    assert control["coherent_candidate_low15"] is None


def test_quadrature_tones_keep_phase_but_contribute_no_signed_votes():
    ids = np.ones((20, 15), complex)
    ids[:, 3] = 1j
    markers = np.ones((20, 4), complex)
    markers[:, 2] = -1j
    metrics, bits, aligned, _ = phase_metrics(
        np.ones(20, complex),
        ids,
        markers,
        np.ones(20, bool),
        np.arange(20) % 4,
        np.zeros((20, 15), bool),
        np.ones(20, bool),
    )
    np.testing.assert_array_equal(aligned[:, 3], 1j)
    assert bits[3]["total"] == bits[3]["folds_total"] == 0
    assert metrics["id"] == {"agree": 280, "total": 280}
    assert metrics["markers"] == {"agree": 60, "total": 60}


def test_replay_marks_quiet_and_invalid_separately():
    iq = np.zeros((20, 2), "<i2")
    for options, state in [({}, "unknown"), ({"quality_flags": ["clipping"]}, "invalid")]:
        row = evidence.analyze_adaptid01_leg(iq, channel=2, actual_if_hz=1308476562, **options)
        assert row["activity_state"] == state
        assert row["adaptid01"]["algorithm"] == "ADAPTID01"
        assert row["adaptid01"]["status"] == "unavailable"
        assert row["adaptid01"]["reason"]
        assert "bits" not in row["adaptid01"]


def test_diagnostic_failure_preserves_accepted_production_word(monkeypatch):
    times = np.arange(18) * 13_333 + 999
    seen = np.ones(18, bool)
    returns = {
        "fits": {},
        "decision": {"number": 0, "qualified_controls": [], "reasons": [], "primary_fits": {}},
    }
    pool = SimpleNamespace(
        timing_track=lambda *_: (times, times * 0, seen, {}),
        extract=lambda *args, **kwargs: (times[:, None], times[:, None], np.ones(18)),
    )
    reader = SimpleNamespace(acquire=lambda *_: list(times), pool=pool, full_fit=lambda *_: returns)
    monkeypatch.setattr(evidence, "load_reader", lambda: (reader, None))

    def broken(*args):
        raise RuntimeError("phase readout failed")

    monkeypatch.setattr(evidence, "supporting_evidence", broken)
    row = evidence.analyze_adaptid01_leg(
        np.zeros((240_000, 2), "<i2"), channel=2, actual_if_hz=1308476562
    )
    assert row["training_label"] == 1 and row["number_low15"] == 0
    assert row["adaptid01"] == {
        "algorithm": "ADAPTID01",
        "schema": "leo.adaptid01-dwell/v1",
        "status": "error",
        "reason": "RuntimeError: phase readout failed",
    }
