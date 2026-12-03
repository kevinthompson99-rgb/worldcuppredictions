from datetime import datetime
from types import SimpleNamespace

from app.predictor import odds_api


def _event(home, away, when="2026-08-22T14:00:00Z", books=None):
    return {"id": f"{home}-{away}", "home_team": home, "away_team": away, "commence_time": when,
            "bookmakers": books or []}


def _book(home, away, h, d, a, over=None, under=None, point=2.5):
    markets = [{"key": "h2h", "outcomes": [
        {"name": home, "price": h}, {"name": "Draw", "price": d}, {"name": away, "price": a}]}]
    if over:
        markets.append({"key": "totals", "outcomes": [
            {"name": "Over", "price": over, "point": point}, {"name": "Under", "price": under, "point": point}]})
    return {"key": "b", "markets": markets}


def _fixture(home, away, short_home=None, short_away=None, kickoff=datetime(2026, 8, 22, 14, 0)):
    return SimpleNamespace(home_team=home, away_team=away, home_short_name=short_home,
                           away_short_name=short_away, kickoff_at=kickoff)


def test_aggregate_averages_per_market_and_only_point_25():
    event = _event("A", "B", books=[
        _book("A", "B", 1.5, 4.0, 6.0, over=1.8, under=2.0),
        _book("A", "B", 1.7, 4.4, 8.0, over=1.9, under=2.2),
        _book("A", "B", 1.6, 4.2, 7.0, over=3.0, under=1.3, point=3.5),
    ])
    out = odds_api.aggregate_event(event)
    assert out["bookmaker_count"] == 3
    assert round(out["home_odds"], 3) == 1.6
    assert round(out["draw_odds"], 3) == 4.2
    assert round(out["away_odds"], 3) == 7.0
    assert round(out["over25_odds"], 3) == 1.85
    assert round(out["under25_odds"], 3) == 2.1


def test_aggregate_without_totals_or_h2h():
    out = odds_api.aggregate_event(_event("A", "B", books=[_book("A", "B", 2, 3, 4)]))
    assert out["over25_odds"] is None and out["under25_odds"] is None
    assert odds_api.aggregate_event(_event("A", "B")) is None


def test_name_normalisation_and_aliases():
    assert odds_api.normalise_team("Brighton & Hove Albion FC") == odds_api.normalise_team("Brighton and Hove Albion")
    assert odds_api.normalise_team("AFC Bournemouth") == "bournemouth"
    assert odds_api.normalise_team("Wolves") == odds_api.normalise_team("Wolverhampton Wanderers FC")
    assert odds_api.normalise_team("Man City") == odds_api.normalise_team("Manchester City FC")


def test_match_event_by_name_and_time_window():
    fixture = _fixture("Brighton & Hove Albion FC", "AFC Bournemouth")
    good = _event("Brighton and Hove Albion", "Bournemouth", "2026-08-23T09:00:00Z")
    far = _event("Brighton and Hove Albion", "Bournemouth", "2026-09-30T14:00:00Z")
    other = _event("Arsenal", "Bournemouth")
    assert odds_api.match_event(fixture, [other, far, good]) is good
    assert odds_api.match_event(fixture, [other, far]) is None


def test_missing_key_raises_without_leaking(monkeypatch):
    monkeypatch.delenv("ODDS_API_KEY", raising=False)
    try:
        odds_api.fetch_events()
    except odds_api.OddsApiError as exc:
        assert "ODDS_API_KEY" in str(exc)
    else:
        raise AssertionError("expected OddsApiError")
