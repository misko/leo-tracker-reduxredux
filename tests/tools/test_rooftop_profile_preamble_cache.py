import numpy as np

from tools.rooftop_burst_replay import sync


def test_shared_iq_blocks_preserve_each_views_independent_acquisition(monkeypatch):
    rng = np.random.default_rng(7103)
    block = 16_000
    iq = (rng.normal(size=8 * block) + 1j * rng.normal(size=8 * block)).astype("complex64")
    center = 1_328_046_872
    origin = 7_180_000_000_000
    module = sync.preambles.__globals__
    wide = module["wide"]
    monkeypatch.setattr(wide, "DEFAULT_CFO_HZ", 0)
    arc = sync.marker_aperture(center, channel=2)
    pss, sss = wide.sync_templates(wide.axis_model("X")[1], arc.center_bin, arc.width)
    for at in (block // 2, 4 * block - 144, 6 * block + 170):
        for lag, ref in ((0, pss), (wide.SLOT, sss)):
            iq[at + lag : at + lag + len(ref)] += 200 * ref
    native_acquire = wide.acquisition
    calls = []

    def counted(samples, *args, **kwargs):
        calls.append(len(samples))
        return native_acquire(samples, *args, **kwargs)

    monkeypatch.setattr(wide, "acquisition", counted)

    def replay(cache):
        views = []
        for lo, hi in ((0, 8), (0, 4), (4, 8)):
            diag = {arm: dict(best_coarse=None, coarse_peaks=0) for arm in ("target", "wrong_lag")}
            result = sync.preambles(
                iq[lo * block : hi * block],
                center,
                block=block,
                diagnostics=diag,
                channel=2,
                block_cache=cache,
                origin=origin + lo * block,
            )
            views.append((result, diag))
        return views

    expected = replay(None)
    assert len(calls) == 16
    calls.clear()
    assert replay({}) == expected
    assert len(calls) == 10
    assert all(view[0][0] for view in expected)
    assert expected[0][1]["target"]["coarse_peaks"] >= 3
