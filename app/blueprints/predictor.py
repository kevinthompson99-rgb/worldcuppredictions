"""Admin-only Predictor: scoreline probabilities from bookmaker odds."""

from datetime import datetime

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app.admin_utils import admin_required
from app.extensions import db
from app.finance import is_opted_in
from app.forms import CSRFForm
from app.gameweek_helpers import get_active_gameweek
from app.models import (
    GAMEWEEK_STATUS_ACTIVE,
    GAMEWEEK_STATUS_COMPLETE,
    GAMEWEEK_STATUS_DRAFT,
    Fixture,
    Gameweek,
    Prediction,
    PredictorOdds,
)
from app.predictor import model, odds_api
from app.time_utils import to_london

bp = Blueprint("predictor", __name__, url_prefix="/admin/predictor")

# What the last refresh reported, kept in memory (single gunicorn worker). Credits remaining
# only arrive in the API response headers, so they are not stored with the snapshots.
LAST_REFRESH = {"remaining": None, "unclaimed": []}


@bp.before_request
@login_required
@admin_required
def require_admin():
    pass


def _default_gameweek():
    """The ACTIVE gameweek, else the earliest draft, else the latest completed one."""
    active = get_active_gameweek()
    if active is not None:
        return active
    draft = Gameweek.query.filter_by(status=GAMEWEEK_STATUS_DRAFT).order_by(Gameweek.matchday.asc()).first()
    if draft is not None:
        return draft
    return (
        Gameweek.query.filter_by(status=GAMEWEEK_STATUS_COMPLETE).order_by(Gameweek.matchday.desc()).first()
    )


NBSP = "\u00a0"
# "full": every fixture shows "Sat 15:00  HW 1.80  D 3.20  AW 5.00".
# "odd_only": odds only, with the kick-off tag in front only when the fixture's day and
# time differ from the most common day and time in its gameweek.
META_LAYOUT = "full"


def _kickoff_tag(fixture):
    return to_london(fixture.kickoff_at, "%a %H:%M")


def _meta_line(fixture, snap, common_tag):
    """What sits under a fixture on the Predictor grid: the bookmaker odds, plus a kick-off tag.

    Returns {"tag", "odds", "odd"}. `odd` marks a kick-off that differs from the gameweek's
    most common day and time. With META_LAYOUT "full" the tag is always rendered; the page
    script drops the tags (keeping the odd ones) if a line would not fit on one row.
    """
    values = (
        (snap.home_odds, snap.draw_odds, snap.away_odds) if snap is not None else (None, None, None)
    )
    if all(v is None for v in values):
        return {"tag": "", "odds": "Odds not yet available", "odd": False}
    fmt = lambda v: "\u2013" if v is None else f"{v:.2f}"
    odds = (NBSP * 2).join(f"{label} {fmt(v)}" for label, v in zip(("HW", "D", "AW"), values))
    tag = _kickoff_tag(fixture)
    odd = tag != common_tag
    show_tag = META_LAYOUT == "full" or odd
    return {"tag": tag if show_tag else "", "odds": odds, "odd": odd}


def _build_rows(fixtures):
    tags = [_kickoff_tag(f) for f in fixtures]
    common_tag = max(set(tags), key=tags.count) if tags else None
    snapshots = odds_api.latest_snapshots([f.id for f in fixtures])
    rows = []
    for fixture in fixtures:
        snap = snapshots.get(fixture.id)
        row = {"fixture": fixture, "snapshot": snap, "prediction": None, "cells": [], "best": None,
               "meta": _meta_line(fixture, snap, common_tag)}
        if snap is not None:
            result = model.predict(
                snap.home_odds, snap.draw_odds, snap.away_odds, snap.over25_odds, snap.under25_odds
            )
            named = result["shares"][:-1]
            best = model.best_named_index(result["raw_named"])
            result["band"] = model.conviction_display(
                result["side"], result["p_home"], result["p_away"],
                snap.home_odds, snap.draw_odds, snap.away_odds,
            )
            row["prediction"] = result
            row["best"] = best
            row["cells"] = [
                {"label": label, "pct": pct, "is_best": i == best, "is_other": label == model.OTHER_LABEL}
                for i, (label, pct) in enumerate(result["shares"])
            ]
        rows.append(row)
    return rows


