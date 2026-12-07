"""Scoreline probability model. Pure Python, no Flask imports.

Turns bookmaker decimal odds into expected goals for each side, builds a Dixon-Coles
corrected scoreline grid, and reports the absolute probability of each common scoreline
(the chance of exactly that score, not a share of the predicted side's wins). The pick is
ranked on the share within the predicted side's wins, which gives the same order.
"""

import math

import numpy as np
from scipy.optimize import least_squares
from scipy.stats import poisson

# Named scorelines (home goals, away goals) from the home-win point of view. An away-win
# row mirrors each one. Change this list and the number of shares and the page headings
# follow; every share list still totals 100.
SCORELINES = [(1, 0), (2, 0), (2, 1), (3, 0), (3, 1), (4, 0)]

OTHER_LABEL = "Other"
SIDE_HOME = "HW"
SIDE_AWAY = "AW"

# Fixed Dixon-Coles low-score correlation constant.
RHO = -0.04

# Conviction bands, by the normalised win probability of the predicted side.
CONVICTION_STRONG = 0.65  # this or above
CONVICTION_MEDIUM = 0.50  # this up to, but not including, CONVICTION_STRONG
# Draw watch: a close fixture with a live draw. Takes precedence over the conviction bands.
DRAW_WATCH_MAX_GAP = 0.10   # abs(p_home - p_away) must be below this
DRAW_WATCH_MIN_DRAW = 0.28  # and p_draw must be at least this
BAND_DRAW = "draw"
BAND_STRONG = "strong"
BAND_MEDIUM = "medium"
BAND_LIGHT = "light"

MAX_GOALS = 10
LAM_MIN = 0.05
LAM_MAX = 6.0


def demargin(odds):
    """Proportional normalisation: (1/odds) divided by the sum of (1/odds)."""
    inverse = [1.0 / float(o) for o in odds]
    total = sum(inverse)
    return [p / total for p in inverse]


def scoreline_grid(lam_h, lam_a, rho=RHO, max_goals=MAX_GOALS):
    """Independent Poisson grid (home goals by row, away goals by column) with the
    Dixon-Coles correction applied to the four low scores, renormalised to sum to 1.
    """
    goals = np.arange(max_goals + 1)
    grid = np.outer(poisson.pmf(goals, lam_h), poisson.pmf(goals, lam_a))
    grid[0, 0] *= 1.0 - lam_h * lam_a * rho
    grid[0, 1] *= 1.0 + lam_h * rho
    grid[1, 0] *= 1.0 + lam_a * rho
    grid[1, 1] *= 1.0 - rho
    return grid / grid.sum()


def outcome_probabilities(grid):
    """(p_home, p_draw, p_away, p_over25) from a scoreline grid."""
    home = float(np.tril(grid, -1).sum())  # rows (home goals) greater than columns
    away = float(np.triu(grid, 1).sum())
    draw = float(np.trace(grid))
    n = grid.shape[0]
    totals = np.add.outer(np.arange(n), np.arange(n))
    over = float(grid[totals >= 3].sum())
    return home, draw, away, over


def fit_expected_goals(targets):
    """Find (lam_h, lam_a) whose grid reproduces the target probabilities.

    `targets` is (p_home, p_draw, p_away) or (p_home, p_draw, p_away, p_over25).
    """
    targets = np.asarray(targets, dtype=float)

    def residuals(params):
        lam_h, lam_a = np.exp(params)
        h, d, a, o = outcome_probabilities(scoreline_grid(lam_h, lam_a))
        model = np.array([h, d, a, o])[: len(targets)]
        return model - targets

    lower = np.log([LAM_MIN, LAM_MIN])
    upper = np.log([LAM_MAX, LAM_MAX])
    best = None
    for start in ((1.4, 1.1), (2.4, 0.9), (0.9, 2.0)):
        x0 = np.clip(np.log(start), lower, upper)
        result = least_squares(residuals, x0, bounds=(lower, upper))
        if best is None or result.cost < best.cost:
            best = result
    lam_h, lam_a = np.exp(best.x)
    return float(lam_h), float(lam_a)


def round_to_100(values):
    """Largest remainder method: whole numbers that total exactly 100."""
    scaled = [max(0.0, v) * 100.0 for v in values]
    total = sum(scaled)
    if total <= 0:
        return [0] * len(values)
    scaled = [v * 100.0 / total for v in scaled]
    floors = [int(math.floor(v + 1e-9)) for v in scaled]
    remainder = 100 - sum(floors)
    order = sorted(range(len(scaled)), key=lambda i: (-(scaled[i] - floors[i]), i))
    for i in order[:remainder]:
        floors[i] += 1
    return floors


