import numpy as np

from tools.rooftop_burst_replay import fullsamp04, motion_candidate, quadratic_timing, xy_motion


def test_calibration_is_sealed_and_fs03_triplets_use_their_held_rule():
    model = fullsamp04.calibration()
    assert (
        model["manifest_sha256"]
        == "23929f4365bd56009983f111e19c66708cbf00c0ec004834af0edb16391f632a"
    )
    group, fold = next(iter(model["triplet_folds"].items()))
    bits = np.arange(64, dtype=np.uint64)
    outside = np.asarray(model["prospective"], dtype=np.uint64)
    held = np.asarray(model["held_triplet_masks"][fold], dtype=np.uint64)
    for i in (1, 2, 3):
        np.testing.assert_array_equal(
            fullsamp04.rules(f"{group}-{i:02d}"), ((held[:, :, None] >> bits) & 1).astype(bool)
        )
    np.testing.assert_array_equal(
        fullsamp04.rules("future-01"), ((outside[:, :, None] >> bits) & 1).astype(bool)
    )


def test_added_masks_require_both_readers_and_never_replace_a_shared_read(monkeypatch):
    name, n = "window", 240
    slot = np.arange(n)
    time = (slot + 0.5) / n
    shared = slot % 2 == 0
    slots = slot[shared]
    folds = np.stack([xy_motion.frame_folds(name, 1, slots, s) for s in xy_motion.SEEDS])
    zero = np.zeros((n, 2, 4, 64))
    zero[:, :, 0, 63] = 1.0
    soft = zero.copy()
    soft[101, 0, 0, 63] = -1
    states = np.broadcast_to(np.array([6e6, 3000.0, -3.0]), (3, 4, 3)).tolist()
    native_mask = np.zeros((len(slots), 64), bool)
    native_mask[:, 0] = True
    masks = motion_candidate.masks_hex(native_mask)
    base = dict(
        fold_states=states,
        physical_supported_indices=[63],
        corroborated_mask_hex=masks,
        one_bits_hex=masks,
    )
    summary = dict(
        status="analyzed",
        all_geometry_folds_feasible=True,
        axes={a: dict(quality_passes=True) for a in "XY"},
    )
    fit = dict(
        status="analyzed",
        slot=slots.tolist(),
        time_s=time[shared].tolist(),
        folds=folds.tolist(),
        axes={a: base for a in "XY"},
    )
    ref = dict(
        axes={a: dict(primary_target_soft=zero[shared, i, 0].tolist()) for i, a in enumerate("XY")}
    )
    observations = dict(
        slot=slot,
        time_s=time,
        fields=dict(x=zero[:, 0], y=zero[:, 1], z=np.zeros((n, 4, 64))),
        fullsamp03_rows=[(None, None, ss) for ss in soft],
        short_z=np.zeros((n, 4, 64)),
    )
    monkeypatch.setattr(fullsamp04, "rules", lambda _: np.ones((2, 6, 64), bool))
    primary, ledger, metrics, direct = fullsamp04.extend(
        summary, fit, ref, observations, ~shared, name, 1
    )
    assert metrics["Y"]["added_readings"] > 0
    assert metrics["Y"]["added_readings"] == metrics["X"]["added_readings"] + 1
    for axis in "XY":
        words = ledger["axes"][axis]["corroborated_mask_hex"]
        assert [words[k] for k in slots] == masks
        assert primary["axes"][axis]["bit_frames"] == len(slots) + metrics[axis]["added_readings"]
    assert direct["axes"]["X"]["counts_by_placement_and_bit"][0][63] == n - 1
    assert direct["axes"]["X"]["counts_by_placement_and_bit"][1][63] == 0

    # The independently fitted 200 ms state is defined at 100 ms into the cut.
    # Its calibration and held predictions must use the same local time origin.
    short_time = time / 5
    disjoint_quality = fullsamp04.confidence.disjoint_quality

    def check_epoch(states, native_time, native_folds, native_joint, test_time, *args):
        np.testing.assert_allclose(native_time, short_time[shared] - 0.1)
        np.testing.assert_allclose(test_time, short_time - 0.1)
        return disjoint_quality(states, native_time, native_folds, native_joint, test_time, *args)

    monkeypatch.setattr(fullsamp04.confidence, "disjoint_quality", check_epoch)
    fullsamp04.extend(
        summary,
        dict(fit, time_s=short_time[shared]),
        ref,
        dict(observations, time_s=short_time),
        ~shared,
        name,
        1,
        midpoint_s=0.1,
    )


def test_quadratic_starts_preserve_original_and_veto_coincident_control(monkeypatch):
    source = dict(center_hz=1342343750, channel=2)
    baseline = np.array([5.0, np.nan, np.nan])
    quad = np.array([np.nan, 15.125, 25.375])
    track = dict(
        slots=[
            dict(
                slot=i,
                target=dict(sample_index=5 + 10 * i, accepted=i == 0),
                predicted_sample=5 + 10 * i,
            )
            for i in range(3)
        ]
    )

    def gates(*args, **kw):
        wrong = np.array([False, False, True])
        return dict(
            base_start=baseline,
            quad_start=quad,
            quad_wrong_lag=wrong,
            quad_time_342us=~np.ones(3, bool),
            quad_time_620us=~np.ones(3, bool),
            quad_predicted_eighths=np.array([40, 121, 203]),
            cfo=np.zeros(3),
        ), dict(quad_wrong_lag=1, quad_time_342us=0, quad_time_620us=0, quad_tested=3)

    monkeypatch.setattr(quadratic_timing, "gates", gates)
    monkeypatch.setattr(
        fullsamp04.sync,
        "measure",
        lambda iq, p, lag, temp, cfo, o: dict(
            accepted=True, sample_index=p / 8, cfo_hz=cfo, sync=[0.4, 0.5]
        ),
    )
    expanded, audit, added = fullsamp04.acquire(np.zeros(80), source, track)
    np.testing.assert_array_equal(added, [False, True, False])
    assert expanded["slots"][0] == track["slots"][0]
    assert not track["slots"][1]["target"]["accepted"]
    assert expanded["slots"][1]["target"]["sample_index"] == 15.125
    assert audit["accepted_starts"] == 2 and audit["rejected_control_coincidences"] == 1
