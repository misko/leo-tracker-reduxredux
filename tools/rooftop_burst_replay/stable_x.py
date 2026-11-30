"""Read all 64 X sites at matched control placements and test individual sustained bit signs."""

import json
from pathlib import Path

import numpy as np

from tools.export_rooftop_x_bits import LAYOUT, frame_events, xyz
from tools.rooftop_burst_replay import channel_reference
from tools.rooftop_burst_replay.payload import HALF_WIDTH, FractionalFields, fields

# isort: split
# The field reader loads the original scientific layout.
from layout_probe import coordinate_phasors

BLOCKS = 12
METHODS = ("single_unit", "17_unit", "17_matched")
ARMS = ("target", "following_symbol", "displaced_342us", "displaced_620us")


def matched(z):
    """Preserve channel and observation magnitude; use a common robust scale per frame."""
    scale = np.median(abs(z), axis=(-1, -2), keepdims=True)
    if not np.isfinite(scale).all() or np.any(scale <= 0):
        raise ValueError("expected finite nonzero common four-arm scale")
    return z.real / scale


def sss_products(reader, start, cfo):
    grids = channel_reference.grids(reader.samples, start, cfo, reader.arc, include_pss=False)
    for estimator in ("sss-1", "sss-17"):
        yield channel_reference.channel_products(grids, estimator)


def measure_evidence(reader, starts, cfos, shifts, *, products_at=sss_products):
    """Return the published X estimators for existing single-axis callers."""
    x, _ = measure_xy_evidence(reader, starts, cfos, shifts, products_at=products_at)
    return x


def measure_xy_evidence(reader, starts, cfos, shifts, *, products_at=sss_products):
    """Extract the original X estimators and the 17-carrier Y phase from the same FFTs."""
    evidence = np.empty((len(starts), len(METHODS), len(ARMS), 64))
    y_phase = np.full((len(starts), len(ARMS), 64), np.nan)
    sites = fields.BASE + 8 * LAYOUT + fields.AXES[:2]
    for row, (start, cfo, displacements) in enumerate(zip(starts, cfos, shifts, strict=True)):
        x_covered, y_covered = reader.arc.covered(fields.DATA, cfo)[sites]
        if not x_covered.all():
            raise ValueError("X is not fully inside the sampled band at this center frequency")
        values = np.empty((2, len(ARMS), 64), dtype=complex)
        for arm, offset in enumerate((0, *displacements)):
            for i, products in enumerate(products_at(reader, start + offset, cfo)):
                xy = coordinate_phasors(products, LAYOUT)
                x = xy[:, 0]
                if arm == 0:
                    values[i, :2] = x
                else:
                    values[i, arm + 1] = x[0]
                if i == 1:
                    y = xy[:, 1] if arm == 0 else xy[0, 1]
                    dest = slice(0, 2) if arm == 0 else arm + 1
                    y_phase[row, dest] = np.where(
                        y_covered, y.real / np.maximum(abs(y), 1e-20), np.nan
                    )
        evidence[row, :2] = values.real / np.maximum(abs(values), 1e-20)
        evidence[row, 2] = matched(values[1])
    return evidence, y_phase


def read_ledger(ledger, track=1):
    """Return verified (time_seconds, signed[n,3,4,64], manifest_sha256) for one clock.

    A replay with no clock returns zero observations after the usual capture verification.
    """
    return read_document(json.loads(Path(ledger).read_bytes()), track)


def read_document(document, track):
    """Read a clock from the exact ledger content used for batch provenance."""
    directory = Path(document["source"]["path"])
    pairs, source = fields.read_science(directory)
    if source != document["source"]:
        raise ValueError("the synchronization ledger and verified IQ differ")
    rate = source["sample_rate_hz"]
    if rate != 60_000_000 or len(pairs) != 12_000_000:
        raise ValueError("a verified continuous 200 ms 60 MS/s CI16 recording is required")
    if track == 1 and document.get("synchronization", {}).get("tracks") == []:
        events = []
    else:
        _, events = frame_events(document, track)
    if not events:
        return np.empty(0), np.empty((0, len(METHODS), len(ARMS), 64)), source["manifest_sha256"]
    starts = np.array([e["sample_index"] for _, e in events])
    cfos = np.array([e["cfo_hz"] for _, e in events])
    if not np.isfinite(starts).all() or not np.isfinite(cfos).all() or np.any(np.diff(starts) <= 0):
        raise ValueError(
            "a ledger must contain finite chronological frame starts and carrier estimates"
        )
    wave = pairs[:, 0].astype("float32") + 1j * pairs[:, 1].astype("float32")
    reader = FractionalFields(wave, pairs, source, directory)
    aperture = int(fields.T.min()) - HALF_WIDTH, int(fields.T.max()) + HALF_WIDTH
    plan = xyz.soft.window_plan(starts, len(wave), rate, aperture=aperture)
    clean = xyz.clean_apertures(plan, reader.rails)
    eligible = np.array([s in clean for s in starts], dtype=bool)
    retained = starts[eligible]
    shifts = [clean[s][1] for s in retained]
    evidence = measure_evidence(reader, retained, cfos[eligible], shifts)
    return retained / rate, evidence, source["manifest_sha256"]


