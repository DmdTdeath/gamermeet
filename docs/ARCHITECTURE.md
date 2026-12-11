# GamerMeet — Architecture

A Telegram matchmaking platform for gamers. Bot: `@gamermeetbot`.
Not affiliated with, or officially integrated with, any game publisher. Ranks and IDs are entered by the user and never verified or invented by the bot.

## Stack

| Layer | Choice | Why |
|---|---|---|
| Bot framework | aiogram 3.27 (pinned) | Async, routers, FSM, inline keyboards, Stars payments |
| Database | PostgreSQL 16 | Constraints, partial/functional indexes, scale |
| ORM / migrations | SQLAlchemy 2.0 (async, asyncpg) + Alembic | Typed models, versioned schema |
| Redis | FSM storage, rate limits, (later) discovery batch cache | Fast, expiring state |
| Config | pydantic-settings, `.env` | All secrets in environment variables |
| Deploy | Docker + docker-compose | Postgres, Redis, bot in one command |

aiogram is pinned to 3.27.0 because 3.34.0 fails to import on Python 3.12.0.

## Layout

```
app/
  main.py, bot.py        entry point, dispatcher assembly
  config.py              settings from environment
  states.py              FSM states for registration and editing
  filters.py             IsRegistered
  db/                    base, session, models, seed
  data/catalog.py        default games, ranks, servers, player-ID formats
  core/                  age_policy, validators, i18n, languages, countries, limiter
  services/              profiles, users, premium (plans, limits), usage (daily counters)
  middlewares/           throttle -> db session -> user (ban check)
  handlers/              start, flow (registration + editing), profile, settings, premium, menu
  ui/                    keyboards, cards, screens, helpers
  locales/               one JSON file per language
alembic/                 migrations
tests/                   141 tests, incl. a fake-Telegram harness that drives the whole bot
```

## Data model

```
users ─1:1─ profiles           (birth_year, never a raw age)
  │  ─1:1─ user_preferences    (filters, settings)
  │  ─1:N─ user_games ──► games ─1:N─ ranks
  │  │                          └─1:N─ servers
  │  ─1:N─ daily_usage         (likes and super likes spent per UTC day)
  │  ─1:N─ payments            (Telegram Stars purchases, never deleted)
  │  ─N:N─ swipes (like | super | skip)
  │  ─N:N─ matches (user_a < user_b)
  │  ─N:N─ blocks, reports
broadcasts, admin_actions      (admin side)
```

- **Player IDs** live in `user_games.player_id` (display) and `player_id_norm` (uniqueness).
- **Likes** are the `swipes` table: `kind` is `like`, `super` or `skip`. One row per ordered pair.
- **Games, ranks, servers** are database rows, so admins edit them from the admin panel. `app/data/catalog.py` only seeds a game the first time it is missing.
- Enums are short strings with `CHECK` constraints, so adding a value is a one-line migration.
- **Age** is stored as `profiles.birth_year` (the year of entry minus the age given). Age goes up by itself every 1 January, so a 17-year-old does not stay 17 forever. It is approximate by up to a year, because we never ask for a birthday.

### Constraints that carry the rules

| Rule | Enforced by |
|---|---|
| One account per Telegram user | `users.tg_id` unique |
| One account per in-game ID | `user_games (game_id, player_id_norm)` unique |
| One entry per game per user | `user_games (user_id, game_id)` unique |
| No self-likes, self-blocks | `CHECK from_user_id <> to_user_id` |
| One match per pair, order-independent | `CHECK user_a_id < user_b_id` + unique pair |
| One swipe per ordered pair | `swipes (from_user_id, to_user_id)` unique |
| One open report per reporter/target | partial unique index `WHERE status = 'open'` |
| Premium cannot be granted twice for one payment | `payments.telegram_charge_id` unique |
| Daily counters never negative | `CHECK likes >= 0 AND super_likes >= 0` |

## Rules

### Age (`app/core/age_policy.py`, tested against every age pair)

- Age is asked at registration, is required, and cannot be changed afterwards (an admin can correct it). It is required because the wall below cannot work for someone who skips it. It can be hidden on the card.
- 13 is the lowest age: Telegram itself requires 13.
- **Under 18:** sees only players aged 13–17, within 2 years of their own age. Filters can narrow this, never widen it. Example: a 16-year-old sees 14, 15, 16, 17.
- **18 and over:** sees only adults. Default: the same age or older, up to 99. Filters can change the range, but never below 18.
- Minors and adults never see each other, whatever the filters say.
- Age is self-reported and cannot be verified. This is a limit of the platform, not something the bot can fix.

### Limits and premium

| | Free | Premium |
|---|---|---|
| Likes per day (UTC) | 10 | unlimited |
| Super likes per day | 1 | 5 |
| Skips | unlimited | unlimited |
| See who liked you | count only | full list |

- Counters live in `daily_usage` and are spent with one atomic `UPDATE ... WHERE count < limit`, so two quick taps cannot both take the last like.
- Premium costs 385 Stars per month, about 5 USD at Telegram's rate of roughly 0.013 USD per Star (`PREMIUM_MONTH_STARS`). Plans: 1 month, 3 months (5% off), 6 months (10% off), 12 months (15% off). Buying again adds to the time left.
- Payments use Telegram Stars (currency `XTR`, no provider). The bot checks the price in `pre_checkout_query` and again when the payment arrives, and the unique charge ID makes a repeated delivery harmless.

