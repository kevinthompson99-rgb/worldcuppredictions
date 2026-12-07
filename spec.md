# LEPREM — Spec

A Premier League 2026/27 score-prediction game for a private friend group. Players predict
exact scores for each gameweek's fixtures, earn points, and compete for a weekly cash pot
plus a season-long leaderboard. This document describes the system as built (verified
against the `dev` branch, Dec 2026). For the history of how it got here, including the
World Cup 2026 predecessor app, see `NOTES.md` (mostly historical; where it disagrees with
this file, this file wins).

## Stack

- Python 3.13 (`runtime.txt`), Flask + SQLAlchemy + Flask-Migrate (Alembic); Postgres in
  production (psycopg v3), SQLite locally
- Flask-Login (auth), Flask-WTF (forms + CSRF; token expiry disabled so the PWA never
  holds a stale form)
- football-data.org v4 API for fixtures/results
- APScheduler for background jobs, in-process
- Web Push via `pywebpush` (VAPID)
- numpy/scipy for the Predictor
- Bootstrap 5 (CDN) for admin, a custom dark theme (`app/static/css/theme.css`) for the
  player-facing screens
- Installable PWA (manifest + service worker), server-rendered Jinja, no JS build step
- Version in the `VERSION` file (1.0.1), shown on `/about`

## Environments and branches

| | `main` | `dev` |
|---|---|---|
| Railway service | `worldcuppredictions-prod` | `worldcuppredictions-dev` |
| Database | its own Postgres ("Postgres") | its own Postgres, separate data |
| `ODDS_API_KEY` | not set, Predictor unusable | set, Predictor in use |

- Feature PRs target `dev`; `dev` is merged into `main` to go live.
- As of Dec 2026 the **code is identical** on both branches. The Predictor code, its
  `predictor_odds` table and migration are on `main` too. The difference is environment
  only (the odds key, the database, fixture-sync state). The Predictor is therefore "dev
  only" by configuration, not by code.

## Data model (`app/models.py`)

- **User**: `username` (private login) and `display_name` (shown to others) are separate.
  `is_admin` gates admin. Email optional, only set for the seeded admin. Deleting a user
  cascades to their predictions, entries, push subscriptions and notifications.
- **Gameweek**: one per matchday (1–38), `matchday` unique and taken from the API.
  Lifecycle `DRAFT` → `ACTIVE` → `COMPLETE`. `stake_amount` default £5.00, editable.
  `force_locked`, plus notification guards `notified_24h`, `notified_1h`,
  `notified_permutations` so each push goes out once.
- **Fixture**: `external_id`, team names (full + short), crest URLs, `kickoff_at`, live
  status/minute (`current_minute`, `current_injury_time`), `home_score`/`away_score`
  (full-time; league matches never go to extra time), `manually_corrected` (protects an
  admin-fixed score from sync), `last_synced_at`.
- **Prediction**: unique per (user, fixture); `points` populated once the fixture has a score.
- **GameweekEntry**: unique per (user, gameweek); `opted_in`. Opting in is required before
  predicting.
- **PollLog**: each sync run (`live`/`daily`/`manual`) for the admin polling page.
- **PushSubscription**: one row per device (endpoint, keys).
- **Notification**: the in-app inbox row (title, `short_body` for the banner, `full_body`,
  `url`, `read_at`).
- **PredictorOdds** (`predictor_odds`): one bookmaker-odds snapshot per fixture per refresh
  (home/draw/away, over/under 2.5, `bookmaker_count`, `fetched_at`). All snapshots kept;
  the Predictor reads the latest.
- 19 Alembic migrations. `7f2a9c1d4e8b` is the destructive World Cup → Premier League
  rebuild (users kept); `b7c3e9a41f20` adds notifications; `d4f6a8b0c2e1` adds
  `predictor_odds`.

## Scoring (`app/scoring.py`, constants in `config.py`)

Every fixture is scored the same way; draws are normal, fully-scoring results:

- **Exact score**: 16 points (includes the result points, not additive)
- **Correct result** (right winner, or a correctly predicted draw): 6 points
- **Wrong result**: 0

Scored against the stored score, live or final, so points and pot standings move in real
time and settle at `FINISHED`/`AWARDED`.

## Gameweek lifecycle (`app/gameweek_helpers.py`, `app/blueprints/admin.py`)

- **DRAFT**: auto-created by sync for all 38 matchdays; hidden from players.
- **ACTIVE**: the one gameweek players see. Only one at a time. Publishing needs at least
  one fixture and a lock time not yet passed, and sends a "gameweek open" push to everyone.
- **COMPLETE**: archived; must be locked first. Only COMPLETE gameweeks count toward the
  season leaderboard. Completing sends a result push naming the pot winner(s).

`Gameweek.lock_time` is computed: 5 minutes before the earliest kick-off
(`PREDICTION_LOCK_MINUTES_BEFORE_KICKOFF`). Fixture assignment edits are blocked once locked.
`force_locked` is a testing escape hatch. Other players' picks stay hidden until lock.

## Fixture sync (`app/sync.py`, `app/football_data.py`)

`sync_fixtures_and_results()` calls `/competitions/PL/matches` for `PL_SEASON_YEAR`, then
per match: upserts the fixture by `external_id`; get-or-creates the gameweek for the API
matchday; updates scores/status/minute and runs `score_fixture` (skipped for
`manually_corrected` fixtures).

**Rearranged-fixture guard**: a fixture already in an ACTIVE or COMPLETE gameweek whose API
matchday changes is not moved (that could invalidate locked predictions). It is flagged in
`PollLog.detail` for the admin to re-home manually. Fixtures in DRAFT gameweeks move
automatically.

Kick-off times in the feed can be placeholders (e.g. Saturday 15:00) until broadcasters
are confirmed.

## Scheduler (`app/scheduler.py`)

In-process APScheduler, started at boot; `ENABLE_SCHEDULER=false` disables it. Jobs:

- `live_poll`: every 30 s, working only inside a computed live window (15 min before the
  earliest relevant kick-off to latest kick-off + 105 + 30 min; handles UTC midnight
  spill). No-op ticks are not logged.
- `daily_sync`: 06:00 UTC full sync.
- `notify_24h`: hourly; reminder to opted-in players about 24 h before lock.
- `notify_1h`: every 15 min; "Last Chance" about 1 h before lock.
- `notify_permutations`: every 15 min; when one fixture remains, about 1 h before it kicks
  off, pushes a "what each player needs" summary (`app/permutations.py`).

## Screens

**Player-facing** (`app/blueprints/main.py`, `predictions.py`, `auth.py`):

| Route | Purpose |
|---|---|
| `/` | Login-first landing; dark full-screen login with a post-login splash animation (`auth/login.html`) |
| `/auth/register`, `/auth/login`, `/auth/profile`, `/auth/logout` | Username + password; profile edits display name |
| `/players` | Home hub: pot and opt-in, read-only predictions grid for the active gameweek, countdown, notification bell with unread badge, admin cog |
| `/predictions/` | Enter/edit your own picks before lock (needs opt-in) |
| `/leaderboard` | Tabs: this gameweek's pot standings, **Season**, **Results** (archive grid of every COMPLETE gameweek), **Stats** (exact scores, correct results, best/worst gameweek) |
| `/live/<fixture_id>` | Live scoreboard plus everyone's pick for one match |
| `/scores/live` | JSON polled by Home to refresh scores/points in place |
| `/gameweek/opt-in` | POST: toggle pot entry |
| `/notifications`, `/notifications/<id>`, `/notifications/settings`, `/notifications/unread-count` | Inbox, detail, enable/disable push |
| `/push/subscribe`, `/push/unsubscribe` | Device registration (POST) |
| `/about`, `/sw.js`, `/apple-touch-icon*.png` | Version info, root-scope service worker (stamped with deploy time), iOS icons |

Legacy: `/history` and `/dashboard` still exist alongside the newer leaderboard tabs.

