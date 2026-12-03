import os
from datetime import datetime

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, send_from_directory, url_for
from flask_login import current_user, login_required
from sqlalchemy import func

from app.extensions import db
from app.finance import (
    is_opted_in,
    gameweek_financial_summary,
    gameweek_pot,
    season_financial_table,
)
from app.forms import CSRFForm
from app.leaderboards import gameweek_leaderboard
from app.models import Fixture, GAMEWEEK_STATUS_COMPLETE, Gameweek, GameweekEntry, Notification, Prediction, PushSubscription, User
from app.gameweek_helpers import get_active_gameweek, get_gameweek_for_leaderboard
from app.round_helpers import build_grid
from app.scoring import calculate_points, POINTS_CORRECT_RESULT, POINTS_EXACT_SCORE

bp = Blueprint("main", __name__)

# Used to colour each player's avatar circle - picked deterministically from the
# user's id so it stays stable across visits without needing to store a preference.
_AVATAR_COLORS = (
    "#e63946", "#f3722c", "#f9c74f", "#90be6d",
    "#43aa8b", "#577590", "#277da1", "#9d4edd",
)


def _avatar(user):
    initials = user.display_name[:2].upper() if len(user.display_name) > 1 else user.display_name[:1].upper()
    return {"initials": initials, "color": _AVATAR_COLORS[user.id % len(_AVATAR_COLORS)]}


@bp.route("/sw.js")
def service_worker():
    """Serve the service worker from the root (scope covers the whole app).

    Prepends a deploy-time stamp so the file bytes change on every process restart
    (= every Railway deploy), letting the browser detect the update automatically
    without requiring a manual CACHE_NAME bump in sw.js.
    """
    sw_path = os.path.join(current_app.static_folder, "sw.js")
    with open(sw_path, "r", encoding="utf-8") as f:
        content = f.read()
    deploy_time = current_app.config.get("DEPLOY_TIME", 0)
    versioned = f"/* deploy:{deploy_time} */\n" + content
    return current_app.response_class(
        versioned,
        mimetype="application/javascript",
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )


@bp.route("/apple-touch-icon.png")
@bp.route("/apple-touch-icon-precomposed.png")
def apple_touch_icon():
    """iOS requests these root paths by default; serve the icon directly, no login or redirect."""
    return send_from_directory(
        os.path.join(current_app.static_folder, "icons"), "apple-touch-icon-v3.png", mimetype="image/png"
    )


@bp.route("/")
def index():
    if current_user.is_authenticated:
        return redirect(url_for("main.players"))
    return redirect(url_for("auth.login"))


@bp.route("/about")
def about():
    return render_template("main/about.html")


@bp.route("/players")
@login_required
def players():
    """The home screen: a read-only gameweek overview - pot size, who's opted in,
    and everyone's predictions/results once the gameweek locks (clock icons hide them
    before that). Entering predictions lives on its own screen (main.my_predictions),
    and the leaderboards on theirs (main.leaderboard) - see NOTES.md for why the
    old multi-page layout was retired in favour of these few focused screens.
    """
    gameweek = get_active_gameweek()
    fixtures = gameweek.fixtures.all() if gameweek is not None else []
    locked = gameweek is not None and gameweek.is_locked

    opted_in = is_opted_in(current_user, gameweek) if gameweek is not None else False
    opt_in_open = gameweek is not None and not locked and not opted_in
    opt_in_form = CSRFForm() if opt_in_open else None

    users = []
    if gameweek is not None:
        entrant_ids = {entry.user_id for entry in gameweek.entries.filter_by(opted_in=True)}
        users = [user for user in User.query.order_by(User.display_name.asc()).all() if user.id in entrant_ids]
        # The logged-in user's column always comes first, then everyone else
        # alphabetically (the query above already sorts by display_name).
        users.sort(key=lambda user: user.id != current_user.id)

    grid = build_grid(gameweek, users) if gameweek is not None else []

    standings = gameweek_leaderboard(gameweek) if gameweek is not None else []

    # All kick-off times for the gameweek, for the JS countdown - it works out which
    # match (if any) is currently in its live window and which is next purely from
    # these timestamps, see players.html.
    fixture_kickoffs = [f.kickoff_at.strftime("%Y-%m-%dT%H:%M:%SZ") for f in fixtures]

    has_live_fixtures = any(f.is_live for f in fixtures)
    live_fixture_ids = [f.id for f in fixtures if f.is_live]

    return render_template(
        "main/players.html",
        gameweek=gameweek,
        fixtures=fixtures,
        users=users,
        total_users=User.query.count(),
        grid=grid,
        locked=locked,
        avatars={user.id: _avatar(user) for user in users},
        totals={user.id: gameweek_points for user, gameweek_points, season_points in standings},
        opted_in=opted_in,
        opt_in_open=opt_in_open,
        opt_in_form=opt_in_form,
        stake_amount=gameweek.stake_amount if gameweek is not None else None,
        pot=gameweek_pot(len(users), gameweek.stake_amount) if gameweek is not None else None,
        fixture_kickoffs=fixture_kickoffs,
        has_live_fixtures=has_live_fixtures,
        live_fixture_ids=live_fixture_ids,
    )


