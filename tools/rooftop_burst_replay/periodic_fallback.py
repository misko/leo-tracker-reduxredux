"""FULLSAMP03 low-coordinate periodic forecasts on the original FS02 phase readouts."""

from dataclasses import dataclass

import numpy as np
from scipy.fft import fft
from scipy.stats import hypergeom

from tools.rooftop_burst_replay import motion_candidate, xy_motion

METHOD = "fs02-periodic-changing-v1"
SCREEN_SEED = 0x32720
LOW_BITS = {"X": range(24), "Y": range(23)}
NFFT = 2048
CURVATURE = np.arange(-192, 192.01, 0.5)
PHASE_OFFSETS = np.arange(-3, 4) * np.pi / 24
CURVE_OFFSETS, RATE_OFFSETS = (
    x.ravel()
    for x in np.meshgrid(np.arange(-2, 2.01, 0.125), np.arange(-3, 3.01, 0.5), indexing="ij")
)


@dataclass
class PeriodicBit:
    """A changing bit. Positive signs favor zero, negative favor one, zero is an abstention."""

    signs: np.ndarray
    methods: tuple[str, ...]
    evidence: dict[str, dict[str, float]]


def screen_split(count):
    order = np.random.default_rng(SCREEN_SEED).permutation(count)
    return np.split(order, [int(0.60 * count)])


class _SlotGrid:
    """Represent gaps in the frame clock on the physical slot grid for the frequency search."""

    def __init__(self, slots):
        self.index = slots - slots[0]
        grid = np.arange(slots[0], slots[-1] + 1)
        centered = grid - (grid[0] + grid[-1]) / 2
        self.quadratic = (centered / max(abs(centered))) ** 2
        self.dechirp = np.exp(-2j * np.pi * CURVATURE[:, None] * self.quadratic).astype("c8")

    def fit(self, train, values):
        # The FFT uses zero weight on every held or undetected slot.
        weight = np.zeros(len(self.quadratic), "f4")
        weight[self.index[train]] = values[train]
        candidates = []
        for start in range(0, len(CURVATURE), 32):
            curves = CURVATURE[start : start + 32]
            transform = fft(self.dechirp[start : start + len(curves)] * weight, n=NFFT, workers=1)
            magnitude = abs(transform)
            freq = magnitude.argmax(axis=1)
            candidates.extend(
                zip(magnitude[np.arange(len(curves)), freq], curves, freq, strict=True)
            )
        best_score = -np.inf
        for _, curve, freq in sorted(candidates, reverse=True)[:24]:
            for rate in freq + np.arange(-1.5, 1.51, 0.5):
                theta = 2 * np.pi * (curve * self.quadratic[self.index] + rate / NFFT * self.index)
                phase = np.angle(np.sum(values[train] * np.exp(-1j * theta[train])))
                signs = np.where(np.cos(theta + phase + PHASE_OFFSETS[:, None]) >= 0, 1.0, -1.0)
                scores = signs[:, train] @ values[train]
                winner = scores.argmax()
                if scores[winner] > best_score:
                    best_score = scores[winner]
                    result = signs[winner], curve, rate
        return result

    def adjacent_step(self, train, values, curve, rate):
        curves = 2 * curve + CURVE_OFFSETS
        rates = (2 * rate + RATE_OFFSETS) % NFFT
        theta = (
            2
            * np.pi
            * (curves[:, None] * self.quadratic[self.index] + rates[:, None] * self.index / NFFT)
        )
        projection = np.exp(-1j * theta[:, train]) @ values[train]
        best_score = -np.inf
        for i in np.argsort(abs(projection))[-12:]:
            phase = np.angle(projection[i]) + PHASE_OFFSETS
            signs = np.sign(np.cos(theta[i] + phase[:, None]))
            scores = signs[:, train] @ values[train]
            winner = scores.argmax()
            if scores[winner] > best_score:
                best_score = scores[winner]
                result = signs[winner], curves[i], rates[i]
        return result

    def forecast(self, method, bits, train, values):
        if method == "independent":
            return {b: self.fit(train, values[:, b])[0] for b in bits}
        _, curve, rate = self.fit(train, values[:, 26])
        forecasts = {}
        for b in range(25, min(bits) - 1, -1):
            forecasts[b], curve, rate = self.adjacent_step(train, values[:, b], curve, rate)
        return forecasts


def _balanced(predicted, measured):
    pos = predicted > 0
    if pos.all() or not pos.any():
        return 0.5
    correct = predicted * measured > 0
    return (correct[pos].mean() + correct[~pos].mean()) / 2


