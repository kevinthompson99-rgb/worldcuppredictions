import os


def _normalize_db_url(url: str) -> str:
    """Normalize Railway/Heroku-style URLs for SQLAlchemy + psycopg v3.

    Those platforms hand out `postgres://...` URLs, but SQLAlchemy requires the
    `postgresql://` scheme. We also pin the driver to `+psycopg` (psycopg v3, installed
    as `psycopg[binary]`) explicitly - the bare `postgresql://` scheme resolves to
    psycopg2 by default, which fails on Railway with `ImportError: libpq.so.5: cannot
    open shared object file` because it dynamically links against a system libpq that
    isn't present in the runtime image. psycopg v3's binary wheel bundles libpq instead.
    """
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql://", 1)
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


def _load_secret_key() -> str:
    """Read SECRET_KEY from the environment; only local development may fall back."""
    key = os.environ.get("SECRET_KEY")
    if key:
        return key
    local_dev = (
        os.environ.get("FLASK_ENV") == "development"
        or os.environ.get("DEBUG", "").lower() in ("1", "true")
        or os.environ.get("FLASK_DEBUG", "").lower() in ("1", "true")
    )
    if local_dev:
        return "dev-secret-key-change-me"
    raise RuntimeError(
        "SECRET_KEY environment variable is not set. Set it before starting the app "
        "(for local development only, set FLASK_ENV=development or DEBUG=1)."
    )


class Config:
    SECRET_KEY = _load_secret_key()

    SQLALCHEMY_DATABASE_URI = _normalize_db_url(
        os.environ.get("DATABASE_URL", "sqlite:///" + os.path.join(os.getcwd(), "app.db"))
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # CSRF tokens are tied to the session cookie, so no separate expiry: the default
    # 1 hour limit broke forms left open in the installed PWA.
    WTF_CSRF_TIME_LIMIT = None

    # football-data.org API
    FOOTBALL_DATA_API_KEY = os.environ.get("FOOTBALL_DATA_API_KEY")
    FOOTBALL_DATA_BASE_URL = "https://api.football-data.org/v4"
    PREMIER_LEAGUE_COMPETITION_CODE = "PL"
    # The season a fixture list "starts" in, e.g. 2026 for the 2026/27 season. Bump this
    # (via env var) at the start of each new season rather than editing code.
    PL_SEASON_YEAR = int(os.environ.get("PL_SEASON_YEAR", "2026"))

    # Superuser, created/updated automatically on startup via `flask seed-admin`
    ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME")
    ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL")
    ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD")

    # Scoring
    POINTS_CORRECT_RESULT = 6
    POINTS_EXACT_SCORE = 16

    # Live polling window: from N minutes before the day's earliest kick-off to
    # (assumed match duration + M minutes) after the day's latest kick-off.
    LIVE_POLL_PRE_KICKOFF_MINUTES = 15
    LIVE_POLL_POST_FINAL_MINUTES = 30
    LIVE_POLL_ASSUMED_MATCH_MINUTES = 105  # 90 minutes + stoppage time/breaks, per spec
    LIVE_POLL_INTERVAL_SECONDS = 30

    # Outside live windows, a lightweight daily sync runs once at this UTC hour.
    DAILY_SYNC_HOUR_UTC = 6
    DAILY_SYNC_MINUTE_UTC = 0

    # Seasonal Christmas tree on the post-login splash (app/templates/auth/_xmas_tree.html).
    # Shows from 1 Dec up to and including XMAS_TREE_UNTIL, then hides itself - no
    # deploy needed. Set XMAS_TREE_ENABLED=false to switch it off early.
    XMAS_TREE_ENABLED = os.environ.get("XMAS_TREE_ENABLED", "true").lower() == "true"
    XMAS_TREE_UNTIL = os.environ.get("XMAS_TREE_UNTIL", "2027-01-06")

    # Set to "false" to disable the background scheduler entirely (e.g. for one-off scripts/tests).
    ENABLE_SCHEDULER = os.environ.get("ENABLE_SCHEDULER", "true").lower() == "true"

    # Prediction lock window
    PREDICTION_LOCK_MINUTES_BEFORE_KICKOFF = 5

    # Web Push (VAPID) - see app/push.py and scripts/generate_vapid_keys.py. Not set
    # locally by default; send_push()/main.notifications degrade gracefully when unset.
    VAPID_PUBLIC_KEY = os.environ.get("VAPID_PUBLIC_KEY")
    VAPID_PRIVATE_KEY = os.environ.get("VAPID_PRIVATE_KEY")
    VAPID_CLAIMS_EMAIL = os.environ.get("VAPID_CLAIMS_EMAIL")