**Admin** (`app/blueprints/admin.py`, `admin_required`):

| Route | Purpose |
|---|---|
| `/admin/` | Dashboard: active/draft gameweeks, sync trigger, polling status, Share-the-app card |
| `/admin/gameweeks`, `/admin/gameweeks/<id>` | Publish, complete, force-lock, edit stake, assign/unassign fixtures |
| `/admin/fixtures` | Manual score correction (COMPLETE gameweeks hidden unless `?all=1`) |
| `/admin/finance` | Per-gameweek pot settlements |
| `/admin/polling` | Sync run history (last 100) |
| `/admin/users` | Create/edit/delete accounts, set admin, edit a user's predictions |
| `/admin/push/test` | Test push with delivery diagnostics |
| `/admin/predictor/*` | The Predictor (below) |

Admin pages share a mobile card layout (`admin/_mobile.html`).

## Predictor (`app/blueprints/predictor.py`, `app/predictor/`)

Admin-only tool, `/admin/predictor/`. It turns bookmaker odds into a predicted side and a
suggested scoreline per fixture. It is a decision aid for the admin's own entries; players
never see it and the app does not record that an entry came from it. Requires
`ODDS_API_KEY`; without it the page shows a warning and cannot load odds (this is why it is
effectively dev-only today).

**Odds** (`odds_api.py`): The Odds API, `soccer_epl`, region `uk`, markets h2h + totals,
averaged across bookmakers, stored in `predictor_odds`. A refresh costs 2 credits (free
tier 500/month). Credits remaining are held in memory only, so they show "unknown" until the
first refresh after a restart. The key is never logged or put in error text.

**Model** (`model.py`):
1. Strip the bookmaker margin proportionally.
2. Fit home/away expected goals to the H/D/A probabilities plus over 2.5 (least squares).
3. Build an independent Poisson scoreline grid (0–10 goals) with a Dixon-Coles correction,
   `RHO = -0.04`.
4. Predicted side = home if P(home) ≥ P(away), else away. Never a draw.
5. Report the **absolute probability** of 1-0, 2-0, 2-1, 3-0, 3-1, 4-0 (mirrored for an
   away pick): the chance of exactly that final score, i.e. its share of the predicted
   side's wins times P(that side wins). "Other" is the rest (other scores, draws, the other
   side winning), so the row totals 100% (largest-remainder rounding). The **gold**
   scoreline is the highest probability (unrounded); ranking by share-of-side-wins gives the
   same order, so picks are unaffected. (Before Dec 2026 the page showed the share-of-side-
   wins numbers, which read about 1.8x too high, e.g. gold 20% was really ~11%.)

**Conviction bands** (win probability of the predicted side): Strong ≥ 65% (red), Medium
50–65% (blue), Light < 50% (green). Constants `CONVICTION_STRONG`, `CONVICTION_MEDIUM`.

**DR (draw watch)**, grey: overrides the band when the bookmaker home/away probabilities
are within 10 points and the bookmaker draw probability is ≥ 28%
(`DRAW_WATCH_MAX_GAP`, `DRAW_WATCH_MIN_DRAW`). It changes no pick; paste still uses the
leaning side's gold scoreline.

