import numpy as np

from tools.rooftop_burst_replay.profile_coordinates import bit_mask, repeatability


def test_held_z_candidates_require_both_readouts_and_beat_displaced_controls():
    slots = np.arange(90)
    short = np.zeros((len(slots), 4, 64))
    joint = np.zeros_like(short)
    for values in (short, joint):
        values[:, 0, 63] = 1
        values[:, 0, 61] = -1
        values[:, 0, 60] = 1
        values[:, 1, 60] = 1
    short[:, 0, 59] = -1
    joint[:, 0, 59] = 1
    short[:, 0, 58] = 1
    joint[:, 0, 58] = np.nan
    result = repeatability(short, joint, slots, "roof", 1)
    assert result["zero_indices"] == [63]
    assert result["one_indices"] == [61]
    assert result["supported_count"] == 2
    assert bit_mask(np.isin(np.arange(64), (63, 0))) == "8000000000000001"


def test_no_z_evidence_on_empty_clock():
    no_frames = np.empty((0, 4, 64))
    result = repeatability(no_frames, no_frames, np.array([], dtype=int), "roof", 1)
    assert result["supported_count"] == 0


def test_frozen_folds_must_each_have_held_evidence_for_a_z_sign():
    slots = np.arange(40)
    measurements = np.zeros((len(slots), 4, 1))
    measurements[:, 0, 0] = 1
    assert repeatability(measurements, measurements, slots, "roof", 1)["zero_indices"] == [0]
    # A subset of an externally assigned slot grid can leave a fold empty.
    labels = np.broadcast_to(slots % 3, (3, len(slots)))
    measured = repeatability(measurements, measurements, slots, "roof", 1, fold_labels=labels)
    assert measured["supported_count"] == 0