def _completed_gameweek_rounds():
    """List of {"gameweek", "fixtures", "users", "grid", "totals", "winner"} dicts,
    one per COMPLETE gameweek (most recent first) - the read-only archive grid
    shared by main.history and the leaderboard's Results tab.
    """
    completed_gameweeks = (
        Gameweek.query.filter_by(status=GAMEWEEK_STATUS_COMPLETE).order_by(Gameweek.matchday.desc()).all()
    )

    rounds = []
    for gameweek in completed_gameweeks:
        fixtures = gameweek.fixtures.all()
        entrant_ids = {entry.user_id for entry in gameweek.entries.filter_by(opted_in=True)}
        users = [user for user in User.query.order_by(User.display_name.asc()).all() if user.id in entrant_ids]

        standings = [row for row in gameweek_leaderboard(gameweek) if row[0].id in entrant_ids]

        # Winner(s) are every opted-in entrant tied on the top score - the same
        # definition admin._notify_gameweek_winner uses for the result push, so the
        # two never disagree about who actually won (or that it was a tie).
        winner = None
        if standings:
            top_score = standings[0][1]
            names = [user.display_name for user, points, _season_points in standings if points == top_score]
            if len(names) == 1:
                winner = names[0]
            elif len(names) == 2:
                winner = f"{names[0]} & {names[1]}"
            else:
                winner = f"{', '.join(names[:-1])} & {names[-1]}"

        rounds.append({
            "gameweek": gameweek,
            "fixtures": fixtures,
            "users": users,
            "grid": build_grid(gameweek, users),
            "totals": {user.id: gameweek_points for user, gameweek_points, season_points in standings},
            "winner": winner,
        })

    return rounds


@bp.route("/history")
@login_required
def history():
    """Read-only archive of every COMPLETE gameweek, most recent first - each one
    browsable as the same predictions grid shown on the live players screen (see
    main.players), collapsed by default on the template side.
    """
    return render_template("main/history.html", rounds=_completed_gameweek_rounds())


@bp.route("/gameweek/opt-in", methods=["POST"])
@login_required
def gameweek_opt_in():
    """Opt the current user in to the active gameweek's pot - a one-way commitment.

    Open from gameweek publish until the (shared prediction/opt-in) deadline; once
    in, a player can't back out (and once locked, stakes are final regardless).
    """
    form = CSRFForm()
    if not form.validate_on_submit():
        abort(400)

    gameweek = get_active_gameweek()
    if gameweek is None or gameweek.is_locked:
        flash("Opt-in is closed for this gameweek.", "warning")
        return redirect(url_for("main.players"))

    entry = GameweekEntry.query.filter_by(user_id=current_user.id, gameweek_id=gameweek.id).first()
    if entry is None:
        entry = GameweekEntry(user_id=current_user.id, gameweek_id=gameweek.id, opted_in=True)
        db.session.add(entry)
    elif not entry.opted_in:
        entry.opted_in = True
    else:
        return redirect(url_for("main.players"))

    entry.updated_at = datetime.utcnow()
    db.session.commit()
    flash(f"You're in! £{gameweek.stake_amount:.2f} added to the pot for {gameweek.name}.", "success")
    return redirect(url_for("main.players"))


