import json

import numpy as np
import pytest

from tools.rooftop_burst_replay import offset_witness


def native_rows(n=32):
    soft = np.zeros((n, 2, 4, 192))
    slots = np.arange(n)
    return soft, slots / 750, slots % 4, slots, 8_000_000 + 640_000 * slots


def test_opposite_bank_assignment_and_disjoint_marker_gate_with_controls():
    soft, time, folds, slots, counters = native_rows()
    # D40 markers are shifted +128 from D24, with X0 60 carriers after the marker origin.
    bits = offset_witness.markers.MARKERS
    sites = 128 - 60 + bits
    wanted = 1.0 - 2 * offset_witness.markers.KNOWN[bits]
    soft[:, :, 0, sites] = 10 * wanted
    soft[0, :, 1, :][:, sites] = 10 * wanted  # A matching displaced placement vetoes nomination.
    soft[1, 0, 0, sites[0]] *= -1  # Even held parity must abstain on a single reader disagreement.
    result = offset_witness.evaluate(
        soft, time, folds, slots, counters, forecast=np.zeros((len(folds), 4, 3, 64))
    )
    assert json.loads(json.dumps(result)) == result
    assert result["eligible_slots"] == slots.tolist()
    assert result["status"] == "scored" and result["scored_frames"] == len(folds)
    assert result["by_directory"]["40"]["nominated_parities"] == 62
    assert len(result["witnesses"]) == 61
    assert result["matching_by_placement"] == {
        "target": 61,
        "following": 0,
        "displaced_342us": 0,
        "displaced_620us": 0,
    }
    assert result["witnesses"][0] == dict(
        slot=1, counter8=counters[1], parity=1, directory_bytes=40, marker_signs=11
    )
    assert all(r["directory_bytes"] == 40 for r in result["witnesses"])


def test_unobservable_d20_and_duplicate_wrong_placement_have_no_witness():
    soft, *_ = native_rows(2)
    choices = np.array([[20, 20], [40, 40]], dtype="i1")
    bits = offset_witness.markers.MARKERS
    signs = 1.0 - 2 * offset_witness.markers.KNOWN[bits]
    soft[1, :, 0, :][:, 68 + bits] = signs
    soft[1, :, 2, :][:, 68 + bits] = signs
    count, agree, passed = offset_witness.held_markers(soft, choices)
    assert count.tolist() == [[0, 0], [12, 11]]
    assert not agree[0].any() and agree[1, :, (0, 2)].all()
    assert not passed.any()


@pytest.mark.parametrize("reason", ("short", "fold_imbalance", "incomplete_aperture"))
def test_ineligible_clock_abstains_without_motion_search(reason, monkeypatch):
    soft, time, folds, slots, counters = native_rows(23 if reason == "short" else 32)
    if reason == "fold_imbalance":
        folds[folds == 3] = 0
        folds[-2:] = 3
    if reason == "incomplete_aperture":
        soft[0, 0, 1, 191] = np.nan
    assert not offset_witness.can_score(soft, folds)

    def never_fit(*args):
        raise AssertionError("An ineligible clock cannot fit a layout model")

    monkeypatch.setattr(offset_witness.motion, "held_forecast", never_fit)
    result = offset_witness.evaluate(soft, time, folds, slots, counters)
    assert result["native_frames"] == len(folds) and result["scored_frames"] == 0
    assert result["eligible_slots"] == result["witnesses"] == []
    assert result["status"] == (
        "incomplete_nominal_aperture" if reason == "incomplete_aperture" else "insufficient_frames"
    )


def test_duplicate_slots_do_not_create_extra_witnesses():
    soft, time, folds, slots, counters = native_rows()
    slots[-1] = slots[0]
    with pytest.raises(ValueError, match="unique physical frame slots"):
        offset_witness.evaluate(soft, time, folds, slots, counters)
