"""Statistics used by the analysis. Pure numpy, no I/O, every draw is seeded."""
from __future__ import annotations

import numpy as np
import pandas as pd


def rng_for(seed: int, *task: int) -> np.random.Generator:
    """An independent, reproducible stream for one task."""
    return np.random.default_rng([seed, *task])


def ols_hc3(y: np.ndarray, x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Coefficients and HC3 standard errors, intercept first. x is (n,) or (n, k)."""
    X = np.column_stack([np.ones(len(y)), x])
    if len(y) <= X.shape[1] or np.linalg.matrix_rank(X) < X.shape[1]:
        nan = np.full(X.shape[1], np.nan)
        return nan, nan.copy()
    bread = np.linalg.inv(X.T @ X)
    beta = bread @ X.T @ y
    leverage = np.einsum("ij,jk,ik->i", X, bread, X)
    with np.errstate(divide="ignore", invalid="ignore"):
        scaled = (y - X @ beta) / (1 - leverage)
    cov = bread @ (X.T * scaled**2) @ X @ bread
    return beta, np.sqrt(np.diag(cov))


def slope(y: np.ndarray, x: np.ndarray) -> float:
    dx = x - x.mean()
    ss = dx @ dx
    return float(dx @ y / ss) if ss > 0 else np.nan


def theil_sen(y: np.ndarray, x: np.ndarray) -> float:
    """Median of pairwise slopes. Pairs with equal x have no slope and are left out."""
    i, j = np.triu_indices(len(x), 1)
    dx = x[j] - x[i]
    ok = dx != 0
    return float(np.median((y[j] - y[i])[ok] / dx[ok])) if ok.any() else np.nan


def spearman(y: np.ndarray, x: np.ndarray) -> float:
    rx, ry = pd.Series(x).rank().to_numpy(), pd.Series(y).rank().to_numpy()
    if rx.std() == 0 or ry.std() == 0:
        return np.nan
    return float(np.corrcoef(rx, ry)[0, 1])


def boot_slopes(y: np.ndarray, x: np.ndarray, n_boot: int, rng: np.random.Generator) -> np.ndarray:
    """Slopes from resampling whole events. Result is (n_boot, k) for k regressors.

    Solves the centred normal equations for all draws at once. A draw with no
    variation in x has no slope and gives NaN.
    """
    X = x.reshape(len(y), -1)
    idx = rng.integers(0, len(y), size=(n_boot, len(y)))
    xb, yb = X[idx], y[idx]
    xb = xb - xb.mean(axis=1, keepdims=True)
    yb = yb - yb.mean(axis=1, keepdims=True)
    xtx = np.einsum("bnk,bnl->bkl", xb, xb)
    xty = np.einsum("bnk,bn->bk", xb, yb)
    out = np.full((n_boot, X.shape[1]), np.nan)
    ok = np.linalg.cond(xtx) < 1e12
    out[ok] = np.linalg.solve(xtx[ok], xty[ok][..., None])[..., 0]
    return out


def percentile_interval(draws: np.ndarray, level: float) -> tuple[float, float]:
    tail = (1 - level) / 2 * 100
    lo, hi = np.nanpercentile(draws, [tail, 100 - tail])
    return float(lo), float(hi)


def permutation_p(y: np.ndarray, x: np.ndarray, n_perm: int, rng: np.random.Generator) -> float:
    """Two-sided p-value for the slope: how often shuffled y gives one as large."""
    dx = x - x.mean()
    if not dx.any():
        return np.nan
    observed = abs(dx @ y)
    shuffled = rng.permuted(np.broadcast_to(y, (n_perm, len(y))), axis=1)
    hits = np.abs(shuffled @ dx) >= observed * (1 - 1e-12)
    return float((1 + hits.sum()) / (n_perm + 1))


def permutation_p_studentised(y: np.ndarray, x: np.ndarray, n_perm: int,
                              rng: np.random.Generator) -> float:
    """As permutation_p, but comparing HC3 t statistics.

    Shuffling raw slopes assumes equal variance at every x. This version stays
    valid in large samples when the variance depends on x.
    """
    dx = x - x.mean()
    ss = dx @ dx
    if ss == 0:
        return np.nan
    leverage = 1 / len(y) + dx**2 / ss

    def t_stat(ys: np.ndarray) -> np.ndarray:
        ys = ys - ys.mean(axis=-1, keepdims=True)
        b = ys @ dx / ss
        resid = (ys - b[..., None] * dx) / (1 - leverage)
        return np.abs(b) / (np.sqrt((resid**2) @ dx**2) / ss)

    shuffled = rng.permuted(np.broadcast_to(y, (n_perm, len(y))), axis=1)
    hits = t_stat(shuffled) >= t_stat(y) * (1 - 1e-12)
    return float((1 + hits.sum()) / (n_perm + 1))


def leave_one_out(y: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Slope with each observation dropped in turn."""
    keep = ~np.eye(len(y), dtype=bool)
    return np.array([slope(y[k], x[k]) for k in keep])


def benjamini_hochberg(p: np.ndarray) -> np.ndarray:
    """Adjusted p-values (q). NaN stays NaN and is not counted as a test."""
    p = np.asarray(p, dtype=float)
    q = np.full(p.shape, np.nan)
    ok = np.flatnonzero(~np.isnan(p))
    if ok.size:
        order = ok[np.argsort(p[ok])]
        raw = p[order] * ok.size / np.arange(1, ok.size + 1)
        q[order] = np.minimum(np.minimum.accumulate(raw[::-1])[::-1], 1)
    return q