@bp.route("/dashboard")
@login_required
def dashboard():
    # Folded into the players home screen - keep the URL alive for old bookmarks/links.
    return redirect(url_for("main.players"))


def _stats_rows():
    """Per-user prediction accuracy across every COMPLETE gameweek: exact-score and
    correct-result counts, plus each user's best and worst single-gameweek points
    total. Only includes users who've made at least one prediction in a COMPLETE
    gameweek. Ordered by exact scores desc, then correct results desc, then name.
    """
    per_gameweek_points = (
        db.session.query(
            Prediction.user_id.label("user_id"),
            Fixture.gameweek_id.label("gameweek_id"),
            func.sum(Prediction.points).label("points"),
        )
        .join(Fixture, Fixture.id == Prediction.fixture_id)
        .join(Gameweek, Gameweek.id == Fixture.gameweek_id)
        .filter(Gameweek.status == GAMEWEEK_STATUS_COMPLETE)
        .group_by(Prediction.user_id, Fixture.gameweek_id)
        .subquery()
    )
    best_worst = (
        db.session.query(
            per_gameweek_points.c.user_id.label("user_id"),
            func.max(per_gameweek_points.c.points).label("best_gw"),
            func.min(per_gameweek_points.c.points).label("worst_gw"),
        )
        .group_by(per_gameweek_points.c.user_id)
        .subquery()
    )
    exact_counts = (
        db.session.query(
            Prediction.user_id.label("user_id"),
            func.count(Prediction.id).label("exact_scores"),
        )
        .join(Fixture, Fixture.id == Prediction.fixture_id)
        .join(Gameweek, Gameweek.id == Fixture.gameweek_id)
        .filter(Gameweek.status == GAMEWEEK_STATUS_COMPLETE, Prediction.points == POINTS_EXACT_SCORE)
        .group_by(Prediction.user_id)
        .subquery()
    )
    correct_counts = (
        db.session.query(
            Prediction.user_id.label("user_id"),
            func.count(Prediction.id).label("correct_results"),
        )
        .join(Fixture, Fixture.id == Prediction.fixture_id)
        .join(Gameweek, Gameweek.id == Fixture.gameweek_id)
        .filter(Gameweek.status == GAMEWEEK_STATUS_COMPLETE, Prediction.points == POINTS_CORRECT_RESULT)
        .group_by(Prediction.user_id)
        .subquery()
    )

    rows = (
        db.session.query(
            User,
            func.coalesce(exact_counts.c.exact_scores, 0).label("exact_scores"),
            func.coalesce(correct_counts.c.correct_results, 0).label("correct_results"),
            best_worst.c.best_gw,
            best_worst.c.worst_gw,
        )
        .join(best_worst, best_worst.c.user_id == User.id)
        .outerjoin(exact_counts, exact_counts.c.user_id == User.id)
        .outerjoin(correct_counts, correct_counts.c.user_id == User.id)
        .order_by(db.desc("exact_scores"), db.desc("correct_results"), User.display_name.asc())
        .all()
    )

    return [
        {
            "user": user,
            "exact_scores": exact_scores,
            "correct_results": correct_results,
            "best_gw": best_gw,
            "worst_gw": worst_gw,
        }
        for user, exact_scores, correct_results, best_gw, worst_gw in rows
    ]


