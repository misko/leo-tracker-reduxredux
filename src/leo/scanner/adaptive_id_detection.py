"""Run the station's published ALGO08 edge-pilot receiver on a single RX dwell."""

import ctypes
import hashlib
import math
from functools import lru_cache
from pathlib import Path

import numpy as np

from leo.acquisition.adaptive_id import WIDTH, frequencies

ASSETS = Path("/opt/leo-algo08/current/assets")
PINS = {
    "cancellation-factors.so": "f37673f081cd0e8278695d72a51127219c0a6345c93ff43bac898348565fd809",
    "lower.f32": "1b98937cbd87fd5f27b82e4d535512ca5ee12b33a64a6bae90e07ec041368adb",
    "upper.f32": "eef7b89526adb80fc64cd0be61f35b7cc5edceb3eb293d72066378e751b4467c",
}
PROBE_SAMPLES = 200_000


class _Peak(ctypes.Structure):
    # C ABI from two_carrier_receiver.h in the published receiver.
    _fields_ = [(key, ctypes.c_double) for key in ("epoch", "hz", "margin")] + [
        ("rank", ctypes.c_int),
        ("confirmation", ctypes.c_int),
    ]


@lru_cache(maxsize=2)
def _load(edge):
    directory = ASSETS.resolve(strict=True)
    for name in ("cancellation-factors.so", f"{edge}.f32"):
        path = directory / name
        with path.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != PINS[name]:
                raise ValueError(f"unexpected edge receiver asset: {path}")
    template = np.fromfile(directory / f"{edge}.f32", dtype="<f4")
    library = ctypes.CDLL(str(directory / "cancellation-factors.so"))
    library.two_carrier_create.argtypes = [ctypes.c_void_p]
    library.two_carrier_create.restype = ctypes.c_void_p
    library.two_carrier_free.argtypes = [ctypes.c_void_p]
    library.two_carrier_free.restype = None
    library.two_carrier_detect.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_double,
        ctypes.c_double,
        ctypes.POINTER(_Peak),
    ]
    library.two_carrier_detect.restype = ctypes.c_int
    return library, template


def detect_edge(iq, *, channel: int, edge: str, actual_if_hz: int):
    """Score all full 20 ms probes from 10 MS/s RX0 CI16. A hit is a pilot candidate."""
    samples = np.asarray(iq)
    if samples.dtype != np.dtype("<i2") or samples.ndim != 2 or samples.shape[1] != 2:
        raise ValueError("expected single-lane little-endian CI16 with shape (samples, 2)")
    nominal_if = frequencies("1-4" if channel <= 4 else "5-8", edge)[channel]["edge"]
    center = nominal_if - actual_if_hz
    # Eight tones spaced at 234375 Hz, and the receiver searches ±800 kHz.
    if abs(center) + 3.5 * 234_375 + 800_000 > WIDTH / 2:
        raise ValueError("edge pilot search extends outside the recorded analog bandwidth")
    probes, leftover = divmod(len(samples), PROBE_SAMPLES)
    hits = []
    if probes:
        library, template = _load(edge)
        context = library.two_carrier_create(template.ctypes.data)
        if not context:
            raise MemoryError("edge receiver initialization failed")
        # The native ABI uses an interleaved two-lane stride and reads only the selected lane.
        stereo = np.zeros((PROBE_SAMPLES, 2, 2), dtype="<i2")
        try:
            for probe in range(probes):
                start = probe * PROBE_SAMPLES
                stereo[:, 0, :] = samples[start : start + PROBE_SAMPLES]
                peaks = (_Peak * 2)()
                count = library.two_carrier_detect(
                    context, stereo.ctypes.data, 0, center - 800_000, center + 800_000, peaks
                )
                if not 0 <= count <= 2:
                    raise RuntimeError("edge receiver rejected the input probe")
                for peak in peaks[:count]:
                    hits.append(
                        dict(
                            probe=probe,
                            epoch_sample_in_frame=peak.epoch,
                            tracking_cfo_hz=peak.hz,
                            fractional_margin=peak.margin,
                        )
                    )
        finally:
            library.two_carrier_free(context)
    # Match short_window.classify_window's archived CI16 per-component scale.
    energy = int(np.einsum("ij,ij->", samples, samples, dtype=np.int64))
    power = 10 * math.log10(energy / (samples.size * 32768**2)) if energy else None
    return dict(
        detector="algo08-cancellation-rx0",
        receiver_sha256=PINS["cancellation-factors.so"],
        probe_samples=PROBE_SAMPLES,
        probes=probes,
        leftover_samples=leftover,
        hits=hits,
        power_dbfs_ci16=power,
        detected=bool(hits),
        status="detected" if hits else ("no_detection" if probes else "insufficient_samples"),
    )
