import pytest

from app.predictor import model
from tests.test_predictor_paste import env, _login, _preds  # noqa: F401


def _odds_for(gap, q_draw):
    """Odds whose normalised 1X2 probabilities have the given home-away gap and draw."""
    rest = 1 - q_draw
    q_home, q_away = (rest + gap) / 2, (rest - gap) / 2
    return 1 / q_home, 1 / q_draw, 1 / q_away


@pytest.mark.parametrize("gap,q_draw,expected", [
    (0.0999, 0.30, True), (0.10, 0.30, False), (0.0, 0.2799, False), (0.0, 0.28, True), (0.0, 0.40, True),
])
def test_draw_watch_boundaries_from_odds(gap, q_draw, expected):
    h, d, a = _odds_for(gap, q_draw)
    assert model.is_draw_watch(h, d, a) is expected
    assert model.is_draw_watch(a, d, h) is expected  # symmetric


def test_draw_watch_example_and_missing_odds():
    assert model.is_draw_watch(2.8, 3.0, 2.8) is True
    assert round(model.market_probabilities(2.8, 3.0, 2.8)[1], 3) == 0.318
    assert model.is_draw_watch(None, 3.0, 2.8) is False
    assert model.is_draw_watch(2.8, None, 2.8) is False
    assert model.is_draw_watch(2.8, 3.0, None) is False
    assert model.is_draw_watch(0, 3.0, 2.8) is False


def test_constants():
    assert model.DRAW_WATCH_MAX_GAP == 0.10 and model.DRAW_WATCH_MIN_DRAW == 0.28


def test_draw_watch_overrides_light_and_leaves_other_bands_alone():
    assert model.conviction_display("HW", 0.40, 0.34, 2.8, 3.0, 2.8) == "draw"  # Light predicted side
    assert model.conviction_display("HW", 0.40, 0.34, 2.0, 3.5, 4.0) == "light"
    assert model.conviction_display("HW", 0.66, 0.14, 1.3, 6.0, 8.3) == "strong"
    assert model.conviction_display("AW", 0.20, 0.55, 4.0, 3.6, 1.9) == "medium"
    assert model.conviction_display("HW", 0.40, 0.34, None, 3.0, 2.8) == "light"  # missing odds


EVEN = (2.8, 3.0, 2.8, 2.1, 1.7)


def _set_odds(app, ids, odds):
    from app.extensions import db
    from app.models import PredictorOdds

    with app.app_context():
        PredictorOdds.query.delete()
        db.session.add(PredictorOdds(fixture_id=ids["fixtures"][0], home_odds=odds[0], draw_odds=odds[1],
                                     away_odds=odds[2], over25_odds=odds[3] if len(odds) > 3 else 1.9,
                                     under25_odds=odds[4] if len(odds) > 4 else 1.95, bookmaker_count=3))
        db.session.commit()


def test_grid_and_detail_render_draw_watch(env):  # noqa: F811
    app, ids = env
    _set_odds(app, ids, EVEN)
    client = _login(app, "admin")
    grid = client.get("/admin/predictor/").get_data(as_text=True)
    assert 'predictor-side conv-draw">DR<' in grid
    detail = client.get(f"/admin/predictor/fixture/{ids['fixtures'][0]}").get_data(as_text=True)
    import re
    assert re.search(r"Draw watch</span>: leaning (HW|AW) 36%, draw 32%", detail)
    assert 'predictor-detail-side conv-draw' in detail
    assert detail.index("Draw watch") < detail.index("Home Win")


def test_non_draw_fixture_does_not_show_dr(env):  # noqa: F811
    app, ids = env
    _set_odds(app, ids, (1.31, 5.96, 8.31))
    grid = _login(app, "admin").get("/admin/predictor/").get_data(as_text=True)
    assert ">DR<" not in grid and 'predictor-side conv-strong">HW<' in grid


def test_paste_unchanged_for_draw_watch_fixture(env):  # noqa: F811
    app, ids = env
    _set_odds(app, ids, EVEN)
    snap_result = model.predict(*EVEN)
    assert model.is_draw_watch(*EVEN[:3])
    client = _login(app, "admin")
    client.post("/admin/predictor/paste/confirm", data={"gameweek_id": ids["gw"]})
    assert _preds(app, ids["admin"])[ids["fixtures"][0]] == model.proposed_score(snap_result)