@bp.route("/", defaults={"gameweek_id": None})
@bp.route("/gameweek/<int:gameweek_id>")
def index(gameweek_id):
    gameweek = Gameweek.query.get_or_404(gameweek_id) if gameweek_id else _default_gameweek()
    fixtures = gameweek.fixtures.all() if gameweek is not None else []
    rows = _build_rows(fixtures)

    updated_at = max((r["snapshot"].fetched_at for r in rows if r["snapshot"]), default=None)
    missing = [r["fixture"] for r in rows if r["snapshot"] is None]
    key_missing = not odds_api.api_key()

    return render_template(
        "predictor/index.html",
        gameweek=gameweek,
        gameweeks=Gameweek.query.order_by(Gameweek.matchday.asc()).all(),
        fixtures=fixtures,
        rows=rows,
        headings=model.scoreline_headings(),
        updated_at=updated_at,
        missing=missing,
        unclaimed=LAST_REFRESH["unclaimed"] if missing else [],
        remaining=LAST_REFRESH["remaining"],
        key_missing=key_missing,
        form=CSRFForm(),
    )


@bp.route("/refresh", methods=["POST"])
def refresh():
    form = CSRFForm()
    if not form.validate_on_submit():
        abort(400, description="Invalid or missing CSRF token.")

    gameweek_id = request.form.get("gameweek_id", type=int)
    target = (
        url_for("predictor.index", gameweek_id=gameweek_id) if gameweek_id else url_for("predictor.index")
    )

    if not odds_api.api_key():
        flash("ODDS_API_KEY is not set, so odds cannot be refreshed.", "danger")
        return redirect(target)

    # Every unfinished fixture is a candidate, so one call refreshes all rounds.
    candidates = (
        Fixture.query.filter(Fixture.status.notin_(Fixture._FINISHED_STATUSES))
        .filter(Fixture.kickoff_at >= datetime.utcnow() - odds_api.KICKOFF_TOLERANCE)
        .order_by(Fixture.kickoff_at.asc())
        .all()
    )
    try:
        result = odds_api.refresh_odds(candidates)
    except odds_api.OddsApiError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
        return redirect(target)

    LAST_REFRESH["remaining"] = result["remaining"]
    LAST_REFRESH["unclaimed"] = [
        f"{e.get('home_team')} v {e.get('away_team')}" for e in result["unclaimed"]
    ]
    if result["stored"]:
        flash(f"Odds updated for {result['stored']} fixture(s).", "success")
    else:
        flash("The Odds API returned no events that match your fixtures.", "warning")
    return redirect(target)


@bp.route("/fixture/<int:fixture_id>")
def fixture_detail(fixture_id):
    fixture = Fixture.query.get_or_404(fixture_id)
    snapshot = (
        PredictorOdds.query.filter_by(fixture_id=fixture.id)
        .order_by(PredictorOdds.fetched_at.desc(), PredictorOdds.id.desc())
        .first()
    )
    conviction = None
    if snapshot is not None:
        result = model.predict(
            snapshot.home_odds, snapshot.draw_odds, snapshot.away_odds,
            snapshot.over25_odds, snapshot.under25_odds,
        )
        side_probability = result["p_home"] if result["side"] == model.SIDE_HOME else result["p_away"]
        conviction = {
            "band": model.conviction_display(
                result["side"], result["p_home"], result["p_away"],
                snapshot.home_odds, snapshot.draw_odds, snapshot.away_odds,
            ),
            "side": result["side"],
            "percent": round(side_probability * 100),
            # Bookmaker (normalised market) draw probability, not the model's.
            "draw_percent": round(
                model.market_probabilities(snapshot.home_odds, snapshot.draw_odds, snapshot.away_odds)[1] * 100
            ),
        }
    return render_template(
        "predictor/fixture.html",
        fixture=fixture,
        snapshot=snapshot,
        kickoff=to_london(fixture.kickoff_at, "%a %d %b, %H:%M %Z"),
        conviction=conviction,
        back_gameweek_id=fixture.gameweek_id,
    )