def block_observations(times, evidence):
    """Summarize RF-only eligible rows into matched physical 16.67-ms blocks."""
    if (
        times.ndim != 1
        or evidence.ndim != 4
        or evidence.shape[0] != len(times)
        or evidence.shape[2:] != (4, 64)
        or not np.isfinite(times).all()
        or not np.isfinite(evidence).all()
        or (times < 0).any()
        or (times >= 0.2).any()
        or not np.all(np.diff(times) > 0)
    ):
        raise ValueError("expected chronological clean 200 ms times and four finite X arms")
    block = np.floor(times * BLOCKS / 0.2).astype(int)
    counts = np.bincount(block, minlength=BLOCKS)
    block_means = np.zeros((BLOCKS, *evidence.shape[1:]))
    for b in np.flatnonzero(counts):
        block_means[b] = evidence[block == b].mean(axis=0)
    return block_means, counts


def exact_family(block_means):
    """Exact shared-sign maxT across windows, bits and estimators. Arm tests are separate."""
    # Zero-filled empty blocks contribute nothing to the statistic or denominator.
    if (
        block_means.ndim != 5
        or block_means.shape[1] != BLOCKS
        or block_means.shape[2] < 1
        or block_means.shape[3:] != (len(ARMS), 64)
    ):
        raise ValueError("expected [window, block, estimator, arm, bit]")
    columns = np.moveaxis(block_means, 1, 0)
    denom = np.sqrt(np.sum(columns**2, axis=0))
    scaled = np.divide(columns, denom, out=np.zeros_like(columns), where=denom > 0)
    test = abs(scaled.sum(axis=0))
    # Using |T| makes complementary patterns identical, so fix the first sign to +1.
    flips = np.ones((2 ** (BLOCKS - 1), BLOCKS))
    flips[:, 1:] -= 2 * ((np.arange(len(flips))[:, None] >> np.arange(BLOCKS - 1)) & 1)
    result = np.empty_like(test)
    for arm in range(len(ARMS)):
        x = scaled[:, :, :, arm, :].reshape(BLOCKS, -1)
        null_max = np.sort(np.max(abs(flips @ x), axis=1))
        result[:, :, arm, :] = (
            len(flips) - np.searchsorted(null_max, test[:, :, arm, :] - 1e-10, side="left")
        ) / len(flips)
    return result


def decide(values, counts, pvals):
    """Direction must persist in every quarter and beat the other three arms in both halves."""
    occupied = counts > 0
    blocks = np.arange(BLOCKS)
    signs = np.sign(values[occupied].mean(axis=0)) if occupied.any() else np.zeros_like(values[0])
    quarters = [
        values[occupied & (blocks // 3 == q)].mean(axis=0)
        for q in range(4)
        if np.any(occupied & (blocks // 3 == q))
    ]
    if len(quarters) < 4:
        return signs, np.full_like(signs, np.nan), np.zeros_like(signs, dtype=bool)
    halves = [values[occupied & (blocks // 6 == h)].mean(axis=0) for h in range(2)]
    consistent = (np.asarray(quarters) * signs > 0).all(axis=0)
    margin = np.empty_like(signs)
    for arm in range(len(ARMS)):
        other = np.arange(len(ARMS)) != arm
        margin[:, arm] = np.minimum.reduce(
            [signs[:, arm] * half[:, arm] - abs(half[:, other]).max(axis=1) for half in halves]
        )
    passed = consistent & (margin > 0) & (pvals <= 0.05)
    return signs, margin, passed


def infer_windows(observations, methods, source_sha256):
    """Infer sustained bit signs using one simultaneous test across these windows and methods.

    Each mapping value is (t_seconds, [eligible frame, method, four placements, bit LSB0]).
    Pass all searched windows/methods in a single call when reporting campaign decisions.
    """
    if (
        not observations
        or not methods
        or len(set(methods)) != len(methods)
        or set(source_sha256) != set(observations)
    ):
        raise ValueError("supply observations, uniquely named methods, and the source digests")
    names = tuple(observations)
    windows = [block_observations(*observations[k]) for k in names]
    block_means = np.asarray([w[0] for w in windows])
    if block_means.shape[2] != len(methods):
        raise ValueError("method label count differs from data")
    probabilities = exact_family(block_means)
    result = {}
    for number, (means, counts), p in zip(names, windows, probabilities, strict=True):
        signs, margins, accepted = decide(means, counts, p)
        result[number] = dict(
            manifest_sha256=source_sha256[number],
            frames=int(counts.sum()),
            blocks=counts.tolist(),
            observed_quarters=int((counts.reshape(4, 3).sum(axis=1) > 0).sum()),
            methods={
                method: {
                    arm: [
                        dict(
                            bit=int(bit),
                            value=int(signs[i, j, bit] < 0),
                            family_p=float(p[i, j, bit]),
                            weaker_half_margin=float(margins[i, j, bit]),
                        )
                        for bit in np.flatnonzero(accepted[i, j])[::-1]
                    ]
                    for j, arm in enumerate(ARMS)
                }
                for i, method in enumerate(methods)
            },
        )
    return result
