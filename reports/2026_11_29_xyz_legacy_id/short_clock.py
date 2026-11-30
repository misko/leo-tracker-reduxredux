"""Short-dwell diagnostic with the legacy ID receiver, using only archived IQ."""

import argparse
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [
    str(HERE.parent / d)
    for d in ("2026_11_27_xyz_anchor", "2026_11_29_wide_xyz_layout_probe", "2026_11_27_xyz_wide")
]
import id_anchor as old  # noqa: E402
from layout_probe import bound_input  # noqa: E402
from marker_replay import downconvert  # noqa: E402

CAMPAIGN = Path("/srv/bulk/leo/research/20261129-xyz-ch2-marker-tail")
GOOD = Path("/srv/bulk/leo/research/20261128-manual-ten-highxyz/10a/0071-ch2-id.ci16")
GOOD_SHA = "d94924a1b1876e764de32894cb3a706aac9c6bb13087ee451d18292dc83eec08"
STRONG = GOOD.parents[1] / "10b/0203-ch2-id.ci16"
STRONG_SHA = "d3e3a4ece180e9b82751f3fd9a9fefa91b61906d9cd4631d3d5a3f9ce2848fc8"
WINDOW = 500_000
LEVELS = (-6, 0, 6, 12)


def fit(raw, times, cfo):
    result = old.frame_report(raw, times, cfo)
    return result["decision"]


def blind_short(raw, *, with_evidence=False):
    """Change only the required count of 12-period profiles to three."""
    _, native, banks = old.prepare()
    profiles = old.dr.chunk_profiles(raw, 0, len(raw), banks)
    if len(profiles) != 3:
        raise ValueError("this diagnostic requires a 50 ms slice on the 10 MS/s grid")
    hits, null = old.dr.detections(profiles, 8475)
    rows = []
    for phase, slope, score in hits:
        period = old.PERIOD * (1 + old.dr.SLOPES[slope])
        times = (phase + 0.5) * old.dr.PHASE_STEP + np.arange(
            len(profiles) * old.dr.CHUNK_FRAMES
        ) * period
        times = times[(times > 100) & (times < len(raw) - 3500)]
        times, cfo, sync = old.dr.refine_sync(raw, times, native)
        evidence = old.frame_report(raw, times, cfo)
        rows.append(
            dict(
                epochs=len(times),
                fold_score=score,
                cfo_hz=float(cfo[0]),
                mean_sync=sync,
                **evidence["decision"],
                **(
                    {
                        "full_report": evidence,
                        "first_frame_sample": float(times[0]),
                        "last_frame_sample": float(times[-1]),
                    }
                    if with_evidence
                    else {}
                ),
            )
        )
    return dict(profiles=len(profiles), null_max_z=null, tracks=rows)


def mix(good, background, ratio_db):
    """Set total recorded power ratio in the digital 8 MHz ID band."""
    good_power = np.mean(np.sum(np.square(good, dtype=np.float64), axis=1))
    background_power = np.mean(np.sum(np.square(background, dtype=np.float64), axis=1))
    if good.shape != background.shape or min(good_power, background_power) <= 0:
        raise ValueError("need two equally long nonzero recordings")
    scale = np.sqrt(10 ** (ratio_db / 10) * background_power / good_power)
    return np.asarray(background + np.float32(scale) * good, dtype=np.float32)


def load_burst(path):
    d = json.loads(path.read_bytes())
    native = bound_input(d)
    center = d["capture_center_hz"]
    shift = old.ID_CENTERS[2] - center
    lo, hi = d["usable_offsets_hz"]
    if not lo <= shift - old.rs.WIDTH / 2 < shift + old.rs.WIDTH / 2 <= hi:
        raise ValueError("8 MHz ID band outside measured edge model")
    iq = downconvert(native, d["sample_rate_hz"], shift, old.rs.WIDTH)
    pairs = np.column_stack([iq.real, iq.imag])
    if len(pairs) != WINDOW:
        raise ValueError("expected one 50 ms burst")
    return pairs, dict(
        burst=path.parent.name,
        wide_starts=d["sync_pairs"],
        wide_sha256=d["source"]["iq_window_sha256"],
    )


def one_burst(path):
    data, meta = load_burst(path)
    return {**meta, **blind_short(data)}


def run(workers, selected=False):
    paths = sorted(CAMPAIGN.glob("analysis/burst-*/sync.json"))
    if len(paths) != 48 or workers < 1:
        raise ValueError("expected 48 bursts and at least one worker")
    if selected:
        bursts = [dict(wide_starts=json.loads(p.read_bytes())["sync_pairs"]) for p in paths]
        source, expected = STRONG, STRONG_SHA
    else:
        with ThreadPoolExecutor(workers) as pool:
            bursts = list(pool.map(one_burst, paths))
        source, expected = GOOD, GOOD_SHA
    content = source.read_bytes()
    if hashlib.sha256(content).hexdigest() != expected:
        raise ValueError("wrong positive capture")
    good = np.frombuffer(content, "<i2").reshape(-1, 2).astype("float32")
    full = old.blind_lane(good, 0, 0)
    tracks = [tr for tr in full["tracks"] if tr["decision"]["number"] is not None]
    if len(tracks) != 1:
        raise ValueError("native positive did not reproduce uniquely")
    t = tracks[0]
    grid = np.linspace(t["first_frame_sample"], t["last_frame_sample"], t["frames"])
    backgrounds = {}
    for key, criterion in (
        ("quiet", lambda count: count == 0),
        ("active", lambda count: count >= 24),
    ):
        i = next(i for i, b in enumerate(bursts) if criterion(b["wide_starts"]))
        backgrounds[key] = load_burst(paths[i])

    def replay(task):
        i, key, level = task
        lo = WINDOW * i
        data = good[lo : lo + WINDOW]
        if key is not None:
            data = mix(data, backgrounds[key][0], level)
        times = grid[(grid > lo + 100) & (grid < lo + WINDOW - 3500)] - lo
        clock_fit = fit(data, times, np.full(len(times), t["cfo_hz"]))
        return dict(
            quarter=i,
            background=key,
            ratio_db=level,
            blind=blind_short(data),
            supplied_clock=dict(epochs=len(times), **clock_fit),
        )

    cases = [(i, None, None) for i in range(4)]
    cases += [(i, k, db) for k in backgrounds for db in LEVELS for i in range(4)]
    with ThreadPoolExecutor(workers) as pool:
        replays = list(pool.map(replay, cases))
    return dict(
        good_sha256=expected,
        good_path=str(source),
        good_full_low15=t["decision"]["number"],
        good_full_frames=t["frames"],
        backgrounds={k: v[1] for k, v in backgrounds.items()},
        **({} if selected else {"cohort": bursts}),
        positive_replays=replays,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument(
        "--short-positive",
        action="store_true",
        help="Use the separate known 50 ms positive control",
    )
    a = p.parse_args()
    result = run(a.workers, a.short_positive)
    with a.output.open("x") as f:
        json.dump(result, f, indent=2, allow_nan=False)
        f.write("\n")
