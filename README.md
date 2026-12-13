# GamerMeet

A Telegram bot where gamers find teammates: swipe through player cards, filter by game, rank, country and server, and match with players who like you back. Bot: `@gamermeetbot`.

GamerMeet is not affiliated with any game publisher. Ranks are entered by users and are never verified.

**Status: Stage 5 of 5, code complete.** Registration, profiles, settings, Premium (Telegram Stars), finding players, likes, super likes, matches, block, report, search filters, the admin panel and all ten languages are built and tested against a fake Telegram. It has **not** yet been run against real Telegram, PostgreSQL, Redis or Docker: do that first (see "Before you go live"). See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the design, rules and stage plan.

## What works now

- Welcome screen, then registration: name, country (five main ones, or Other, or type it), city, age, gender (male, female or skip), photo, one or more games (rank and server for each), bio.
- 12 games with their own ranks and servers. The card lists all a player's games with ranks. Game IDs, play style and "looking for" are not asked.
- Search shows only players who share at least one game with you and pass the age rules. Choosing a game in the filters replaces the shared-game rule.
- My Profile card, editing any field, adding and removing games.
- Settings: hide age, hide profile, alerts, delete account (erases personal data).
- Premium: 1, 3 (−5%), 6 (−10%) and 12 (−15%) months, paid with Stars.
- New users who send `/start` are first asked to follow the channel in `CHANNEL_URL`. It is optional: "I followed" continues without checking. Set it empty to turn the step off.
- Age rules: under 18 only see 13–17 within 2 years; adults only see adults.
- Find Players: one card at a time with Like, Skip, Super Like, Block and Report. A like is secret until the other person likes back; then both get each other's @username. A super like shows the sender's card to the receiver straight away.
- Daily limits: free users get 5 likes and 1 super like a day (UTC), skips are unlimited. Premium has unlimited likes (60 an hour as a safety cap) and 10 super likes a day.
- Likes screen: everyone can see who liked and super-liked them.
- My Matches: list, profile view with an Open chat button, unmatch (asks first; the pair never meets again).
- Search Filters: game, rank range, server, country, city, age range, gender, reset. Age filters can only narrow the age rules, never cross the under-18 / adult wall.
- Age can be changed in the profile once every 30 days (Premium: no wait), but never across the under-18 / 18+ line by the user (17 to 18 is allowed). Deleting the account does not reset this. Admins can correct any age.
- Reports: seven reasons plus optional details; one open report per reporter and player.
- Admin panel (`/admin`, only for the Telegram IDs in `ADMIN_IDS`, English only):
  - Statistics: users, activity, premium, matches, likes, reports, payments, players per game, top countries.
  - Find a user by `@username`, Telegram ID or `#id`: card with photo, games, status, counts. Ban (with a reason the user sees, asks to confirm) and unban. Admins cannot be banned.
  - Fix a wrong age. If it moves someone across the 18 line, all their likes and matches with the other side are removed.
  - Give or remove Premium by hand, and refund a Stars payment (asks first, takes back the Premium time, tells the user). Needs Telegram to accept the refund; if it refuses, nothing changes here.
  - Report queue: oldest first, with the reported player's photo. Ban (closes every open report about them), dismiss or skip.
  - Games: add a game step by step, edit name, emoji, ID label, ID format and example, switch on or off, reorder. Ranks and servers: add (one per line), rename, switch on or off, reorder. Nothing is deleted, because players may already use it. ID formats are checked (valid, matches the example, no repeat inside a repeat).
  - Broadcast: write plain text, pick everyone, Premium only or free only, send a test to yourself, then send. About 20 messages a second, one broadcast at a time, can be stopped. A broadcast cut off by a restart is marked failed and is never resumed.
  - Audit log: every admin action is stored in `admin_actions`.
