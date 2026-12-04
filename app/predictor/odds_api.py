"""The Odds API feed for the Predictor.

One HTTP call per refresh. Events are averaged across bookmakers, matched to Fixture rows
by normalised team name plus kick-off time, and stored as PredictorOdds snapshots.
The API key is read from ODDS_API_KEY and is never logged or included in error text.
"""

import os
import re
from datetime import datetime, timedelta, timezone

import requests

ODDS_URL = "https://api.the-odds-api.com/v4/sports/soccer_epl/odds"
KICKOFF_TOLERANCE = timedelta(hours=36)
REQUEST_TIMEOUT_SECONDS = 20

# Normalised name (after _normalise) -> canonical name. Covers the short forms the Odds API
# and football-data.org use for the same club. Extend this when the unmatched notice on the
# Predictor page names a team.
ALIASES = {
    "man city": "manchester city",
    "man utd": "manchester united",
    "man united": "manchester united",
    "spurs": "tottenham hotspur",
    "tottenham": "tottenham hotspur",
    "wolves": "wolverhampton wanderers",
    "newcastle": "newcastle united",
    "west ham": "west ham united",
    "leeds": "leeds united",
    "nottm forest": "nottingham forest",
    "nott m forest": "nottingham forest",
    "forest": "nottingham forest",
    "brighton": "brighton hove albion",
    "brighton hove": "brighton hove albion",
    "palace": "crystal palace",
    "sheffield utd": "sheffield united",
    "ipswich": "ipswich town",
    "leicester": "leicester city",
    "norwich": "norwich city",
}

_DROP_WORDS = {"fc", "afc", "cf", "and"}


class OddsApiError(Exception):
    """A failure talking to the Odds API. The message never contains the API key."""


def api_key():
    return (os.environ.get("ODDS_API_KEY") or "").strip()


def _normalise(name):
    text = (name or "").lower().replace("&", " ")
    text = re.sub(r"[^a-z0-9 ]+", " ", text)
    words = [w for w in text.split() if w not in _DROP_WORDS]
    return " ".join(words)


def normalise_team(name):
    """Lowercase, drop fc/afc/and/& and punctuation, then apply the alias table."""
    norm = _normalise(name)
    return ALIASES.get(norm, norm)


def fixture_team_keys(full_name, short_name):
    """Every normalised name a fixture side can be known by."""
    return {k for k in (normalise_team(full_name), normalise_team(short_name)) if k}


def fetch_events():
    """Make the single API call. Returns (events, requests_remaining or None)."""
    key = api_key()
    if not key:
        raise OddsApiError("ODDS_API_KEY is not set.")
    params = {"regions": "uk", "markets": "h2h,totals", "oddsFormat": "decimal", "apiKey": key}
    try:
        response = requests.get(ODDS_URL, params=params, timeout=REQUEST_TIMEOUT_SECONDS)
    except requests.RequestException as exc:
        # The exception text can embed the full URL, key included, so report the type only.
        raise OddsApiError(f"Could not reach the Odds API ({type(exc).__name__}).") from None

    remaining = response.headers.get("x-requests-remaining")
    if response.status_code == 401:
        raise OddsApiError("The Odds API rejected the key (401). Check ODDS_API_KEY.")
    if response.status_code == 429:
        raise OddsApiError("The Odds API request quota is used up (429).")
    if response.status_code != 200:
        raise OddsApiError(f"The Odds API returned status {response.status_code}.")
    try:
        events = response.json()
    except ValueError:
        raise OddsApiError("The Odds API returned an unreadable response.") from None
    return events, remaining


def _mean(values):
    return sum(values) / len(values) if values else None


