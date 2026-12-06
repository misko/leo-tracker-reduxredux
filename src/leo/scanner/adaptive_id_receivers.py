"""Run the existing adaptiveID readers on simultaneous, separately identified receivers."""

import numpy as np

from leo.acquisition.ppu_quality import signed12_ci16_quality

DUAL_IQ_LAYOUT = "time-major-I0-Q0-I1-Q1-le-ci16"


def science_samples(payload, sample_count, receiver_ids):
    """Hardware counters and sample_count advance once per simultaneous sample time."""
    if sample_count <= 0 or len(payload) != sample_count * len(receiver_ids) * 4:
        raise ValueError("science length differs from per-receiver count and receiver layout")
    return np.frombuffer(payload, dtype="<i2").reshape(sample_count, len(receiver_ids), 2)


def dwell_quality(samples, receiver_ids):
    flags, counts = signed12_ci16_quality(samples)
    result = dict(counts, quality_flags=list(flags))
    if len(receiver_ids) > 1:
        result["receiver_quality_flags"] = {
            str(receiver): [
                flag
                for flag, key in (
                    ("adc12_clipping", "adc12_clipping_components"),
                    ("adc12_format_unqualified", "adc12_out_of_range_components"),
                )
                if counts[key][lane]
            ]
            for lane, receiver in enumerate(receiver_ids)
        }
    return result


def score_receivers(samples, receiver_ids, leg, role, reader, **settings):
    """Select one representative detector result and retain every physical lane's decision."""
    single = len(receiver_ids) == 1
    lanes = {}
    for index, receiver in enumerate(receiver_ids):
        flags = (
            leg.get("quality_flags", []) if single else leg["receiver_quality_flags"][str(receiver)]
        )
        kwargs = dict(settings, actual_if_hz=leg["actual_if_hz"])
        if role == "id":
            kwargs["quality_flags"] = flags
        try:
            evidence = reader(np.ascontiguousarray(samples[:, index, :]), **kwargs)
        except Exception as exc:
            if role == "id":
                evidence = dict(
                    status="error", activity_state="error", training_label=None, error=str(exc)
                )
            else:
                evidence = dict(
                    status="detector_error", detected=False, error=f"{type(exc).__name__}: {exc}"
                )
        if single:
            return evidence
        lanes[str(receiver)] = dict(
            evidence, receiver_id=receiver, quality_flags=flags, actual_if_hz=leg["actual_if_hz"]
        )
        if role == "edge" and evidence.get("detector") == "algo08-cancellation-rx0":
            lanes[str(receiver)]["detector"] = "algo08-cancellation-single-lane"
    if role == "edge":

        def strength(lane):
            usable = not lane["quality_flags"] and lane["status"] in {"detected", "no_detection"}
            return usable, lane.get("detected", False), len(lane.get("hits", ()))

        selected = max(lanes.values(), key=strength)
        return dict(selected, selected_receiver=selected["receiver_id"], receivers=lanes)

    ranks = {"id_confirmed_active": 3, "sync_only": 2, "unknown": 1}
    selected = max(
        lanes.values(),
        key=lambda v: (ranks.get(v["activity_state"], 0), v.get("measured_epochs", 0)),
    )
    words = sorted(
        {
            lane["number_low15"]
            for lane in lanes.values()
            if lane["activity_state"] == "id_confirmed_active" and lane.get("training_label") == 1
        }
    )
    result = dict(
        selected,
        selected_receiver=selected["receiver_id"],
        receivers=lanes,
        confirmed_ids_low15=words,
    )
    if len(words) > 1:
        result.update(
            status="receiver_conflict",
            number_low15=None,
            id_mask=0,
            activity_state="sync_only",
            training_label=None,
            reason="simultaneous receivers confirmed different low-15 IDs",
        )
    return result
