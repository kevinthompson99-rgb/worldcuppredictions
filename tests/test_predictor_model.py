import pytest

from app.predictor import model
from app.predictor.model import predict

ODDS = dict(home_odds=1.31, draw_odds=5.96, away_odds=8.31, over25_odds=1.35, under25_odds=3.13)


def test_shares_total_100():
    result = predict(**ODDS)
    assert sum(pct for _, pct in result["shares"]) == 100
    assert len(result["shares"]) == len(model.SCORELINES) + 1
    assert result["shares"][-1][0] == "Other"


def test_known_fit_and_side():
    result = predict(**ODDS)
    assert result["lam_h"] == pytest.approx(2.64, abs=0.03)
    assert result["lam_a"] == pytest.approx(0.97, abs=0.03)
    assert result["side"] == "HW"
    assert result["shares"][0][0] == "1-0"


def test_swapping_odds_mirrors_side_and_scorelines():
    home = predict(**ODDS)
    swapped = predict(
        home_odds=ODDS["away_odds"], draw_odds=ODDS["draw_odds"], away_odds=ODDS["home_odds"],
        over25_odds=ODDS["over25_odds"], under25_odds=ODDS["under25_odds"],
    )
    assert home["side"] == "HW" and swapped["side"] == "AW"
    assert [pct for _, pct in home["shares"]] == [pct for _, pct in swapped["shares"]]
    assert [label for label, _ in swapped["shares"][:-1]] == [
        f"{a}-{h}" for h, a in model.SCORELINES
    ]
    assert swapped["lam_a"] == pytest.approx(home["lam_h"], abs=0.01)


def test_missing_over_under_falls_back():
    for over, under in ((None, None), (1.35, None), (None, 3.13)):
        result = predict(1.31, 5.96, 8.31, over, under)
        assert sum(pct for _, pct in result["shares"]) == 100
        assert result["side"] == "HW"
        assert 0.05 <= result["lam_h"] <= 6 and 0.05 <= result["lam_a"] <= 6


def test_changing_scorelines_changes_share_count(monkeypatch):
    monkeypatch.setattr(model, "SCORELINES", [(1, 0), (2, 0), (2, 1)])
    result = predict(**ODDS)
    assert len(result["shares"]) == 4
    assert sum(pct for _, pct in result["shares"]) == 100
    assert len(model.scoreline_headings()) == 4

    monkeypatch.setattr(model, "SCORELINES", model.SCORELINES + [(4, 1), (5, 0)])
    result = predict(**ODDS)
    assert len(result["shares"]) == 6  # five named scorelines plus Other
    assert sum(pct for _, pct in result["shares"]) == 100


def test_even_match_picks_a_side_ignoring_draw():
    result = predict(2.6, 3.2, 2.6)
    assert result["side"] == "HW"  # equal probabilities: home preferred
    assert sum(pct for _, pct in result["shares"]) == 100


def test_shares_are_absolute_probabilities():
    """Each named share is the chance of that exact score, not a share of the side's wins."""
    result = predict(**ODDS)
    side_win = result["p_home"]  # HW here
    for (label, pct), raw, cond in zip(result["shares"][:-1], result["raw_absolute"], result["raw_named"]):
        assert raw == pytest.approx(cond * side_win)
        assert abs(pct - raw * 100) <= 1.0  # largest-remainder rounding moves by < 1 point
    named_total = sum(result["raw_absolute"])
    assert named_total < side_win  # strictly less than the side's win probability
    assert result["shares"][-1][1] == pytest.approx((1 - named_total) * 100, abs=1.0)


def test_absolute_shares_smaller_than_conditional():
    result = predict(2.1, 3.4, 3.6, 2.0, 1.85)
    assert max(p for _, p in result["shares"][:-1]) < 24  # was 24 as a share of the side's wins
    assert result["shares"][-1][1] > 16  # Other grew (was 16)


def test_picks_unchanged_by_absolute_percentages():
    """Frozen picks from before the change (share-of-side-wins) over a grid of odds."""
    import json
    from pathlib import Path

    rows = json.loads((Path(__file__).parent / "data" / "predictor_picks_before_absolute_pct.json").read_text())
    assert len(rows) == 224
    for h, d, a, pick, side in rows:
        result = predict(h, d, a, 2.0, 1.85)
        assert list(model.proposed_score(result)) == pick, (h, d, a)
        assert result["side"] == side
        # gold cell is the same scoreline, and is also the largest absolute value
        best = model.best_named_index(result["raw_named"])
        assert best == max(range(len(result["raw_absolute"])), key=lambda i: (result["raw_absolute"][i], -i))
