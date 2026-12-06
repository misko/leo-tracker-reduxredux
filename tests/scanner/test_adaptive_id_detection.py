import ctypes

import numpy as np
import pytest

from leo.scanner import adaptive_id_detection as detection


def test_native_probe_layout_and_margin(monkeypatch):
    chunk = detection.PROBE_SAMPLES
    data = np.arange((2 * chunk + 13) * 2, dtype="<i2").reshape(-1, 2)
    calls = []

    class Receiver:
        two_carrier_create = staticmethod(lambda _: 99)

        def two_carrier_detect(self, ctx, address, lane, lo, hi, peaks):
            assert ctx == 99 and lane == 0
            assert (lo, hi) == (-799_998, 800_002)
            start = len(calls) * chunk
            actual = np.ctypeslib.as_array((ctypes.c_int16 * (4 * chunk)).from_address(address))
            actual = actual.reshape(chunk, 2, 2)
            np.testing.assert_array_equal(actual[:, 0, :], data[start : start + chunk])
            assert not actual[:, 1, :].any()
            calls.append("probe")
            if len(calls) == 1:
                return 0
            peaks[0].hz, peaks[0].margin = -12000.0, 0.08
            return 1

        def two_carrier_free(self, ctx):
            assert ctx == 99
            calls.append("closed")

    monkeypatch.setattr(detection, "_load", lambda edge: (Receiver(), np.array([1])))
    row = detection.detect_edge(data, channel=2, edge="lower", actual_if_hz=1_209_687_498)
    assert calls == ["probe", "probe", "closed"]
    assert row["detected"] and row["probes"] == 2 and row["leftover_samples"] == 13
    assert row["hits"][0]["probe"] == 1 and row["hits"][0]["tracking_cfo_hz"] == -12000
    assert row["power_dbfs_ci16"] == pytest.approx(10 * np.log10(np.mean((data / 32768) ** 2)))


def test_no_probe_vs_invalid_tuning_or_geometry():
    raw = np.zeros((300, 2), dtype="<i2")
    row = detection.detect_edge(raw, channel=5, edge="lower", actual_if_hz=1_109_687_500)
    assert row["status"] == "insufficient_samples" and not row["detected"]
    assert row["power_dbfs_ci16"] is None
    with pytest.raises(ValueError, match="bandwidth"):
        detection.detect_edge(raw, channel=5, edge="lower", actual_if_hz=1_209_687_500)
    with pytest.raises(ValueError, match="CI16"):
        detection.detect_edge(raw.ravel(), channel=5, edge="lower", actual_if_hz=1_109_687_500)