def _paste_blocker(gameweek):
    """Why predictions can't be entered for this gameweek right now, or None.

    Mirrors predictions.my_predictions: only the ACTIVE gameweek takes predictions, only
    before its lock, and only from a player who has opted in. No admin bypass.
    """
    if gameweek is None:
        return "There is no gameweek selected."
    if gameweek.status != GAMEWEEK_STATUS_ACTIVE:
        return f"{gameweek.name} is not open for predictions. Only the active gameweek takes them."
    if gameweek.is_locked:
        return f"Predictions for {gameweek.name} are locked. Nothing was written."
    if not is_opted_in(current_user, gameweek):
        return f"Join {gameweek.name} on the home screen before entering predictions."
    return None


def _paste_plan(gameweek):
    """One entry per fixture: the proposed score, and the admin's own current prediction."""
    fixtures = gameweek.fixtures.all()
    rows = _build_rows(fixtures)
    mine = {
        p.fixture_id: p
        for p in Prediction.query.filter(
            Prediction.user_id == current_user.id,
            Prediction.fixture_id.in_([f.id for f in fixtures]),
        )
    }
    plan = []
    for row in rows:
        entry = {"fixture": row["fixture"], "existing": mine.get(row["fixture"].id), "proposed": None, "pct": None}
        if row["prediction"] is not None:
            result = row["prediction"]
            index = row["best"]
            entry["proposed"] = result["scorelines"][index]
            entry["pct"] = result["shares"][index][1]
        plan.append(entry)
    return plan


@bp.route("/paste", methods=["POST"])
def paste_preview():
    """Confirmation page for "Paste to my predictions". Writes nothing."""
    form = CSRFForm()
    if not form.validate_on_submit():
        abort(400, description="Invalid or missing CSRF token.")
    gameweek = Gameweek.query.get_or_404(request.form.get("gameweek_id", type=int) or 0)
    blocker = _paste_blocker(gameweek)
    return render_template(
        "predictor/paste.html",
        gameweek=gameweek,
        blocker=blocker,
        plan=_paste_plan(gameweek) if blocker is None else [],
        form=CSRFForm(),
    )


@bp.route("/paste/confirm", methods=["POST"])
def paste_confirm():
    """Write the proposed scorelines to the logged-in admin's own predictions only."""
    form = CSRFForm()
    if not form.validate_on_submit():
        abort(400, description="Invalid or missing CSRF token.")
    gameweek = Gameweek.query.get_or_404(request.form.get("gameweek_id", type=int) or 0)
    target = url_for("predictor.index", gameweek_id=gameweek.id)

    blocker = _paste_blocker(gameweek)
    if blocker is not None:
        flash(blocker, "danger")
        return redirect(target)

    overwrite = request.form.get("overwrite") == "1"
    written = kept = no_odds = 0
    now = datetime.utcnow()
    for entry in _paste_plan(gameweek):
        if entry["proposed"] is None:
            no_odds += 1
            continue
        existing = entry["existing"]
        if existing is not None and not overwrite:
            kept += 1
            continue
        home, away = entry["proposed"]
        if existing is None:
            db.session.add(
                Prediction(user_id=current_user.id, fixture_id=entry["fixture"].id,
                           predicted_home=home, predicted_away=away)
            )
        else:
            existing.predicted_home = home
            existing.predicted_away = away
            existing.updated_at = now
        written += 1
    db.session.commit()

    parts = [f"{written} prediction(s) written"]
    if kept:
        parts.append(f"{kept} skipped (you already had a prediction)")
    if no_odds:
        parts.append(f"{no_odds} skipped (no odds)")
    flash(", ".join(parts) + ".", "success" if written else "warning")
    return redirect(target)
