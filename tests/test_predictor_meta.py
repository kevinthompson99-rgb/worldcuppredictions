from datetime import datetime
from types import SimpleNamespace

import pytest

from app.blueprints import predictor as pbp
from tests.test_predictor_paste import env, _login  # noqa: F401

NB = " "
SAT, FRI = datetime(2026, 12, 12, 15, 0), datetime(2026, 12, 11, 20, 0)  # GMT in December


def _setup(app, ids, kickoffs, odds=((1.80, 3.20, 5.00), (2.0, 3.5, 4.0), None)):
    from app.extensions import db
    from app.models import Fixture, PredictorOdds

    with app.app_context():
        PredictorOdds.query.delete()
        for fid, ko, o in zip(ids["fixtures"], kickoffs, odds):
            db.session.get(Fixture, fid).kickoff_at = ko
            if o:
                db.session.add(PredictorOdds(fixture_id=fid, home_odds=o[0], draw_odds=o[1], away_odds=o[2],
                                             over25_odds=1.9, under25_odds=1.95, bookmaker_count=3))
        db.session.commit()


def test_grid_renders_odds_line_with_tag_and_unavailable_text(env):  # noqa: F811
    app, ids = env
    _setup(app, ids, [SAT, SAT, SAT])
    html = _login(app, "admin").get("/admin/predictor/").get_data(as_text=True)
    assert f"HW 1.80{NB}{NB}D 3.20{NB}{NB}AW 5.00" in html
    assert 'Sat 15:00&nbsp;&nbsp;</span>' in html
    assert html.count("Odds not yet available") == 2  # the no-odds fixture: meta line and body cell
    assert "Sat 12 Dec" not in html  # the old date/time line is gone from the Predictor grid


def test_partial_odds_show_dashes_and_none_shows_unavailable():
    fx = SimpleNamespace(kickoff_at=SAT)
    partial = pbp._meta_line(fx, SimpleNamespace(home_odds=1.8, draw_odds=None, away_odds=5.0), "Sat 15:00")
    assert partial["odds"] == f"HW 1.80{NB}{NB}D –{NB}{NB}AW 5.00"
    nothing = pbp._meta_line(fx, SimpleNamespace(home_odds=None, draw_odds=None, away_odds=None), "Sat 15:00")
    assert nothing == {"tag": "", "odds": "Odds not yet available", "odd": False}
    assert pbp._meta_line(fx, None, "Sat 15:00")["odds"] == "Odds not yet available"


def test_full_layout_tags_every_row_and_marks_the_odd_one(env):  # noqa: F811
    app, ids = env
    _setup(app, ids, [FRI, SAT, SAT])
    html = _login(app, "admin").get("/admin/predictor/").get_data(as_text=True)
    assert 'data-odd="1">Fri 20:00&nbsp;&nbsp;</span>' in html
    assert html.count('data-odd="0">Sat 15:00') == 1  # the other fixture with odds; the third has none


def test_odd_only_layout_tags_just_the_friday_fixture(env, monkeypatch):  # noqa: F811
    app, ids = env
    _setup(app, ids, [FRI, SAT, SAT], odds=((1.8, 3.2, 5.0), (2.0, 3.5, 4.0), (2.5, 3.3, 2.9)))
    monkeypatch.setattr(pbp, "META_LAYOUT", "odd_only")
    html = _login(app, "admin").get("/admin/predictor/").get_data(as_text=True)
    assert html.count('<span class="js-ko-tag"') == 1
    assert "Fri 20:00" in html and "Sat 15:00" not in html


def test_fixture_detail_shows_full_kickoff_under_title(env):  # noqa: F811
    app, ids = env
    _setup(app, ids, [SAT, SAT, SAT])
    html = _login(app, "admin").get(f"/admin/predictor/fixture/{ids['fixtures'][0]}").get_data(as_text=True)
    assert "Sat 12 Dec, 15:00 GMT" in html
    assert html.index("Sat 12 Dec, 15:00 GMT") < html.index("conviction") < html.index("Home Win")


def test_players_home_grid_still_shows_date_and_time(env):  # noqa: F811
    app, ids = env
    _setup(app, ids, [SAT, SAT, SAT])
    html = _login(app, "admin").get("/players").get_data(as_text=True)
    assert "Sat 12 Dec, 15:00 GMT" in html
    assert "HW 1.80" not in html


def test_grid_has_no_explainer_line_and_detail_page_carries_it(env):  # noqa: F811
    app, ids = env
    _setup(app, ids, [SAT, SAT, SAT])
    client = _login(app, "admin")
    grid = client.get("/admin/predictor/").get_data(as_text=True)
    assert "chance of that exact final score" not in grid
    assert "js-ko-tag" in grid
    assert "tag.style.display" not in grid  # the old script that dropped kick-off tags is gone
    detail = client.get(f"/admin/predictor/fixture/{ids['fixtures'][0]}").get_data(as_text=True)
    assert "chance of that exact final score" in detail