- Ten languages: English, Russian, Uzbek, Turkish, Spanish, Hindi, Arabic, Portuguese, Indonesian, Persian. The language follows the user's Telegram language at first and can be changed in Settings. Country names are localized too. The admin panel is English only.
- Young community: when there is nobody left to show, the empty screen offers an Invite friends button (Telegram share link, uses `BOT_USERNAME`) and a clearly labelled sample card. The sample is not a person: it is not stored, has no photo, age or contact, and cannot be liked. There are deliberately no fake profiles that pretend to be real players.
- A global error handler tells the user "Something went wrong" instead of failing silently.
- Rate limiting, ban check, input cleaning (no links, @usernames or phone numbers in names and bios).

## Run the tests

Needs Python 3.12.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest
```

456 tests, no PostgreSQL, Redis or Telegram needed. They drive the whole bot with a fake Telegram connection.

## Run the bot

1. Create a bot with @BotFather and copy the token. Payments in Stars need no extra setup.
2. Copy `.env.example` to `.env`. Set `BOT_TOKEN`, `ADMIN_IDS` (your numeric Telegram ID) and a real `POSTGRES_PASSWORD`.
3. Start everything with Docker:

```powershell
docker compose up -d --build
```

The bot container applies the migration, adds the 12 games, then starts. Logs:

```powershell
docker compose logs -f bot
```

Without Docker you need PostgreSQL 16 and Redis running, `DATABASE_URL` and `REDIS_URL` set in `.env`, and then:

```powershell
.venv\Scripts\python -m alembic upgrade head
.venv\Scripts\python -m app.main
```

## Settings worth knowing

| Variable | Default | Meaning |
|---|---|---|
| `FREE_LIKES_PER_DAY` | 5 | Likes a free user gets per UTC day |
| `FREE_SUPER_LIKES_PER_DAY` | 1 | Super likes for free users |
| `PREMIUM_SUPER_LIKES_PER_DAY` | 10 | Super likes for premium users |
| `PREMIUM_MONTH_STARS` | 200 | Price of 1 month in Stars. 3, 6 and 12 months: 570, 1080, 2040 |
| `ACTIONS_PER_10S` | 15 | Button presses per user before "slow down" |

## Not tested yet

- The Docker files and a real PostgreSQL and Redis run: Docker is not installed on the development machine. The migration was checked by rendering its PostgreSQL SQL and by running it up and down on SQLite.
- Talking to the real Telegram servers. Handlers were tested through a fake connection that records what the bot sends. Do one pass in the real app with a test account, including a small Stars payment.
- The Redis rate limiter (an in-memory version is tested).

Never commit `.env`. It is in `.gitignore`.

## Before you go live

Everything below was verified only with the fake Telegram connection used by the tests, so check it once for real.

1. In `.env`: set `BOT_TOKEN` (done by you, never share it or commit `.env`), `ADMIN_IDS` (your numeric Telegram ID, otherwise nobody can open the admin panel) and a real `POSTGRES_PASSWORD` (also in `DATABASE_URL` if you run outside Docker). The bot warns at startup if `ADMIN_IDS` is empty or the example password is still in use.
2. `docker compose up --build`, then walk through registration, finding a player with a second account, a match, and `/admin`.
3. Stars payment: buy 1 month with a real account, check the invoice price (200 Stars for one month), then try an admin refund. Telegram's exact "already refunded" error text is assumed, not confirmed.
4. Broadcast: send a small test to yourself first. The 20 messages a second pace is a safe guess, not measured.
5. Redis state storage (used for registration steps and admin inputs) is only exercised with in-memory storage in the tests.
6. The game rank and server lists in `app/data/catalog.py` are from memory of each game and may be out of date. Fix them in the admin panel (Games) without redeploying.
7. The nine non-English translations were written by an AI and have not been reviewed by native speakers. Expect some awkward wording. Edit `app/locales/<code>.json`; `pytest` checks that placeholders and tags still match English.

If the token was ever pasted in chat, a file you shared, or a screenshot, revoke it with @BotFather (`/revoke`) and put the new one in `.env`.
