"""Checks against hand-worked or brute-force answers."""
import itertools

import numpy as np
import pytest

from src import stats

X = np.array([0.0, 1.0, 2.0, 4.0])
Y = np.array([1.0, 2.0, 2.0, 6.0])


def test_ols_and_hc3_by_hand():
    # xbar 1.75, ybar 2.75, Sxx 8.75, Sxy 10.75, slope 43/35
    beta, se = stats.ols_hc3(Y, X)
    b = 10.75 / 8.75
    assert beta == pytest.approx([2.75 - b * 1.75, b])
    e = Y - beta[0] - b * X
    h = 0.25 + (X - 1.75) ** 2 / 8.75
    assert se[1] == pytest.approx(np.sqrt(np.sum((X - 1.75) ** 2 * (e / (1 - h)) ** 2)) / 8.75)
    assert stats.slope(Y, X) == pytest.approx(b)


def test_joint_ols_recovers_known_coefficients():
    r = np.random.default_rng(0)
    x = r.normal(size=(30, 2))
    beta, _ = stats.ols_hc3(1 + 2 * x[:, 0] - 3 * x[:, 1], x)
    assert beta == pytest.approx([1, 2, -3])


def test_collinear_or_tiny_sample_is_nan():
    assert np.isnan(stats.ols_hc3(Y, np.column_stack([X, 2 * X]))[0]).all()
    assert np.isnan(stats.ols_hc3(Y[:2], X[:2])[0]).all()


def test_theil_sen_skips_ties_and_resists_an_outlier():
    # pairs: (0,1)=1, (0,2)=.5, (0,4)=1.25, (1,2)=0, (1,4)=4/3, (2,4)=2: median 1.125
    assert stats.theil_sen(Y, X) == pytest.approx(1.125)
    assert stats.theil_sen(np.array([0.0, 9.0, 1.0]), np.array([0.0, 0.0, 1.0])) == pytest.approx(-3.5)


def test_spearman_with_ties():
    # ranks of Y are 1, 2.5, 2.5, 4
    assert stats.spearman(Y, X) == pytest.approx(np.corrcoef([1, 2, 3, 4], [1, 2.5, 2.5, 4])[0, 1])


def test_bootstrap_matches_direct_refits_and_is_seeded():
    for x in (X, np.column_stack([X, X**2 % 3])):
        rng = stats.rng_for(1, 2)
        idx = rng.integers(0, 4, size=(50, 4))
        got = stats.boot_slopes(Y, x, 50, stats.rng_for(1, 2))
        x2 = x.reshape(4, -1)
        for row, i in zip(got, idx):
            if not np.isnan(row).any():
                A = np.column_stack([np.ones(4), x2[i]])
                assert row == pytest.approx(np.linalg.lstsq(A, Y[i], rcond=None)[0][1:], abs=1e-6)
    a = stats.boot_slopes(Y, X, 50, stats.rng_for(1, 2))
    b = stats.boot_slopes(Y, X, 50, stats.rng_for(1, 2))
    np.testing.assert_array_equal(a, b)


def test_permutation_p_close_to_exact_enumeration():
    x = np.array([0.0, 1, 2, 3, 4, 5])
    y = np.array([0.0, 2, 1, 3, 5, 4])
    dx = x - x.mean()
    exact = np.mean([abs(dx @ np.array(p)) >= abs(dx @ y) - 1e-12 for p in itertools.permutations(y)])
    assert stats.permutation_p(y, x, 50_000, stats.rng_for(3)) == pytest.approx(exact, abs=0.004)


def test_permutation_p_uniform_under_the_null():
    r = np.random.default_rng(5)
    p = [stats.permutation_p(r.normal(size=20), r.normal(size=20), 400, stats.rng_for(6, i))
         for i in range(400)]
    assert np.mean(np.array(p) < 0.1) == pytest.approx(0.1, abs=0.05)


def test_studentised_permutation_by_brute_force():
    x, y = np.array([0.0, 1, 2, 3, 5]), np.array([0.3, 0.9, 2.5, 2.4, 5.5])

    def t(v):
        b, se = stats.ols_hc3(v, x)
        return abs(b[1] / se[1])

    exact = np.mean([t(np.array(p)) >= t(y) - 1e-9 for p in itertools.permutations(y)])
    assert stats.permutation_p_studentised(y, x, 50_000, stats.rng_for(4)) == pytest.approx(exact, abs=0.005)


def test_leave_one_out():
    got = stats.leave_one_out(Y, X)
    assert got[3] == pytest.approx(stats.slope(Y[:3], X[:3]))
    assert len(got) == 4


def test_benjamini_hochberg_by_hand():
    # sorted .01 .02 .04 .5 with m = 4: .04 .04 .0533 .5
    q = stats.benjamini_hochberg([0.04, 0.01, np.nan, 0.5, 0.02])
    assert q == pytest.approx([0.16 / 3, 0.04, np.nan, 0.5, 0.04], nan_ok=True)