@bp.route("/leaderboard")
@login_required
def leaderboard():
    """The dedicated leaderboard screen: this gameweek's pot standings (opted-in
    players only, with each one's financial result), the season-long table
    (cumulative points and running balance for everyone who's taken part), the
    full Results archive (every COMPLETE gameweek's predictions grid), and
    season-wide prediction accuracy stats.
    """
    gameweek = get_gameweek_for_leaderboard()

    return render_template(
        "main/leaderboard.html",
        gameweek=gameweek,
        # get_gameweek_for_leaderboard() already prefers the active gameweek, falling
        # back to the most recently completed one - matchday is its "GW<n>" number.
        current_gameweek_number=gameweek.matchday if gameweek is not None else None,
        financial_summary=gameweek_financial_summary(gameweek) if gameweek is not None else None,
        season_financial_rows=season_financial_table(),
        completed_gameweeks=_completed_gameweek_rounds(),
        stats_rows=_stats_rows(),
    )


def _live_pred_status(prediction, fixture):
    """Status string for a prediction against a live fixture's current score."""
    if prediction is None:
        return "no_pick"
    points = calculate_points(prediction, fixture)
    if points is None:
        return "pending"
    if points == POINTS_EXACT_SCORE:
        return "exact"
    if points == POINTS_CORRECT_RESULT:
        return "correct"
    return "wrong"


@bp.route("/live/<int:fixture_id>")
@login_required
def live_match(fixture_id):
    """Full-screen live match view: scoreboard + all players' predictions for this fixture.

    Accessible for any fixture in the active locked gameweek that is currently in-play
    or has finished.  The client-side JS handles the 30-minute post-FT countdown
    before auto-navigating back to the home screen.
    """
    fixture = Fixture.query.get_or_404(fixture_id)
    gameweek = get_active_gameweek()

    if gameweek is None or fixture.gameweek_id != gameweek.id or not gameweek.is_locked:
        return redirect(url_for("main.players"))
    if not (fixture.is_live or fixture.is_finished):
        return redirect(url_for("main.players"))

    all_fixtures = gameweek.fixtures.order_by(Fixture.kickoff_at).all()

    # Only currently-live fixtures appear in the swipe carousel / dots.
    live_fixtures = [f for f in all_fixtures if f.is_live]
    live_ids = [f.id for f in live_fixtures]
    current_idx = live_ids.index(fixture_id) if fixture_id in live_ids else -1
    prev_fixture_id = live_ids[current_idx - 1] if current_idx > 0 else None
    next_fixture_id = live_ids[current_idx + 1] if 0 <= current_idx < len(live_ids) - 1 else None

    entrant_ids = {entry.user_id for entry in gameweek.entries.filter_by(opted_in=True)}
    users = User.query.filter(User.id.in_(entrant_ids)).order_by(User.display_name.asc()).all()

    preds = {p.user_id: p for p in Prediction.query.filter_by(fixture_id=fixture_id)}
    pred_entries = [
        {
            "user": user,
            "prediction": preds.get(user.id),
            "status": _live_pred_status(preds.get(user.id), fixture),
        }
        for user in users
    ]

    return render_template(
        "main/live_match.html",
        fixture=fixture,
        gameweek=gameweek,
        pred_entries=pred_entries,
        live_ids=live_ids,
        current_idx=current_idx,
        prev_fixture_id=prev_fixture_id,
        next_fixture_id=next_fixture_id,
        home_crest=fixture.home_crest_url,
        away_crest=fixture.away_crest_url,
    )


@bp.route("/scores/live")
@login_required
def scores_live():
    """Lightweight JSON endpoint for pull-to-refresh and HT/FT auto-update on the home screen.

    Returns fixture scores for the active gameweek without requiring the caller to know the
    gameweek ID. Includes team names/crests so the client can re-render the fixture display
    in the correct live/FT format without a full page reload.
    """
    gameweek = get_active_gameweek()
    if gameweek is None or not gameweek.is_locked:
        return jsonify(fixtures=[], is_live_window=False, totals={})

    fixtures = gameweek.fixtures.all()
    has_live = any(f.is_live for f in fixtures)

    return jsonify(
        is_live_window=has_live,
        fixtures=[
            {
                "id": fixture.id,
                "status": fixture.status,
                "is_live": fixture.is_live,
                "is_finished": fixture.is_finished,
                "kickoff_at": fixture.kickoff_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "home_score": fixture.home_score,
                "away_score": fixture.away_score,
                "home_team": fixture.home_short_name or fixture.home_team,
                "away_team": fixture.away_short_name or fixture.away_team,
                "home_crest": fixture.home_crest_url,
                "away_crest": fixture.away_crest_url,
                "minute": fixture.current_minute,
                "injury_time": fixture.current_injury_time,
            }
            for fixture in fixtures
        ],
        # Live-scored points can move during a match - sent so the players grid's
        # per-user totals stay current on every refresh, not just at page load.
        totals={str(user.id): gameweek_points for user, gameweek_points, season_points in gameweek_leaderboard(gameweek)},
    )


