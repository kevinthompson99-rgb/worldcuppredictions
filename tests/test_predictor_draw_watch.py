import pytest

from app.predictor import model
from tests.test_predictor_paste import env, _login, _preds  # noqa: F401


@pytest.mark.parametrize("gap,draw,expected", [
    (0.0999, 0.30, True), (0.10, 0.30, False), (0.0, 0.2799, False), (0.0, 0.28, True), (0.0, 0.40, True),
])
def test_draw_watch_boundaries(gap, draw, expected):
    p_home = 0.36 + gap
    assert model.is_draw_watch(p_home, draw, 0.36) is expected
    assert model.is_draw_watch(0.36, draw, p_home) is expected  # symmetric


def test_constants():
    assert model.DRAW_WATCH_MAX_GAP == 0.10 and model.DRAW_WATCH_MIN_DRAW == 0.28


def test_draw_watch_takes_precedence_over_every_band():
    # Pure-function check. Realistic odds can only be Light inside the draw-watch zone
    # (a Medium or Strong side leaves too small a gap-to-draw), so the Strong and Medium
    # cases use probabilities that would not come from the model.
    assert model.conviction_display("HW", 0.40, 0.30, 0.34) == "draw"      # Light
    assert model.conviction_display("HW", 0.55, 0.30, 0.50) == "draw"      # Medium
    assert model.conviction_display("HW", 0.66, 0.30, 0.60) == "draw"      # Strong
    # Outside the zone the band is unchanged.
    assert model.conviction_display("HW", 0.66, 0.20, 0.14) == "strong"
    assert model.conviction_display("AW", 0.20, 0.25, 0.55) == "medium"
    assert model.conviction_display("HW", 0.40, 0.27, 0.33) == "light"


# Low-scoring even fixture: the model's own draw probability (not the bookmaker's) is >= 0.28.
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
    assert re.search(r"Draw watch</span>: leaning (HW|AW) 36%, draw 29%", detail)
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
    assert model.is_draw_watch(snap_result["p_home"], snap_result["p_draw"], snap_result["p_away"])
    client = _login(app, "admin")
    client.post("/admin/predictor/paste/confirm", data={"gameweek_id": ids["gw"]})
    assert _preds(app, ids["admin"])[ids["fixtures"][0]] == model.proposed_score(snap_result)
