"""Refine held coordinate sign forecasts on spatial scales below 0.25 m."""

import numpy as np

from tools.rooftop_burst_replay import velocity_prior as prior

STEPS = (0.015625, 0.00390625, 0.0009765625, 0.000244140625)
OFFSETS = np.arange(-6, 7)
DX, DV = np.meshgrid(OFFSETS, OFFSETS)
ORDER = np.argsort((DX**2 + DV**2).ravel(), kind="stable")
DX, DV = DX.ravel()[ORDER], DV.ravel()[ORDER]


def positions(loc, vel, centered_time, acceleration=0.0):
    """Candidate ECEF component positions in metres at times relative to the burst midpoint."""
    result = loc[:, None] + vel[:, None] * centered_time
    if acceleration:
        result += 0.5 * acceleration * centered_time**2
    return result


def neighborhood_vote(x, v, t_train, measured_train, t_held, *, acceleration=0.0):
    """Score 289 nearby trajectories on training signs and vote on each held bit."""
    dx, dv = np.meshgrid(np.arange(-8, 9) / 16, np.arange(-8, 9) * 0.9765625)
    order = np.argsort((dx**2 + (0.1 * dv) ** 2).ravel(), kind="stable")
    xx, vv = x + dx.ravel()[order], v + dv.ravel()[order]
    allowed = (abs(xx) <= prior.LIMIT) & (abs(vv) <= prior.VMAX)
    xx, vv = xx[allowed], vv[allowed]
    if not len(xx):
        raise ValueError("candidate neighborhood is outside the position or speed limits")
    widths = np.spacing(max(abs(x), 1.0)) * np.exp2(np.arange(52))
    sites = np.flatnonzero((widths >= 0.25) & (widths <= 8.0)).astype(np.uint64)
    words = positions(xx, vv, t_train, acceleration).astype("<f8", copy=False).view("<u8")
    signs = 1.0 - 2.0 * ((words[..., None] >> sites) & 1)
    scores = np.einsum("cfb,fb->c", signs, measured_train[:, sites])
    best = int(np.argmax(scores))
    weights = np.exp(0.5 * (scores - scores[best]))
    predictions = prior.signs(positions(xx, vv, t_held, acceleration))
    vote = np.clip(np.einsum("c,cfb->fb", weights / weights.sum(), predictions), -1, 1)
    return vote, (float(xx[best]), float(vv[best]))


def refine(
    center,
    train_time,
    observed,
    test_time,
    baseline,
    *,
    acceleration=0.0,
    final_path_bits=(),
    return_path=False,
):
    """Freeze coarse bits. Learn finer motion from training RF at each spatial scale."""
    x, v = center
    output = baseline.copy()
    widths = np.spacing(max(abs(x), 1.0)) * np.exp2(np.arange(52))
    half_span = max(0.001, np.ptp(train_time) / 2)
    limit = 0.25
    for step in STEPS:
        loc, vel = x + step * DX, v + step / half_span * DV
        valid = (abs(vel) <= prior.VMAX) & (abs(loc) <= prior.LIMIT)
        loc, vel = loc[valid], vel[valid]
        sites = np.flatnonzero((widths >= 4 * step) & (widths <= 64 * step)).astype("uint64")
        if not len(sites):
            break
        words = positions(loc, vel, train_time, acceleration).astype("<f8").view("<u8")
        s = 1.0 - 2.0 * ((words[..., None] >> sites) & 1)
        score = np.einsum("cfb,fb->c", s, observed[:, sites])
        i = np.argmax(score)
        weight = np.exp(0.5 * (score - score[i]))
        new_bits = np.flatnonzero(widths < limit).astype("uint64")
        held = positions(loc, vel, test_time, acceleration).astype("<f8").view("<u8")
        held_signs = 1.0 - 2.0 * ((held[..., None] >> new_bits) & 1)
        output[:, new_bits] = np.einsum("c,cfb->fb", weight / weight.sum(), held_signs)
        x, v = loc[i], vel[i]
        limit = 4 * step
    if len(final_path_bits):
        sites = np.asarray(final_path_bits)
        if sites.ndim != 1 or sites.dtype.kind not in "iu" or np.any((sites < 0) | (sites > 63)):
            raise ValueError("final trajectory bit indices must be integers in 0–63")
        seconds = np.asarray(test_time)
        position = x + (v * seconds + 0.5 * acceleration * seconds**2)
        words = np.ascontiguousarray(position, dtype="<f8").view("<u8")
        output[:, sites] = 1.0 - 2.0 * ((words[:, None] >> sites.astype("u8")) & 1)
    if return_path:
        return output, (float(x), float(v))
    return output


def held_votes(time, obs, groups, winners, baseline, *, midpoint_s=0.1):
    """Refit each training complement, preserving its frozen coarse forecast and controls."""
    centered = time - midpoint_s
    result = np.empty_like(baseline)
    for split, folds in enumerate(groups):
        for fold in range(winners.shape[1]):
            held = folds == fold
            for arm in range(obs.shape[1]):
                result[split, held, arm] = refine(
                    winners[split, fold, arm],
                    centered[~held],
                    obs[~held, arm],
                    centered[held],
                    baseline[split, held, arm],
                )
    return result
