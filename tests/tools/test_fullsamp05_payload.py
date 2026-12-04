import json

import numpy as np
import pytest

from tools.rooftop_burst_replay import fullsamp05_payload as payload
from tools.rooftop_burst_replay import fullsamp05_windows as windows


def inputs():
    n = 8
    slots = np.arange(n)
    soft = np.zeros((n, 2, 4, 192))
    # The trained X63 sign is one. At D24 frame zero abstains and frame one reads it.
    soft[1, :, 0, 63] = -1
    soft[:, :, 0, 128] = 1
    pregate = dict(
        native_slot=slots,
        native_folds=np.tile(slots % 4, (3, 1)),
        trajectory={"X": np.tile(np.r_[np.zeros(63), -1], (n, 1))},
    )
    z04 = {"constant_sign_candidates": dict(zero_indices=[0], one_indices=[])}
    base = np.zeros((n, 3), "u8")
    base[1, 0] = np.uint64(1 << 63)
    base[:, 2] = 1
    ones = base.copy()
    ones[:, 2] = 0
    address = dict(
        frames=[
            dict(
                slot=i,
                counter8=8 * i,
                fold=i % 4,
                banks=[dict(held_parity=1, directory_bytes=40, witnessed=True)],
            )
            for i in (0, 1, 2)
        ]
    )
    shifted = np.ones((2, 4, 192))
    shifted[:, 0, 63] = -1
    covered = np.ones(192, bool)
    partial = covered.copy()
    partial[64] = False
    moved = {(0, 40): (shifted, covered), (1, 40): (-shifted, covered), (2, 40): (shifted, partial)}
    return [
        pregate,
        slots,
        slots * 8,
        soft,
        slots / 10,
        slots % 4,
        np.zeros((n, 4, 48), "i1"),
        base,
        ones,
        z04,
        address,
        moved,
    ]


def test_held_bank_add_only_partial_axis_and_fold_provenance():
    args = inputs()
    report = payload.score(*args)
    json.dumps(report, allow_nan=False)
    assert report["fill_slots"] == [0]
    assert report["counts"]["X"] == dict(
        baseline=1,
        added=1,
        shadow_added=2,
        conflicts=0,
        shadow_conflicts=0,
        lost_if_replaced=1,
        new_clock_sites=0,
        added_repeated_folds_sites=0,
    )
    assert report["counts"]["Z"]["baseline"] == 8
    assert report["counts"]["Z"]["added"] == 0
    for i in (0, 1, 2):
        assert report["frames"][i]["model_folds"]["native"] == [i % 4] * 3
        gate = report["frames"][i]["pre_rf"]["trajectory"]["X"]
        assert gate == ["8000000000000000"] * 2
    partial = report["frames"][2]["candidates"][0]["axes"]
    assert partial["X"]["shadow_added_ones"] == gate[1]
    assert [c["extra_blank_on_held_bank"] for c in partial["X"]["shadow_by_placement"]] == [
        gate[1],
        *["0000000000000000"] * 3,
    ]
    assert "shadow_by_placement" not in partial["Y"]
    assert "shadow_by_placement" not in report["frames"][0]["candidates"][0]["axes"]["X"]
    control = report["frames"][0]["candidates"][0]["axes"]["X"]["alternate_by_placement"]
    assert control[0]["mask"] == gate[0] and all(int(c["mask"], 16) == 0 for c in control[1:])
    # A D24 read on a frame outside the model aperture prevents a false first-in-clock.
    args[3][1, :, 0, 63] = 0
    args[7][1, 0] = args[8][1, 0] = 0
    extra = np.array([[1 << 63, 0, 0]], dtype="u8")
    assert payload.score(*args)["counts"]["X"]["new_clock_sites"] == 1
    with_extra = payload.score(*args, all_base_mask=np.vstack((args[7], extra)))
    assert with_extra["counts"]["X"]["new_clock_sites"] == 0
    assert with_extra["counts"]["X"]["baseline"] == 1


