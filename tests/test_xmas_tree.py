from datetime import date

import app.seasonal
from app.seasonal import xmas_tree_showing
from tests.test_predictor_paste import env  # noqa: F401


def test_window():
    until = "2027-01-06"
    assert not xmas_tree_showing(date(2026, 11, 30), True, until)
    assert xmas_tree_showing(date(2026, 12, 1), True, until)
    assert xmas_tree_showing(date(2027, 1, 6), True, until)
    assert not xmas_tree_showing(date(2027, 1, 7), True, until)
    assert not xmas_tree_showing(date(2026, 12, 25), False, until)
    # An end date in December means a December-only window.
    assert xmas_tree_showing(date(2026, 12, 31), True, "2026-12-31")
    assert not xmas_tree_showing(date(2027, 1, 1), True, "2026-12-31")


def test_login_splash_includes_tree_only_when_showing(env, monkeypatch):  # noqa: F811
    app_, _ = env
    client = app_.test_client()

    monkeypatch.setattr(app.seasonal, "xmas_tree_showing", lambda *a: True)
    html = client.get("/auth/login").get_data(as_text=True)
    assert 'class="xmas-tree"' in html
    splash = html[html.index('id="login-splash"'):]
    assert splash.index('class="xmas-tree"') < splash.index('class="login-splash-logo"')

    monkeypatch.setattr(app.seasonal, "xmas_tree_showing", lambda *a: False)
    assert "xmas-tree" not in client.get("/auth/login").get_data(as_text=True)
