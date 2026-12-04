import pytest

from app.predictor import model
from tests.test_predictor_paste import env, _login  # noqa: F401  (shared fixtures)


@pytest.mark.parametrize("p,band", [
    (0.4999, "light"), (0.50, "medium"), (0.6499, "medium"), (0.65, "strong"), (0.90, "strong"),
])
def test_band_boundaries_for_both_sides(p, band):
    assert model.conviction_band("HW", p, 0.1) == band
    assert model.conviction_band("AW", 0.1, p) == band


def test_band_uses_the_predicted_sides_probability():
    # Home probability is high but the predicted side is AW: only p_away counts.
    assert model.conviction_band("AW", 0.9, 0.3) == "light"


def test_thresholds_are_named_constants():
    assert model.CONVICTION_STRONG == 0.65 and model.CONVICTION_MEDIUM == 0.50


# (home, draw, away, expected band, expected side)
CASES = [
    (1.31, 5.96, 8.31, "strong", "HW"),
    (8.31, 5.96, 1.31, "strong", "AW"),
    (1.95, 3.6, 4.2, "medium", "HW"),
    (3.1, 3.3, 2.2, "light", "AW"),
]


@pytest.mark.parametrize("h,d,a,band,side", CASES)
def test_pages_render_band_class(env, h, d, a, band, side):  # noqa: F811
    from app.models import PredictorOdds

    app, ids = env
    with app.app_context():
        from app.extensions import db
        PredictorOdds.query.delete()
        db.session.add(PredictorOdds(fixture_id=ids["fixtures"][0], home_odds=h, draw_odds=d, away_odds=a,
                                     over25_odds=1.8, under25_odds=2.0, bookmaker_count=3))
        db.session.commit()
    client = _login(app, "admin")

    index = client.get("/admin/predictor/").get_data(as_text=True)
    assert f'predictor-pct predictor-side conv-{band}">{side}<' in index
    # Exactly one predicted row has odds, so no other band class is rendered on a label.
    for other in {"strong", "medium", "light"} - {band}:
        assert f'predictor-side conv-{other}"' not in index

    detail = client.get(f"/admin/predictor/fixture/{ids['fixtures'][0]}").get_data(as_text=True)
    assert f"{band.capitalize()} conviction" in detail
    assert f'predictor-detail-side conv-{band}">{side}<' in detail
    assert detail.index("conviction") < detail.index("Home Win")