@bp.route("/notifications")
@login_required
def notifications():
    items = (
        Notification.query.filter_by(user_id=current_user.id)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .all()
    )
    return render_template("main/inbox.html", notifications=items)


@bp.route("/notifications/unread-count")
@login_required
def notifications_unread_count():
    return jsonify(count=Notification.query.filter_by(user_id=current_user.id, read_at=None).count())


@bp.route("/notifications/settings")
@login_required
def notification_settings():
    return render_template(
        "main/notifications.html",
        vapid_public_key=os.environ.get("VAPID_PUBLIC_KEY", ""),
        push_diag=push_diag_enabled(),
    )


@bp.route("/notifications/<int:notification_id>")
@login_required
def notification_detail(notification_id):
    notification = Notification.query.filter_by(id=notification_id, user_id=current_user.id).first_or_404()
    if notification.read_at is None:
        notification.read_at = datetime.utcnow()
        db.session.commit()
    return render_template("main/notification_detail.html", notification=notification)


@bp.route("/push/subscribe", methods=["POST"])
@login_required
def push_subscribe():
    data = request.get_json(silent=True) or {}
    endpoint = data.get("endpoint")
    p256dh = data.get("p256dh")
    auth = data.get("auth")
    if not endpoint or not p256dh or not auth:
        abort(400, description="Missing endpoint, p256dh or auth.")

    subscription = PushSubscription.query.filter_by(endpoint=endpoint).first()
    if subscription is None:
        subscription = PushSubscription(endpoint=endpoint, user_id=current_user.id)
        db.session.add(subscription)
    subscription.user_id = current_user.id
    subscription.p256dh = p256dh
    subscription.auth = auth
    db.session.commit()
    return jsonify(status="subscribed")


def push_diag_enabled():
    """TEMP diagnostic: on everywhere except the production Railway service."""
    return not os.environ.get("RAILWAY_SERVICE_NAME", "").endswith("-prod")


@bp.route("/push/diag", methods=["POST"])
@login_required
def push_diag():
    """TEMP diagnostic ("Check subscription" on the settings page): compare the subscription
    the phone holds with the stored row. Returns match flags, lengths and the row id only;
    never a key value or an endpoint."""
    if not push_diag_enabled():
        abort(404)
    data = request.get_json(silent=True) or {}
    keys = data.get("keys") or {}
    posted_p256dh = keys.get("p256dh") or ""
    posted_auth = keys.get("auth") or ""
    row = PushSubscription.query.filter_by(endpoint=data.get("endpoint") or "").first()
    return jsonify(
        found=row is not None,
        row_id=row.id if row else None,
        p256dh_match=bool(row) and row.p256dh == posted_p256dh,
        auth_match=bool(row) and row.auth == posted_auth,
        posted_lengths={"p256dh": len(posted_p256dh), "auth": len(posted_auth)},
        stored_lengths={"p256dh": len(row.p256dh), "auth": len(row.auth)} if row else None,
    )


@bp.route("/push/unsubscribe", methods=["POST"])
@login_required
def push_unsubscribe():
    data = request.get_json(silent=True) or {}
    endpoint = data.get("endpoint")
    if endpoint:
        PushSubscription.query.filter_by(endpoint=endpoint, user_id=current_user.id).delete()
        db.session.commit()
    return jsonify(status="unsubscribed")
