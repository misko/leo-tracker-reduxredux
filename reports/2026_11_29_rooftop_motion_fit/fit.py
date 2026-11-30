"""Fit binary64 constant-velocity templates to the verified per-frame X soft signs."""

import argparse
import csv
import ctypes
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
from tools.export_rooftop_x_bits import (  # noqa: E402
    HALF_WIDTH,
    FractionalFields,
    bit_measurements,
    fields,
    frame_events,
    xyz,
)

ARMS = ("target", "wrong_symbol", "time_342us", "time_620us")
BITS = np.arange(37, 64)
DYNAMIC = np.arange(37, 43)
BOUND = 8_000_000
DX = 64
VELOCITIES = np.arange(-8000.0, 8001.0, 1000.0)
BINS = 160


def observations(ledger, table):
    doc = json.loads(ledger.read_bytes())
    _, events = frame_events(doc, 1)
    path = Path(doc["source"]["path"])
    pairs, source = fields.read_science(path)
    if source != doc["source"]:
        raise ValueError("ledger and rooftop IQ differ")
    iq = pairs[:, 0].astype("float32") + 1j * pairs[:, 1].astype("float32")
    reader = FractionalFields(iq, pairs, source, path)
    with table.open() as f:
        previously_measured = {int(row["frame_slot"]): row for row in csv.DictReader(f)}
    rate = source["sample_rate_hz"]
    starts = [e["sample_index"] for _, e in events]
    aperture = (int(fields.T.min()) - HALF_WIDTH, int(fields.T.max()) + HALF_WIDTH)
    plan = xyz.soft.window_plan(starts, len(iq), rate, aperture=aperture)
    clean = xyz.clean_apertures(plan, reader.rails)
    t, tracks = [], []
    for slot, event in events:
        start, cfo = event["sample_index"], event["cfo_hz"]
        old = previously_measured[slot]
        if (old["stack_eligible"] == "True") != (start in clean):
            raise ValueError("clipping or control eligibility differs from saved table")
        if start not in clean:
            continue
        _, shifts = plan[start]
        available = reader.arc.covered(fields.DATA, cfo)
        arms = []
        for shift in (0, *shifts):
            tones = fields.products(reader.samples, start + shift, cfo, reader.arc.center_bin)
            signed = bit_measurements(tones, available)
            arms.extend(signed if shift == 0 else signed[:1])
        exported = np.array(
            [
                float(old[f"x{j:02}_phase_score"]) * (1 - 2 * int(old[f"x{j:02}_bit"]))
                for j in range(64)
            ]
        )
        np.testing.assert_allclose(arms[0], exported, rtol=0, atol=1e-12)
        t.append(start / rate)
        tracks.append(arms)
    seconds = np.asarray(t)
    obs = np.asarray(tracks)
    if not np.isfinite(obs).all() or len(np.unique(seconds // 0.05)) != 4:
        raise ValueError("expected a complete measured X aperture and four physical quarters")
    return seconds - 0.1, (seconds / 0.05).astype(np.int32), obs


def signs(values, bits):
    words = np.ascontiguousarray(values, dtype="<f8").view("<u8")
    binary = (words[..., None] >> np.asarray(bits, dtype="<u8")) & 1
    return 1.0 - 2.0 * binary.astype(float)


def lookup(obs, selected=BITS):
    """Sum signed RF evidence eight bit positions at a time for the native grid search."""
    patterns = 1.0 - 2.0 * ((np.arange(256)[:, None] >> np.arange(8)) & 1)
    result = np.empty((len(obs), 4, 256, len(ARMS)))
    for i in range(4):
        low = 32 + 8 * i
        bits = np.arange(low, low + 8)
        mask = np.isin(bits, selected)
        result[:, i] = np.einsum("nbj,pj->npb", obs[:, :, bits[mask]], patterns[:, mask])
    return result


def compile_grid(directory):
    lib_path = Path(directory) / "grid.so"
    subprocess.run(
        [
            "c++",
            "-std=c++17",
            "-O3",
            "-ffp-contract=off",
            "-fopenmp",
            "-fPIC",
            "-shared",
            HERE / "grid.cc",
            "-o",
            lib_path,
        ],
        check=True,
    )
    lib = ctypes.CDLL(str(lib_path))
    integer = np.ctypeslib.ndpointer(dtype=np.int32, flags="C_CONTIGUOUS")
    double = np.ctypeslib.ndpointer(dtype=np.float64, flags="C_CONTIGUOUS")
    lib.scan.argtypes = [
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_double,
        ctypes.c_double,
        double,
        integer,
        double,
        double,
        integer,
        double,
        ctypes.c_int,
        double,
    ]
    lib.scan.restype = None
    return lib


def grid(lib, t, quarters, obs, xmin, dx, nx, velocities, bins, bits=BITS):
    if (
        obs.shape != (len(t), 4, 64)
        or quarters.shape != t.shape
        or not len(t)
        or not np.all((quarters >= 0) & (quarters < 4))
        or not 0 < bins <= nx
        or not np.isfinite(obs).all()
        or not np.isfinite(t).all()
    ):
        raise ValueError("invalid evidence or grid dimensions")
    shape = (len(velocities), 5, len(ARMS))
    loc = np.zeros(shape, dtype=np.int32)
    scores = np.zeros(shape, dtype=np.float64)
    profile = np.empty((len(velocities), bins, len(ARMS)))
    lib.scan(
        len(t),
        len(velocities),
        nx,
        xmin,
        dx,
        t,
        quarters,
        velocities,
        lookup(obs, bits),
        loc,
        scores,
        bins,
        profile,
    )
    return xmin + dx * loc, scores, profile


def mean_score(x, v, t, obs, bits):
    return float(np.mean(signs(x + v * t, bits) * obs[:, bits]))


def refine(x0, v0, t, obs, moving, bits, limits, dx, dv):
    xs = x0 + np.arange(-16, 17) * dx / 8
    vs = v0 + np.arange(-8, 9) * dv / 8 if moving else np.array([0.0])
    xx, vv = np.meshgrid(
        xs[(xs >= limits[0]) & (xs < limits[1])], vs[np.abs(vs) <= VELOCITIES.max()]
    )
    xs, vs = xx.ravel(), vv.ravel()
    # Include the coarse winner; refine around that training optimum using only training frames.
    scores = [
        np.einsum(
            "ctb,tb->c", signs(x[:, None] + v[:, None] * t, bits), obs[:, bits], optimize=False
        )
        for x, v in zip(np.array_split(xs, 8), np.array_split(vs, 8), strict=True)
    ]
    i = int(np.argmax(np.concatenate(scores)))
    return float(xs[i]), float(vs[i])


def analyze(
    lib,
    t,
    q,
    obs,
    *,
    limits=(-BOUND, BOUND),
    dx=DX,
    velocities=VELOCITIES,
    bits=BITS,
    held_folds=(0, 1, 2, 3),
):
    nx = int((limits[1] - limits[0]) / dx)
    lower = np.arange(int(bits.min()) - 8, int(bits.min()))
    loc, scores, profile = grid(lib, t, q, obs, limits[0] + dx / 2, dx, nx, velocities, BINS, bits)
    folds, full = [], []
    for fold in (*held_folds, 4):
        train = q != fold
        evaluate = (~train) if fold < 4 else train
        for arm, label in enumerate(ARMS):
            row = dict(
                arm=label,
                fold=fold,
                train_frames=int(train.sum()),
                evaluation_frames=int(evaluate.sum()),
            )
            data = obs[:, arm]
            for model in ("static", "moving"):
                i = (
                    np.flatnonzero(velocities == 0)[0]
                    if model == "static"
                    else np.argmax(scores[:, fold, arm])
                )
                x0, v0 = loc[i, fold, arm], velocities[i]
                x, v = refine(
                    x0,
                    v0,
                    t[train],
                    data[train],
                    model == "moving",
                    bits,
                    limits,
                    dx,
                    velocities[1] - velocities[0],
                )
                # Preserve the nesting of the moving and stationary fits after local refinement.
                if model == "moving":
                    static = row["static"]
                    if mean_score(x, v, t[train], data[train], bits) < static["train_score"]:
                        x, v = static["x_m"], 0.0
                row[model] = dict(
                    x_m=x,
                    v_mps=v,
                    coarse_x_m=float(x0),
                    coarse_v_mps=float(v0),
                    train_score=mean_score(x, v, t[train], data[train], bits),
                    held_score=mean_score(x, v, t[evaluate], data[evaluate], bits),
                    held_dynamic_score=mean_score(x, v, t[evaluate], data[evaluate], DYNAMIC),
                    held_dynamic_reversed=mean_score(x, -v, t[evaluate], data[evaluate], DYNAMIC),
                    held_lower_score=mean_score(x, v, t[evaluate], data[evaluate], lower),
                )
            (folds if fold < 4 else full).append(row)
    return dict(
        folds=folds,
        full=full,
        frames=len(t),
        velocities_mps=velocities.tolist(),
        search_range_m=limits,
        coarse_grid_points=nx * len(velocities),
        fit_bits_lsb0=bits.tolist(),
        motion_diagnostic_bits_lsb0=DYNAMIC.tolist(),
        untuned_lower_bits_lsb0=lower.tolist(),
        quarter_counts=np.bincount(q).tolist(),
        profile=(profile[:, :, 0] / (len(t) * len(bits))).tolist(),
    )


def summarize(study):
    out = {}
    for arm in ARMS:
        rows = [row for row in study["folds"] if row["arm"] == arm]
        weights = [r["evaluation_frames"] for r in rows]
        out[arm] = {
            model: {
                k: float(np.average([r[model][k] for r in rows], weights=weights))
                for k in (
                    "held_score",
                    "held_dynamic_score",
                    "held_dynamic_reversed",
                    "held_lower_score",
                )
            }
            for model in ("static", "moving")
        }
    return out


def two_grids(lib, t, q, obs, held_folds=(0, 1, 2, 3)):
    """Use training evidence to compare local refinements from two staggered grids."""
    dense = analyze(
        lib, t, q, obs, dx=16, velocities=np.arange(-8000.0, 8001.0, 250.0), held_folds=held_folds
    )
    coarse = analyze(lib, t, q, obs, held_folds=held_folds)
    dense["grid_points_before_refinement"] = [
        dense["coarse_grid_points"],
        coarse["coarse_grid_points"],
    ]
    dense["single_grid_sensitivity"] = {
        "dense_full": [{k: r[k] for k in ("arm", "static", "moving")} for r in dense["full"]],
        "coarse_full": coarse["full"],
    }
    for group in ("folds", "full"):
        for row, alt in zip(dense[group], coarse[group], strict=True):
            if (row["fold"], row["arm"]) != (alt["fold"], alt["arm"]):
                raise ValueError("training splits for grid comparison differ")
            for model in ("static", "moving"):
                if alt[model]["train_score"] > row[model]["train_score"]:
                    row[model] = alt[model]
    dense["summary"] = summarize(dense)
    return dense


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    reports = ROOT / "reports"
    tables = reports / "2026_11_29_rooftop_x_bits"
    inputs = {
        "plot-fit": reports / "2026_11_29_rooftop_fine_doppler/fine_sync_fractional.json",
        "three-time-fit": reports / "2026_11_29_rooftop_replay/burst-004/analysis.json",
    }
    results, measurements = {}, {}
    from figure import draw, trajectory_plot
    from reference_checks import reference_checks

    dense_v = np.arange(-8000.0, 8001.0, 250.0)
    with tempfile.TemporaryDirectory() as tmp:
        lib = compile_grid(tmp)
        for name, ledger in inputs.items():
            table = tables / name / "x-bits.csv"
            t, q, obs = observations(ledger, table)
            measurements[name] = (t, q, obs)
            study = two_grids(lib, t, q, obs)
            study["source"] = json.loads(ledger.read_bytes())["source"]
            study["input_sha256"] = {
                p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (ledger, table)
            }
            halves = two_grids(lib, t, q // 2, obs, held_folds=(0, 1))
            study["disjoint_halves"] = halves["folds"]
            results[name] = study
        # Consult the independently identified spacecraft's orbit after both blind RF fits.
        orbit = reference_checks(reports)
        for name, study in results.items():
            t, q, obs = measurements[name]
            interval = orbit["prefix_bin_m"]
            assisted = analyze(
                lib, t, q, obs, limits=interval, dx=4, velocities=dense_v, bits=np.arange(32, 46)
            )
            study["prefix_assisted"] = dict(
                full=assisted["full"],
                folds=assisted["folds"],
                summary=summarize(assisted),
                limits_m=interval,
                bits_lsb0=assisted["fit_bits_lsb0"],
            )
            study["fixed_orbit_scores"] = {
                label: {
                    band: [
                        mean_score(orbit["x_m"], orbit["v_mps"], t[half], obs[half, j], bits)
                        for half in (q < 2, q >= 2)
                    ]
                    for band, bits in (
                        ("stable_63_46", np.arange(46, 64)),
                        ("changing_42_37", DYNAMIC),
                    )
                }
                for j, label in enumerate(ARMS)
            }
    args.out.mkdir(exist_ok=True, parents=True)
    for name, study in results.items():
        study["orbit"] = orbit
        (args.out / (name + ".json")).write_text(
            json.dumps(study, indent=2, allow_nan=False) + "\n"
        )
    draw(args.out / "position-and-velocity.png", results["plot-fit"])
    trajectory_plot(args.out / "trajectory-check.png", results)


if __name__ == "__main__":
    main()
