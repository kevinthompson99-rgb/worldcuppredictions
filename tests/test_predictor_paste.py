from datetime import datetime, timedelta

import pytest

from app.predictor import model


# ---- model helpers (no database) ----

def test_best_named_index_prefers_highest_unrounded_and_ties_go_first():
    assert model.best_named_index([0.10, 0.20, 0.15]) == 1
    # Same rounded percentage (14%), different unrounded values: the larger wins.
    assert model.best_named_index([0.1449, 0.1451, 0.10]) == 1
    # Exact tie: earlier SCORELINES entry wins.
    assert model.best_named_index([0.2, 0.2, 0.1]) == 0
    assert model.best_named_index([0.1, 0.2, 0.2]) == 1


def test_proposed_score_home_and_mirrored_away():
    home = model.predict(1.31, 5.96, 8.31, 1.35, 3.13)
    away = model.predict(8.31, 5.96, 1.31, 1.35, 3.13)
    h = model.proposed_score(home)
    a = model.proposed_score(away)
    assert h[0] > h[1]
    assert a == (h[1], h[0])


def test_gold_matches_pasted_score():
    result = model.predict(2.6, 3.2, 2.6)
    index = model.best_named_index(result["raw_named"])
    assert model.proposed_score(result) == result["scorelines"][index]


# ---- routes ----

@pytest.fixture()
def env():
    from app import create_app
    from app.extensions import db
    from app.models import Fixture, Gameweek, GameweekEntry, Prediction, PredictorOdds, User

    app = create_app()
    app.config["WTF_CSRF_ENABLED"] = False
    with app.app_context():
        for table in (Prediction, PredictorOdds, GameweekEntry, Fixture, Gameweek):
            table.query.delete()
        User.query.filter(User.username != "admin").delete()
        admin = User.query.filter_by(username="admin").first()
        other = User(username="other", display_name="Other")
        other.set_password("password1")
        plain = User(username="plain", display_name="Plain")
        plain.set_password("password1")
        db.session.add_all([other, plain])
        gw = Gameweek(matchday=1, name="Gameweek 1", status="ACTIVE")
        db.session.add(gw)
        db.session.flush()
        base = datetime.utcnow() + timedelta(days=3)
        fixtures = []
        for i, (h, a) in enumerate([("A", "B"), ("C", "D"), ("E", "F")]):
            f = Fixture(external_id=900 + i, gameweek_id=gw.id, home_team=h, away_team=a,
                        kickoff_at=base + timedelta(hours=i), status="TIMED")
            db.session.add(f)
            fixtures.append(f)
        db.session.flush()
        # Fixture 0: strong home favourite. Fixture 1: strong away favourite. Fixture 2: no odds.
        db.session.add(PredictorOdds(fixture_id=fixtures[0].id, home_odds=1.31, draw_odds=5.96, away_odds=8.31,
                                     over25_odds=1.35, under25_odds=3.13, bookmaker_count=5))
        db.session.add(PredictorOdds(fixture_id=fixtures[1].id, home_odds=8.31, draw_odds=5.96, away_odds=1.31,
                                     over25_odds=1.35, under25_odds=3.13, bookmaker_count=5))
        db.session.add(GameweekEntry(user_id=admin.id, gameweek_id=gw.id, opted_in=True))
        db.session.commit()
        ids = {"gw": gw.id, "fixtures": [f.id for f in fixtures], "admin": admin.id, "other": other.id}
    yield app, ids


def _login(app, username):
    client = app.test_client()
    client.post("/auth/login", data={"username": username, "password": "password1"})
    return client


def _preds(app, user_id):
    from app.models import Prediction

    with app.app_context():
        return {p.fixture_id: (p.predicted_home, p.predicted_away)
                for p in Prediction.query.filter_by(user_id=user_id)}


def _confirm(client, ids, overwrite=False):
    data = {"gameweek_id": ids["gw"]}
    if overwrite:
        data["overwrite"] = "1"
    return client.post("/admin/predictor/paste/confirm", data=data)


def test_non_admin_gets_403(env):
    app, ids = env
    client = _login(app, "plain")
    assert client.post("/admin/predictor/paste", data={"gameweek_id": ids["gw"]}).status_code == 403
    assert _confirm(client, ids).status_code == 403
    assert _preds(app, ids["admin"]) == {}


def test_preview_writes_nothing_and_lists_rows(env):
    app, ids = env
    client = _login(app, "admin")
    response = client.post("/admin/predictor/paste", data={"gameweek_id": ids["gw"]})
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "No odds, skipped" in html and "Overwrite my existing predictions" in html
    assert _preds(app, ids["admin"]) == {}


def test_fill_empty_writes_proposed_and_mirrors_away(env):
    app, ids = env
    client = _login(app, "admin")
    assert _confirm(client, ids).status_code == 302
    preds = _preds(app, ids["admin"])
    f0, f1, f2 = ids["fixtures"]
    assert f2 not in preds
    assert preds[f0][0] > preds[f0][1]
    assert preds[f1] == (preds[f0][1], preds[f0][0])


def test_existing_kept_by_default_and_replaced_with_overwrite(env):
    from app.extensions import db
    from app.models import Prediction

    app, ids = env
    f0, f1, _ = ids["fixtures"]
    with app.app_context():
        db.session.add(Prediction(user_id=ids["admin"], fixture_id=f0, predicted_home=9, predicted_away=9))
        db.session.commit()
    client = _login(app, "admin")
    _confirm(client, ids)
    preds = _preds(app, ids["admin"])
    assert preds[f0] == (9, 9) and f1 in preds
    _confirm(client, ids, overwrite=True)
    assert _preds(app, ids["admin"])[f0] != (9, 9)


def test_locked_round_writes_nothing(env):
    from app.extensions import db
    from app.models import Gameweek

    app, ids = env
    with app.app_context():
        db.session.get(Gameweek, ids["gw"]).force_locked = True
        db.session.commit()
    client = _login(app, "admin")
    _confirm(client, ids, overwrite=True)
    assert _preds(app, ids["admin"]) == {}
    html = client.post("/admin/predictor/paste", data={"gameweek_id": ids["gw"]}).get_data(as_text=True)
    assert "locked" in html and "Confirm" not in html


def test_not_active_round_writes_nothing(env):
    from app.extensions import db
    from app.models import Gameweek

    app, ids = env
    with app.app_context():
        db.session.get(Gameweek, ids["gw"]).status = "DRAFT"
        db.session.commit()
    _confirm(_login(app, "admin"), ids)
    assert _preds(app, ids["admin"]) == {}


def test_only_admins_own_rows_change(env):
    from app.extensions import db
    from app.models import Prediction

    app, ids = env
    f0 = ids["fixtures"][0]
    with app.app_context():
        db.session.add(Prediction(user_id=ids["other"], fixture_id=f0, predicted_home=3, predicted_away=3))
        db.session.commit()
    _confirm(_login(app, "admin"), ids, overwrite=True)
    assert _preds(app, ids["other"]) == {f0: (3, 3)}
    assert len(_preds(app, ids["admin"])) == 2