def test_simultaneous_nominations_protect_each_bank_and_audit_fails_closed():
    args = inputs()
    args[10]["frames"][0]["banks"].append(dict(held_parity=0, directory_bytes=32, witnessed=True))
    args[11][0, 32] = args[11][0, 40]
    report = payload.score(*args)
    assert report["counts"]["X"]["added"] == 0
    assert report["conflicting_address_slots"] == [0]
    assert int(report["frames"][0]["candidates"][0]["axes"]["X"]["hypothetical_added_mask"], 16)
    args[10]["frames"][0]["banks"][1]["held_parity"] = 1
    with pytest.raises(ValueError, match="duplicated witnessed"):
        payload.score(*args)
    args[7][0, 0] = 3
    with pytest.raises(ValueError, match="released signed"):
        payload.score(*args)
    args = inputs()
    args[10]["frames"][0]["counter8"] += 8
    with pytest.raises(ValueError, match="frame identity"):
        payload.score(*args)


def test_shifted_z_signs_are_audited_without_credit():
    args = inputs()
    args[9]["constant_sign_candidates"]["zero_indices"].append(1)
    report = payload.score(*args)
    z = report["frames"][0]["candidates"][0]["axes"]["Z"]
    assert int(z["hypothetical_added_mask"], 16) == 2 and int(z["added_mask"], 16) == 0
    assert report["counts"]["Z"]["added"] == report["counts"]["Z"]["shadow_added"] == 0


def test_partial_x_does_not_open_a_shadow_gate_for_y():
    args = inputs()
    args[0]["trajectory"]["Y"] = -args[0]["trajectory"]["X"]
    shifted, covered = args[11][2, 40]
    covered[0], covered[64] = False, True
    shifted[:, 0, 127] = 1
    row = payload.score(*args)["frames"][2]["candidates"][0]["axes"]["Y"]
    assert int(row["permitted_zero"], 16) == 1 << 63
    assert row["guard"] == "ffffffffffffffff"
    assert int(row["shadow_added_mask"], 16) == int(row["added_mask"], 16) == 0


def test_held_window_observations_match_independent_single_fold_replays():
    rng = np.random.default_rng(439)
    n = 160
    times = np.arange(n) / n
    folds = rng.permutation(np.arange(n) % 4)
    soft = rng.normal(0, 0.18, (n, 2, 4, 192))
    soft[:, :, 0, 63] += 1.2
    moved = soft.copy()
    moved[::2, :, 0, 63] = -1
    assert not np.array_equal(
        windows.proposals(moved, times, folds)[0], windows.proposals(soft, times, folds)[0]
    )
    actual = windows.proposals(soft, times, folds, held_soft=moved)
    for f in range(4):
        held = folds == f
        single = soft.copy()
        single[held] = moved[held]
        expected = windows.proposals(single, times, folds)
        for a, b in zip(actual, expected, strict=True):
            np.testing.assert_array_equal(a[held], b[held])


def test_extension_recomputes_opposite_axis_held_quality_without_refitting(monkeypatch):
    args = inputs()
    n = len(args[1])
    cal = dict(
        states=object(),
        base_times=[],
        base_folds=[],
        base_joint=[],
        centered=np.arange(n),
        folds=np.tile(np.arange(n) % 4, (3, 1)),
        rule=np.zeros((2, 6, 64), bool),
        eligible=np.ones((2, n, 64), bool),
    )
    cal["rule"][0, 5, 63] = True
    args[0].update(
        expanded_calibration=cal,
        new_slot=np.arange(3),
        expanded_slot=np.arange(n),
        expanded_vote=np.ones((2, n, 64), "i1"),
        expanded_signs=np.zeros((2, n, 64), "i1"),
    )
    args[0]["trajectory"] = {}
    args[7][:, 0] = args[8][:, 0] = 0
    monkeypatch.setattr(
        payload.confidence,
        "disjoint_quality",
        lambda states, bt, bf, bj, t, fold, joint: np.array(
            [[np.sign(joint[0, 1, 0])], [0]], dtype="i1"
        ),
    )
    args[11][0, 40][0][:, 0, 63] = 1
    report = payload.score(*args)
    assert report["counts"]["X"]["added"] == 1
    assert report["fill_slots"] == [0]
