import json

import pytest

from tests.test_predictor_paste import env, _login  # noqa: F401

KEYS = {"p256dh": "P" * 87, "auth": "A" * 22}


def _store(app, user_id):
    from app.extensions import db
    from app.models import PushSubscription

    with app.app_context():
        PushSubscription.query.delete()
        row = PushSubscription(user_id=user_id, endpoint="https://push.example.invalid/abc", p256dh=KEYS["p256dh"], auth=KEYS["auth"])
        db.session.add(row)
        db.session.commit()
        return row.id


def _post(client, keys, endpoint="https://push.example.invalid/abc"):
    return client.post("/push/diag", data=json.dumps({"endpoint": endpoint, "keys": keys}),
                       content_type="application/json")


def test_match_and_mismatch(env, monkeypatch):  # noqa: F811
    monkeypatch.delenv("RAILWAY_SERVICE_NAME", raising=False)
    app, ids = env
    row_id = _store(app, ids["admin"])
    client = _login(app, "admin")

    ok = _post(client, KEYS).get_json()
    assert ok["found"] and ok["row_id"] == row_id and ok["p256dh_match"] and ok["auth_match"]
    assert ok["posted_lengths"] == ok["stored_lengths"] == {"p256dh": 87, "auth": 22}

    bad = _post(client, {"p256dh": "P" * 86 + "Q", "auth": "A" * 21}).get_json()
    assert bad["found"] and bad["p256dh_match"] is False and bad["auth_match"] is False
    assert bad["posted_lengths"]["auth"] == 21 and bad["stored_lengths"]["auth"] == 22

    missing = _post(client, KEYS, endpoint="https://push.example.invalid/other").get_json()
    assert missing["found"] is False and missing["row_id"] is None


def test_response_never_contains_keys_or_endpoint(env, monkeypatch):  # noqa: F811
    monkeypatch.delenv("RAILWAY_SERVICE_NAME", raising=False)
    app, ids = env
    _store(app, ids["admin"])
    body = _post(_login(app, "admin"), KEYS).get_data(as_text=True)
    assert KEYS["p256dh"] not in body and KEYS["auth"] not in body and "example.invalid" not in body


def test_route_requires_login_and_is_off_in_production(env, monkeypatch):  # noqa: F811
    app, ids = env
    monkeypatch.delenv("RAILWAY_SERVICE_NAME", raising=False)
    assert _post(app.test_client(), KEYS).status_code == 302  # redirected to login
    page = _login(app, "admin").get("/notifications/settings").get_data(as_text=True)
    assert "Check subscription" in page
    monkeypatch.setenv("RAILWAY_SERVICE_NAME", "worldcuppredictions-prod")
    client = _login(app, "admin")
    assert _post(client, KEYS).status_code == 404
    assert "Check subscription" not in client.get("/notifications/settings").get_data(as_text=True)
