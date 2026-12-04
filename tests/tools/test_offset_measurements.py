import json
from types import SimpleNamespace

import numpy as np

from tools.rooftop_burst_replay import field_soft, offset_measurements, offset_witness


def test_audit_includes_rejected_and_control_signs_without_changing_witnesses():
    n = 32
    slots = np.arange(n)
    soft = np.zeros((n, 2, 4, 192))
    bits = offset_witness.markers.MARKERS
    sites = 68 + bits
    signs = 1.0 - 2.0 * offset_witness.markers.KNOWN[bits]
    soft[:, :, 0, sites] = 10 * signs
    soft[0, :, 1, :][:, sites] = 10 * signs
    soft[1, 0, 0, sites[0]] *= -1
    args = (soft, slots / 750, slots % 4, slots, 8 * slots)
    prediction = np.zeros((n, 4, 3, 64))
    default = offset_witness.evaluate(*args, forecast=prediction)
    audit = {}
    assert offset_witness.evaluate(*args, forecast=prediction, audit=audit) == default
    assert json.loads(json.dumps(audit, allow_nan=False)) == audit
    rejected, corrupt, clear = [r["banks"][0] for r in audit["frames"][:3]]
    assert rejected["candidate_bytes"] == 40 and rejected["directory_bytes"] == 24
    assert rejected["reason"] == "nomination_control_veto"
    assert rejected["marker_matched"] == [12, 12, 0, 0]
    assert corrupt["reason"] == "held_marker_mismatch"
    assert corrupt["marker_disagreed"][0] == 1
    assert clear["reason"] == "witnessed" and clear["witnessed"]
    assert clear["best_score"][0] > clear["runner_up_score"][0] >= clear["no_layout_score"][0]
    incomplete = {}
    soft[0, 0, 1, 0] = np.nan
    offset_witness.evaluate(*args, audit=incomplete)
    assert len(incomplete["frames"]) == n and incomplete["status"] == "incomplete_nominal_aperture"
    assert all(not row["banks"] for row in incomplete["frames"])


def test_raw_candidate_measurements_read_halo_and_use_destination_normalization(monkeypatch):
    n_tones = len(offset_measurements.fields.DATA)
    mask = np.ones(n_tones, bool)
    mask[field_soft.BASE + 8 * 32 + field_soft.X_OFFSETS[3]] = False
    arc = SimpleNamespace(covered=lambda data, cfo: mask)
    reader = SimpleNamespace(samples=None, arc=arc)
    rng = np.random.default_rng(343)
    products = rng.normal(size=(3, 2, n_tones)) + 1j * rng.normal(size=(3, 2, n_tones))
    monkeypatch.setattr(
        offset_measurements.channel_reference, "grids", lambda iq, start, cfo, arc: int(start - 80)
    )
    monkeypatch.setattr(
        offset_measurements.channel_reference,
        "masked_products",
        lambda grid, mask, mode: products[grid],
    )
    result = offset_measurements.read_frame(
        reader, {"sample_index": 80, "cfo_hz": -40}, [1, 2], [24, 32, 40]
    )
    for d, (values, guarded) in result.items():
        assert np.array_equal(guarded, mask[field_soft.BASE + 8 * d + offset_measurements.OFFSETS])
        assert np.array_equal(np.isfinite(values), np.broadcast_to(guarded, values.shape))
        assert np.array_equal(
            values,
            offset_measurements.decode_values(offset_measurements._encode(values)),
            equal_nan=True,
        )
    d24, d32, d40 = [result[d][0].reshape(2, 4, 3, 64) for d in (24, 32, 40)]
    # At D32, Y now lands exactly on nominal Z. Short Y uses phase only,
    # although its physical carriers now lie in a region normally weighted as Z.
    assert np.allclose(d32[0, :, 1], d24[0, :, 2])
    assert not np.allclose(d32[1, :, 1], d24[1, :, 2])
    assert np.allclose(d40[1, :, 0], d32[1, :, 1])
    assert np.isfinite(d40[:, :, 2]).all()


def test_deterministic_sampling_includes_all_witnesses_and_separate_comparisons():
    def bank(kind):
        return dict(
            witnessed=kind == "witnessed", reason=kind, best_bytes=[32] * 4, candidate_bytes=40
        )

    rows = [
        dict(slot=i, counter8=907361834501 + i, banks=[bank(kind)])
        for i, kind in enumerate(
            ["witnessed"] * 20
            + ["held_marker_mismatch"] * 25
            + ["target_prefers_other_layout"] * 30
        )
    ]
    slots, counts = offset_measurements.sample("rec", 3, rows)
    assert counts == dict(witnessed=20, rejected=25, ordinary=30)
    assert set(range(20)) <= slots and len(slots) == 28
    assert offset_measurements.sample("rec", 3, rows[::-1])[0] == slots
    assert offset_measurements.sample("different", 3, rows)[0] != slots