def aggregate_event(event):
    """Average decimal odds across bookmakers for one API event.

    Returns a dict with home_odds, draw_odds, away_odds, over25_odds, under25_odds and
    bookmaker_count (bookmakers quoting a full 1X2 market), or None when no bookmaker
    offers one.
    """
    home_name = event.get("home_team")
    away_name = event.get("away_team")
    home, draw, away, over, under = [], [], [], [], []
    count = 0
    for bookmaker in event.get("bookmakers") or []:
        for market in bookmaker.get("markets") or []:
            outcomes = market.get("outcomes") or []
            if market.get("key") == "h2h":
                prices = {o.get("name"): o.get("price") for o in outcomes}
                h, d, a = prices.get(home_name), prices.get("Draw"), prices.get(away_name)
                if h and d and a:
                    home.append(float(h))
                    draw.append(float(d))
                    away.append(float(a))
                    count += 1
            elif market.get("key") == "totals":
                for o in outcomes:
                    if o.get("point") is None or float(o["point"]) != 2.5 or not o.get("price"):
                        continue
                    if o.get("name") == "Over":
                        over.append(float(o["price"]))
                    elif o.get("name") == "Under":
                        under.append(float(o["price"]))
    if not count:
        return None
    return {
        "home_odds": _mean(home),
        "draw_odds": _mean(draw),
        "away_odds": _mean(away),
        "over25_odds": _mean(over),
        "under25_odds": _mean(under),
        "bookmaker_count": count,
    }


def _parse_time(value):
    """ISO 8601 from the API (e.g. 2026-08-22T14:00:00Z) to a naive UTC datetime."""
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc).replace(tzinfo=None)


def match_event(fixture, events):
    """The event for this fixture: same two teams (by normalised name) and kick-off
    within 36 hours. Returns the closest in time, or None."""
    home_keys = fixture_team_keys(fixture.home_team, fixture.home_short_name)
    away_keys = fixture_team_keys(fixture.away_team, fixture.away_short_name)
    best, best_gap = None, None
    for event in events:
        if normalise_team(event.get("home_team")) not in home_keys:
            continue
        if normalise_team(event.get("away_team")) not in away_keys:
            continue
        try:
            gap = abs(_parse_time(event["commence_time"]) - fixture.kickoff_at)
        except (KeyError, ValueError):
            continue
        if gap <= KICKOFF_TOLERANCE and (best_gap is None or gap < best_gap):
            best, best_gap = event, gap
    return best


def refresh_odds(fixtures, now=None):
    """One API call, then store a PredictorOdds snapshot for every matched fixture.

    `fixtures` are the Fixture rows to try to match (the caller decides the scope).
    Returns {"stored": n, "unmatched": [fixture, ...], "unclaimed": [event, ...],
    "remaining": str or None, "fetched_at": datetime}. `unmatched` fixtures had no
    event; `unclaimed` are in-window events that matched no fixture, to help spot a
    team name that needs an alias.
    """
    from app.extensions import db
    from app.models import PredictorOdds

    events, remaining = fetch_events()
    fetched_at = now or datetime.utcnow()

    stored = 0
    unmatched = []
    claimed = set()
    for fixture in fixtures:
        event = match_event(fixture, events)
        averaged = aggregate_event(event) if event else None
        if averaged is None:
            unmatched.append(fixture)
            continue
        claimed.add(event.get("id"))
        db.session.add(PredictorOdds(fixture_id=fixture.id, fetched_at=fetched_at, **averaged))
        stored += 1
    db.session.commit()

    kickoffs = [f.kickoff_at for f in fixtures]
    unclaimed = []
    if kickoffs:
        low, high = min(kickoffs) - KICKOFF_TOLERANCE, max(kickoffs) + KICKOFF_TOLERANCE
        for event in events:
            if event.get("id") in claimed:
                continue
            try:
                when = _parse_time(event["commence_time"])
            except (KeyError, ValueError):
                continue
            if low <= when <= high:
                unclaimed.append(event)

    return {
        "stored": stored,
        "unmatched": unmatched,
        "unclaimed": unclaimed,
        "remaining": remaining,
        "fetched_at": fetched_at,
    }


def latest_snapshots(fixture_ids):
    """{fixture_id: latest PredictorOdds} for the given fixtures."""
    from app.models import PredictorOdds

    if not fixture_ids:
        return {}
    rows = (
        PredictorOdds.query.filter(PredictorOdds.fixture_id.in_(fixture_ids))
        .order_by(PredictorOdds.fetched_at.desc(), PredictorOdds.id.desc())
        .all()
    )
    latest = {}
    for row in rows:
        latest.setdefault(row.fixture_id, row)
    return latest