def _screen(method, grid, bits, obs, soft, train, held):
    forecasts = grid.forecast(method, bits, train, soft[:, 0])
    controls = {}
    accepted = {}
    trials = 94 if method == "independent" else 141
    for bit in bits:
        y = forecasts[bit][held]
        positive = y > 0
        if min(positive.sum(), (~positive).sum()) < 12:
            continue
        target = obs[held, :, 0, bit].T
        prob = max(
            hypergeom.sf((positive & (v > 0)).sum() - 1, len(y), positive.sum(), (v > 0).sum())
            for v in target
        )
        if prob * trials >= 0.05:
            continue
        # The two subsets preserve the shuffled order of the held screen rows.
        if (
            min(
                _balanced(y[ix], v[ix])
                for ix in np.array_split(np.arange(len(y)), 2)
                for v in target
            )
            <= 0.5
        ):
            continue
        agreement = min(_balanced(y, v) for v in target)
        rivals = []
        for arm in range(1, 5):
            if method == "independent":
                control = grid.fit(train, soft[:, arm, bit])[0][held]
            else:
                if arm not in controls:
                    controls[arm] = grid.forecast(method, bits, train, soft[:, arm])
                control = controls[arm][bit][held]
            for v in obs[held, :, arm, bit].T:
                rivals.extend((_balanced(control, v), _balanced(y, v)))
        margin = agreement - max(rivals)
        if margin > 0:
            accepted[bit] = dict(
                worst_readout_p=float(prob),
                balanced_agreement=float(agreement),
                control_margin=float(margin),
            )
    return accepted


def _held_signs(method, grid, accepted, obs, soft, groups, *, pregate=None):
    bits = list(accepted)
    forecast = np.empty((len(groups), len(soft), 5, len(bits)), dtype=np.int8)
    for split, labels in enumerate(groups):
        for fold in range(xy_motion.FOLDS):
            held = labels == fold
            train = np.flatnonzero(~held)
            for arm in range(5):
                out = grid.forecast(method, bits, train, soft[:, arm])
                forecast[split, held, arm] = np.stack([out[b][held] for b in bits], axis=-1)
    passes = set(range(len(bits)))
    # Arm 1 is the following symbol. Arm 4 uses its advanced PN convention.
    for arms in ([0, 1, 2, 3], [0, 4, 2, 3]):
        for readout in range(2):
            score = motion_candidate.scored(
                forecast[:, :, arms], obs[:, readout][:, arms][:, :, bits], groups
            )
            passes.intersection_update(score["changing_indices"])
            for wrong in score["control_changing_indices"]:
                passes.difference_update(wrong)
    results = {}
    for i in sorted(passes):
        bit = bits[i]
        y = forecast[:, :, 0, i]
        confirmed = (y == y[0]).all(axis=0) & (y[0, :, None] * obs[:, :, 0, bit] > 0).all(axis=1)
        if confirmed.any():
            results[bit] = np.where(confirmed, y[0], 0).astype(np.int8)
            if pregate is not None:
                pregate[bit] = np.where((y == y[0]).all(axis=0), y[0], 0)
    return results


def recover(
    slots,
    folds,
    common,
    joint,
    following_common,
    following_joint,
    physical_indices,
    *,
    pregate=None,
):
    """Fill positions outside the physical support mask using FS02's initial acceptance rule.

    Each input row is one physical slot. The original two phase readouts carry
    (X/Y, target/following/early/late, 64 LSB-first bits). The last two arrays
    supply the corresponding PN-advanced following-symbol control.
    """
    slots, groups = np.asarray(slots), np.asarray(folds)
    count = len(slots)
    if (
        slots.ndim != 1
        or slots.dtype.kind not in "iu"
        or np.any(np.diff(slots.astype(np.int64)) <= 0)
    ):
        raise ValueError("periodic fallback requires increasing integer frame slots")
    if groups.shape != (3, count):
        raise ValueError("periodic fallback requires three matched random frame partitions")
    native = np.stack((common, joint), axis=1)
    following = np.stack((following_common, following_joint), axis=1)
    if native.shape != (count, 2, 2, 4, 64) or following.shape != (count, 2, 2, 64):
        raise ValueError(
            "periodic readouts and the PN-advanced controls must share the frame and bit grid"
        )
    result = {axis: {} for axis in LOW_BITS}
    train, held = screen_split(count)
    if len(held) < 24:
        return result
    if any(not np.array_equal(np.unique(labels), np.arange(xy_motion.FOLDS)) for labels in groups):
        raise ValueError("periodic fallback requires four populated folds per partition")
    grid = _SlotGrid(slots.astype(np.int64))
    for ai, (axis, positions) in enumerate(LOW_BITS.items()):
        obs = np.concatenate((native[:, :, ai], following[:, :, ai, None]), axis=2)
        available = np.isfinite(obs).all(axis=(0, 1, 2))
        soft = np.clip(obs, -1, 1).mean(axis=1)
        gaps = set(positions).difference(physical_indices[axis])
        for method in ("independent", "adjacent"):
            bits = [b for b in sorted(gaps) if available[b]]
            if method == "adjacent":
                bits = [b for b in bits if available[b:27].all()]
            if not bits:
                continue
            accepted = _screen(method, grid, bits, obs, soft, train, held)
            if not accepted:
                continue
            audit = {} if pregate is None else {"pregate": pregate.setdefault((axis, method), {})}
            signs = _held_signs(method, grid, accepted, obs, soft, groups, **audit)
            for bit, values in signs.items():
                evidence = {method: accepted[bit]}
                previous = result[axis].get(bit)
                if previous:
                    if np.any(previous.signs * values < 0):
                        raise ValueError(
                            "periodic predictors disagree with the same received signs"
                        )
                    values = np.where(previous.signs, previous.signs, values)
                    evidence = {**previous.evidence, **evidence}
                result[axis][bit] = PeriodicBit(values, tuple(evidence), evidence)
    return result
