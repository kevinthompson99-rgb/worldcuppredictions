"""Admin-only Predictor: scoreline probabilities from bookmaker odds."""

from datetime import datetime

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import login_required

from app.admin_utils import admin_required
from app.extensions import db
from app.forms import CSRFForm
from app.gameweek_helpers import get_active_gameweek
from app.models import (
    GAMEWEEK_STATUS_COMPLETE,
    GAMEWEEK_STATUS_DRAFT,
    Fixture,
    Gameweek,
    PredictorOdds,
)
from app.predictor import model, odds_api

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


def _build_rows(fixtures):
    snapshots = odds_api.latest_snapshots([f.id for f in fixtures])
    rows = []
    for fixture in fixtures:
        snap = snapshots.get(fixture.id)
        row = {"fixture": fixture, "snapshot": snap, "prediction": None, "cells": [], "best": None}
        if snap is not None:
            result = model.predict(
                snap.home_odds, snap.draw_odds, snap.away_odds, snap.over25_odds, snap.under25_odds
            )
            named = result["shares"][:-1]
            best = max(range(len(named)), key=lambda i: (named[i][1], -i)) if named else None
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
    return render_template(
        "predictor/fixture.html",
        fixture=fixture,
        snapshot=snapshot,
        back_gameweek_id=fixture.gameweek_id,
    )
