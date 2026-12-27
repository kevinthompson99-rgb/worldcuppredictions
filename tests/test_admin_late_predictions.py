from datetime import datetime, timedelta

import pytest


@pytest.fixture()
def env():
    from app import create_app
    from app.extensions import db
    from app.models import Fixture, Gameweek, GameweekEntry, Prediction, User

    app = create_app()
    app.config["WTF_CSRF_ENABLED"] = False
    with app.app_context():
        for table in (Prediction, GameweekEntry, Fixture, Gameweek):
            table.query.delete()
        User.query.filter(User.username != "admin").delete()
        late = User(username="late", display_name="Late")
        late.set_password("password1")
        db.session.add(late)
        gw = Gameweek(matchday=1, name="Gameweek 1", status="ACTIVE", force_locked=True)
        db.session.add(gw)
        db.session.flush()
        f = Fixture(external_id=950, gameweek_id=gw.id, home_team="A", away_team="B",
                    kickoff_at=datetime.utcnow() - timedelta(days=1), status="FINISHED",
                    home_score=2, away_score=1)
        db.session.add(f)
        db.session.commit()
        ids = {"gw": gw.id, "fixture": f.id, "late": late.id}
    yield app, ids


def _admin(app):
    client = app.test_client()
    client.post("/auth/login", data={"username": "admin", "password": "password1"})
    return client


def test_admin_can_enter_late_prediction_opt_in_and_score_it(env):
    app, ids = env
    client = _admin(app)
    response = client.post(
        f"/admin/users/{ids['late']}/predictions",
        data={f"home_{ids['fixture']}": "2", f"away_{ids['fixture']}": "1", "opted_in": "1", "opted_in_present": "1"},
    )
    assert response.status_code == 302
    with app.app_context():
        from app.finance import is_opted_in
        from app.models import Gameweek, Prediction, User

        prediction = Prediction.query.filter_by(user_id=ids["late"], fixture_id=ids["fixture"]).one()
        assert (prediction.predicted_home, prediction.predicted_away) == (2, 1)
        assert prediction.points == 16  # scored immediately, not on the next sync
        assert is_opted_in(User.query.get(ids["late"]), Gameweek.query.get(ids["gw"]))


def test_unticking_pot_box_leaves_user_out(env):
    app, ids = env
    client = _admin(app)
    client.post(
        f"/admin/users/{ids['late']}/predictions",
        data={f"home_{ids['fixture']}": "0", f"away_{ids['fixture']}": "0", "opted_in_present": "1"},
    )
    with app.app_context():
        from app.finance import is_opted_in
        from app.models import Gameweek, User

        assert not is_opted_in(User.query.get(ids["late"]), Gameweek.query.get(ids["gw"]))
    page = client.get(f"/admin/users/{ids['late']}/predictions").get_data(as_text=True)
    assert "has locked" in page and "isn't in this gameweek's pot" in page