## Core flows

**Registration** (FSM in Redis): name → country → city → age (confirmed, then locked) → gender (optional) → photo → games → per game: ID, rank, server → bio → looking for → play style. The same step handlers are used for editing a single field.

**Discovery** (Stage 3, done): one card at a time. The candidate query excludes: self, banned, deleted or hidden users, anyone blocked in either direction, anyone already liked or super-liked, anyone skipped in the last 7 days, anyone already matched or unmatched. It applies the age rules above, then the saved filters. Order: super-likers first, then most recently active, random tie-break. Each card is a single indexed query, so no Redis batch cache is used; seen/liked/skipped state lives in the `swipes` table, which survives restarts. The Likes screens use the same query with the age wall and blocks but ignore saved filters.

**Matching** (Stage 3, done): when A likes B, the bot checks for B's like on A in one transaction (PostgreSQL advisory lock per pair, so two simultaneous likes create exactly one match). If it exists, it creates the `matches` row and sends each user the other's `@username`. If not, nothing is sent to B. A super like reveals the person to B.

**Admin** (Stage 4, done): Telegram IDs from `ADMIN_IDS` only. Statistics, user lookup, ban/unban, report review, games/ranks/servers editing, age correction, broadcasts, refunds. Every action is written to `admin_actions`. The panel is English only. Access is checked on every update from `ADMIN_IDS` (never cached or stored), by a router-level filter on all admin routers; a normal user pressing a forged admin button just gets the usual "expired" answer. Banning an admin is refused. Games, ranks and servers are switched off, never deleted. Reordering or switching off ranks clears saved rank filters, because those store a position. Changing someone's age across 18 deletes their swipes and matches with the other side. Broadcasts run as a background task with their own database sessions, read recipients by id in batches, send plain text, and are never resumed after a restart. Refunds call Telegram first, and our records change only if Telegram accepts (or says the charge was already refunded).

## Anti-abuse

- Telegram cannot prove one person has one account. What we do: unique `tg_id`; unique in-game ID per game (banned users keep theirs reserved); soft delete, so a deleted or banned account keeps its ban and blocks against it survive; a Telegram `@username` is required before matching; rate limits per user.
- Names and bios may not contain links, `@usernames` or phone numbers. Contacts are shared only after a match.
- Known limit: nobody can stop a user from typing someone else's game ID. `stolen_id` is a report reason, and admins can release an ID.

## Privacy

- The bot never asks for a phone number.
- The `@username` is revealed only on a mutual match.
- Photos are stored as Telegram `file_id` values. No files on the server.
- Deleting an account erases the profile, photo, likes, matches and preferences. It keeps only what protects others: the user row (so a ban holds), blocks against the user, reports, payments, and game IDs of banned users.

## Languages

Ten languages: English, Russian, Uzbek, Turkish, Spanish, Hindi, Arabic, Portuguese, Indonesian, Persian. Strings live in `app/locales/<code>.json`. A language is selectable once its file exists; missing keys fall back to English. All ten exist. `tests/test_locale_parity.py` checks every translation has exactly the English keys (except `adm.*`: the admin panel is English only), identical placeholders, HTML tags and line breaks, no foreign scripts (for example Cyrillic in the Uzbek Latin file), that button names match the names used inside help texts, and that texts fit Telegram's limits. Country names come from Babel. Arabic and Persian are right-to-left; Telegram handles the direction itself. The translations are machine-written and not reviewed by native speakers.

## Stages

1. **Foundation**: done.
2. **Bot core**: done. Registration, profile view and edit, my games, settings, premium purchase with Stars, rate limits, ban check.
3. **Discovery**: done. Find Players, filters, likes, super likes, matches, unmatch, block, report, daily limits, global error handler.
4. **Admin**: done. Statistics, users, ban, age fixes, reports, catalog editing, broadcasts, premium by hand, refunds, audit log.
5. **Translations and hardening**: done. Nine translations, language tests, final review (see below).

### Review notes (Stage 5)

- Token is a `SecretStr` (never in repr, logs or tracebacks); `ADMIN_IDS` is validated at startup; the bot warns on empty admins or the example DB password.
- All user text is escaped before it goes into HTML messages, including the admin-typed ban reason. Fixed in this stage.
- Text cleaning removes control, bidi-override and zero-width-space characters but keeps the zero-width non-joiner and joiner, which Persian and Hindi need. Fixed in this stage.
- Forged or stale callback data, and admin buttons pressed by normal users, are covered by `tests/test_hardening.py`.
- Docker: runs as a non-root user; Postgres and Redis publish no ports; `.env` is excluded from the image and git.
- Not covered: Redis has no password (it is only reachable inside the compose network); there is no webhook mode, only long polling; no load test.

## Decisions

Decided: age rules and limits above, Stars pricing and discounts.

Assumed, please confirm:
1. Premium gives unlimited likes, 5 super likes a day and the list of who liked you. You gave the prices and limits but not the premium perks.
2. Regular likes show only as a count for free users. Super likes reveal the person.
3. Adults over 18 see "same age or older" by default (as you described) and can widen it to 18+ in filters.
