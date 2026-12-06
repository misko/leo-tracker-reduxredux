from types import SimpleNamespace

import numpy as np
import pytest

from leo.scanner import adaptive_id_evidence as analysis


def test_random_split_and_controls_use_identical_frames(monkeypatch):
    iq = np.zeros((240_000, 2), dtype="<i2")
    epochs = np.arange(18) * 13_333 + 222
    seen = np.ones(len(epochs), bool)
    seen[3] = False
    received = {}

    def extract(raw, times, offsets, sss, phase_null=False):
        values = times[:, None] + int(phase_null)
        return values, values + 2, times

    def fit(target, quality, wrong, displaced, null):
        order = np.random.default_rng(analysis.SPLIT_SEED).permutation(len(epochs))
        np.testing.assert_array_equal(target[:, 0], epochs[order])
        np.testing.assert_array_equal(quality, target[:, 0])
        np.testing.assert_array_equal(wrong, target + 2)
        np.testing.assert_array_equal(displaced, target + 3200)
        np.testing.assert_array_equal(null, target + 1)
        received["called"] = True
        return {
            "decision": {
                "number": None,
                "qualified_controls": ["shift_+1"],
                "reasons": ["a freely fitted control qualifies"],
                "primary_fits": {},
            }
        }

    pool = SimpleNamespace(
        timing_track=lambda *_: (epochs, np.zeros(len(epochs)), seen, {}),
        extract=extract,
    )
    reader = SimpleNamespace(acquire=lambda *_: [None] * 18, pool=pool, full_fit=fit)
    monkeypatch.setattr(analysis, "load_reader", lambda: (reader, None))
    result = analysis.decode_id(iq)
    assert received["called"] and result["qualified_controls"] == ["shift_+1"]
    assert result["status"] == "abstain" and result["number_low15"] is None
    assert result["random_split_sizes"] == [9, 9]
    assert result["measured_starts"] == [
        {"epoch": i, "sample_offset": float(epoch)} for i, epoch in enumerate(epochs) if i != 3
    ]


def test_short_id_visit_abstains_without_loading_station_decoder(monkeypatch):
    monkeypatch.setattr(analysis, "load_reader", lambda: pytest.fail("unexpected load"))
    result = analysis.decode_id(np.zeros((90_000, 2), dtype="<i2"))
    assert result["status"] == "abstain" and result["epochs"] == 0


def test_short_lock_can_supply_sync_evidence_without_id_fit(monkeypatch):
    epochs = np.arange(12) * 13_333 + 1000
    reader = SimpleNamespace(
        acquire=lambda *_: [None] * 12,
        pool=SimpleNamespace(
            timing_track=lambda *_: (epochs, np.zeros(12), np.ones(12, bool), {"track_seeds": 12})
        ),
    )
    monkeypatch.setattr(analysis, "load_reader", lambda: (reader, None))
    row = analysis.analyze_id_leg(
        np.zeros((200_000, 2), "<i2"), channel=2, actual_if_hz=1_308_476_562
    )
    assert row["measured_epochs"] == 12 and row["activity_state"] == "sync_only"
    assert row["training_label"] is None


@pytest.mark.parametrize(
    ("status", "measured", "state", "label"),
    [
        ("conditional_low15", 8, "id_confirmed_active", 1),
        ("conditional_low15", 7, "unknown", None),
        ("abstain", 8, "sync_only", None),
        ("abstain", 7, "unknown", None),
    ],
)
def test_timing_anchors_and_identity_adjudicate_independently(
    monkeypatch, status, measured, state, label
):
    candidate = 0 if status == "conditional_low15" else None
    fit = dict(
        status=status,
        measured_epochs=measured,
        epochs=24,
        timing={"track_seeds": 12},
        qualified_controls=[],
        number_low15=candidate,
        id_mask=0x7FFF if candidate is not None else 0,
    )
    monkeypatch.setattr(analysis, "decode_id", lambda _: fit)
    result = analysis.analyze_id_leg(np.ones((40, 2), "<i2"), channel=2, actual_if_hz=1_308_476_562)
    assert result["activity_state"] == state and result["training_label"] == label
    assert result["number_low15"] == (0 if label else None)


def test_invalid_or_broken_reader_cannot_supply_label(monkeypatch):
    iq = np.zeros((400, 2), dtype="<i2")
    good = dict(channel=2, actual_if_hz=1_308_476_562)

    def broken(*_):
        raise OSError("missing deployed asset")

    monkeypatch.setattr(analysis, "decode_id", broken)
    for samples, args, expected in [
        (iq, good, "error"),
        (iq, good | {"quality_flags": ["adc12_clipping"]}, "invalid"),
        (iq, good | {"actual_if_hz": 100}, "invalid"),
        (iq, good | {"channel": 42}, "invalid"),
        (iq[:, 0], good, "invalid"),
    ]:
        row = analysis.analyze_id_leg(samples, **args)
        assert row["activity_state"] == expected and row["training_label"] is None