**Routes**: `/` and `/gameweek/<id>` (per-gameweek view), `/refresh` (POST, fetch odds),
`/fixture/<id>` (detail), `/paste` + `/paste/confirm` (POST; "Paste to my predictions"
writes the gold scorelines into the admin's own predictions, repeatable after a refresh).

**Performance, for expectations** (backtests, Dec 2026): about 4.44 pts/match over
2008-09 to 2025-26, +0.097 above the best baseline. A replay of 2026-27 GW1–12 averaged 36.0
pts/week against 56.2 for the weekly pot winners, never winning a week and finishing about
5th of 10. Treat it as an aid, not a winning strategy.

## Finance / pot (`app/finance.py`)

Computed on the fly from `GameweekEntry` + `Prediction.points`; nothing persisted, so a
score correction never leaves stale figures. Per gameweek the top opted-in scorer(s) split
stake × entrants; everyone else loses their stake. The season balance is the running total.
No real money moves through the app; settlement is external.

## Notifications and PWA

- Web Push via VAPID. Every push also writes an in-app `Notification` row. The banner uses
  a truncated `short_body`; full text is on the detail page.
- Events: gameweek open, 24 h and 1 h deadline reminders, final-fixture permutations,
  gameweek result, admin test push.
- The service worker (`app/static/sw.js`; cache `leprem-shell-v6`) always shows a push,
  activates immediately and sets the app badge. On iOS the "Notification" banner wording is
  the phone's Show Previews setting, not app code.
- Dark theme with palette in `theme.css`: turf green `#3F8F52`, chalk white `#F5F5F0`.
  Crests come from football-data.org URLs. Icons from `scripts/gen_icons.py`.
- The predictions grid row height is computed in JS (`players.html` `layout()`) to fill
  the screen, falling back to scroll on very small screens.

## Seasonal: Christmas tree (temporary)

A tree on the login splash (`auth/_xmas_tree.html`, `app/seasonal.py`, context processor
`inject_xmas_tree` in `app/__init__.py`). Shows from 1 Dec until `XMAS_TREE_UNTIL` (default
2027-01-06), then hides itself with no deploy. `XMAS_TREE_ENABLED=false` switches it off
early. Removal steps are in the `inject_xmas_tree` comment.

## Configuration (env var names only)

| Var | Purpose |
|---|---|
| `DATABASE_URL` | Postgres connection (normalised to the psycopg v3 dialect) |
| `SECRET_KEY` | Flask session signing (required; dev fallback only with `FLASK_ENV=development`/debug) |
| `FOOTBALL_DATA_API_KEY` | football-data.org key |
| `PL_SEASON_YEAR` | Season start year (default `2026`); bump each season |
| `ADMIN_USERNAME` / `ADMIN_EMAIL` / `ADMIN_PASSWORD` | Superuser, seeded/promoted on every boot |
| `ENABLE_SCHEDULER` | `false` disables the background jobs (dev/test) |
| `ODDS_API_KEY` | Predictor odds; unset = Predictor disabled |
| `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` / `VAPID_CLAIMS_EMAIL` | Web Push (generate with `scripts/generate_vapid_keys.py`) |
| `XMAS_TREE_ENABLED` / `XMAS_TREE_UNTIL` | Christmas tree switch and end date |
| `FLASK_ENV` / `DEBUG` / `FLASK_DEBUG` | Local dev flags |

Scoring points, lock minutes and polling intervals are constants in `config.py`, not env vars.

## Deployment

Railway, one project/environment ("production") with two app services (see Environments).
`Procfile`: `web: gunicorn run:app --workers 1` (one worker is required because the
scheduler is in-process) and `release: flask db upgrade && flask seed-admin`. Railway does
not run `release:`, so `run_startup_tasks` (`app/__init__.py`) runs migrations and admin
seeding on every boot; both are idempotent and failures are logged, not fatal.

CLI: `flask seed-admin`, `flask seed-test-data` and `flask reset-dev` (the last two refuse
in production). Scripts: `scripts/sanity_check.py` (read-only coherence checks against
`DATABASE_URL`), `generate_vapid_keys.py`, `gen_icons.py`, `test_permutations.py`.
Tests: `pytest` in `tests/` (install `requirements.txt` plus pytest); they cover the
Predictor (model, odds API, conviction, draw watch, paste, meta), notification settings and
the Christmas tree.

## Changes from the 21 July spec

- Added: push notifications and inbox, permutation alerts, Results and Stats tabs, the
  Predictor, Christmas tree, dev/main environment split, `ODDS_API_KEY` and VAPID vars.
- Still valid and kept: stack, scoring, lifecycle, sync rules, finance, and the note that Railway skips `release:`.
- Corrected: the deployment section now names the two services' branches and the fact that code is identical on both; the config table gained the new vars.
- Old line "`/leaderboard` = pot standings + season table" is now four tabs.