def scoreline_headings():
    """Column headings in step with SCORELINES, e.g. '1-0 / 0-1', then 'Other'."""
    return [f"{h}-{a} / {a}-{h}" for h, a in SCORELINES] + [OTHER_LABEL]


def conviction_band(side, p_home, p_away):
    """Band name for the predicted side's win probability: strong, medium or light."""
    probability = p_home if side == SIDE_HOME else p_away
    if probability >= CONVICTION_STRONG:
        return BAND_STRONG
    if probability >= CONVICTION_MEDIUM:
        return BAND_MEDIUM
    return BAND_LIGHT


def market_probabilities(home_odds, draw_odds, away_odds):
    """Bookmaker 1X2 probabilities by proportional normalisation, or None if any odds are missing."""
    if not (home_odds and draw_odds and away_odds):
        return None
    return tuple(demargin([home_odds, draw_odds, away_odds]))


def is_draw_watch(home_odds, draw_odds, away_odds):
    """True for an even fixture with a high draw probability, read from the bookmaker's own
    normalised 1X2 odds (not the fitted model). False if any odds are missing."""
    q = market_probabilities(home_odds, draw_odds, away_odds)
    if q is None:
        return False
    q_home, q_draw, q_away = q
    # Rounded to 6 places so float noise cannot move a value across a threshold.
    return round(abs(q_home - q_away), 6) < DRAW_WATCH_MAX_GAP and round(q_draw, 6) >= DRAW_WATCH_MIN_DRAW


def conviction_display(side, p_home, p_away, home_odds, draw_odds, away_odds):
    """What the Result label shows: "draw" (draw watch wins) or the conviction band, which
    stays on the model's predicted-side win probability."""
    if is_draw_watch(home_odds, draw_odds, away_odds):
        return BAND_DRAW
    return conviction_band(side, p_home, p_away)


def predict(home_odds, draw_odds, away_odds, over25_odds=None, under25_odds=None):
    """Predict the winner and scoreline shares from bookmaker decimal odds."""
    p_h, p_d, p_a = demargin([home_odds, draw_odds, away_odds])
    targets = [p_h, p_d, p_a]
    if over25_odds and under25_odds:
        p_over, _p_under = demargin([over25_odds, under25_odds])
        targets.append(p_over)

    lam_h, lam_a = fit_expected_goals(targets)
    grid = scoreline_grid(lam_h, lam_a)
    p_home, p_draw, p_away, _ = outcome_probabilities(grid)

    side = SIDE_HOME if p_home >= p_away else SIDE_AWAY
    if side == SIDE_HOME:
        denominator = p_home
        cells = [(h, a) for h, a in SCORELINES]
    else:
        denominator = p_away
        cells = [(a, h) for h, a in SCORELINES]

    # Ranking basis: each scoreline as a share of the predicted side's wins. The gold pick
    # and the paste use this, and it is left exactly as it was.
    named = [float(grid[h, a]) / denominator for h, a in cells]
    # What is displayed: the absolute chance of that exact score (share x P(side wins)).
    # "Other" is everything else (other scores, draws, the other side winning), so the row
    # still totals 100%.
    absolute = [float(grid[h, a]) for h, a in cells]
    shares = absolute + [max(0.0, 1.0 - sum(absolute))]
    labels = [f"{h}-{a}" for h, a in cells] + [OTHER_LABEL]

    return {
        "p_home": p_home,
        "p_draw": p_draw,
        "p_away": p_away,
        "side": side,
        "lam_h": lam_h,
        "lam_a": lam_a,
        "shares": list(zip(labels, round_to_100(shares))),
        # Unrounded named-scoreline probabilities conditional on the side winning (used
        # only to pick the gold scoreline), the unrounded absolute probabilities, and the
        # (home, away) goals each one stands for, in SCORELINES order.
        "raw_named": named,
        "raw_absolute": absolute,
        "scorelines": cells,
    }


def best_named_index(raw_named):
    """Index of the highest unrounded named-scoreline probability. A tie goes to the
    earlier entry in SCORELINES. Other is never a candidate."""
    if not raw_named:
        return None
    return max(range(len(raw_named)), key=lambda i: (raw_named[i], -i))


def proposed_score(result):
    """(home_goals, away_goals) for the top named scoreline of a predict() result."""
    index = best_named_index(result["raw_named"])
    return result["scorelines"][index]
