# Live Link Monitor

Advanced live link checker & monitoring website. Add URLs; the **server**
checks not-working links automatically (every 3 minutes by default,
configurable 30 seconds – 10 minutes in Settings). The moment a link becomes
**WORKING** it moves to the top with a green neon glass card, you get a
browser/push notification and (if configured) an email, and it is **never
checked again** until you manually reset it.

- iPhone-style **Liquid Glass** dark UI (frosted translucent panels,
  `backdrop-filter` blur + saturate, specular highlights, aurora background),
  green/red neon status, fully responsive. **No emoji anywhere** — every
  icon is hand-coded inline SVG (one reusable `icon()` system in
  `app/static/app.js`, consistent stroke + rounded caps + `currentColor`).
- All timestamps in **Bangladesh time (Asia/Dhaka, UTC+6)**, 12-hour format.
- FastAPI + vanilla JS/CSS (no CDN, works offline). Two run modes, same
  codebase: **persistent** (local/Render: SQLite + background scheduler in
  the server process) and **Vercel serverless** (Neon Postgres +
  cron-driven checking window — see "Deploy on Vercel (free)" below).
  Either way monitoring continues with the browser closed.

## Run locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open http://localhost:8000. With no `SITE_PASSWORD` set the dashboard is open
(fine on your own machine only).

## Run the tests

```bash
./run-tests.sh
```

This creates `.venv` if needed and runs `tests/test_workflow.py` (**185
checks**): a temp database, a local target server flipping 404 → 200, a fake
SMTP sink, a local Resend API stub, and a mocked push sender. It verifies
the full workflow (add → not working → flip → WORKING + first-working time +
sorting → exactly one email + one push → working link never rechecked,
proven by target hit-count → reset → rechecked), plus: zero emoji in the
app/email code, bulk add with duplicate/invalid skipping, single-add
duplicate rejection, tags/notes/search, per-link pause/resume blocking the
scheduler + check-all + check-now, check history + success-rate math,
activity log, export/import roundtrip (no secrets in exports), check-all
never touching working/paused links, auto-title from the page `<title>`
(user titles never overwritten), Gmail setup states, Resend auth/from/to/
subject/HTML against the stub, Resend-preferred-over-SMTP and SMTP fallback,
the onboarding-sender error hint, test emails, SSRF blocking, interval
validation, edit rules, pin sorting, the background scheduler, the
password gate, the Resend key saved in website Settings (masked-only
responses, env precedence, encryption at rest, decryption-failure
recovery), Vercel serverless mode (window-loop exact timing, overlap
claims, cron auth, SSE polling fallback), and — when the test-only
`pgserver` package is installed — the same core workflow against a real
local Postgres. No real email or push is sent.

## How checking works

- Only `not_working` links are ever checked — by the scheduler, by
  `POST /api/internal/check-due`, and by "Check now" (which returns 409 for a
  working link). **Reset / reactivate** is the only way back into monitoring;
  it clears the first-working time and notification flags.
- Editing only the title keeps the status. Editing the URL resets the link
  (it's a different link now).
- Working = final HTTP 200–399 after following up to 5 redirects (every hop
  is SSRF-validated). 4xx/5xx, DNS, SSL, connection and timeout failures are
  not working, with a readable error stored. Temporary network failures are
  retried twice with backoff. At most 5 checks run at once; a link can never
  be checked twice simultaneously.
- Sorting: pinned working → working → pinned not-working → not-working
  (most recently working/checked first within a group). Search, filters
  (All / Working / Not working / Pinned) and recently-checked /
  recently-working sorts are in the toolbar.
- Live updates via Server-Sent Events (`/api/events`) with a 5-second
  polling fallback. Dashboard shows total / working / not-working / pinned /
  currently-checking, monitoring state, interval, and next-check countdown.

## Features

- **Gmail setup card** on the dashboard: until a notification email is
  verified, the site asks for your Gmail, sends a 6-digit verification
  code, and confirms inline. Dismiss with "Later" (it returns next visit
  until verified). After verification it collapses to a status chip
  ("Email alerts on — sending to you@gmail.com") with Change + Send test
  email. The same flow lives in Settings and both stay in sync.
- **Bulk add**: paste up to 200 lines, `URL` or `Title | URL`, optional
  shared tags; duplicates/invalid lines are skipped with reasons.
  Single adds reject duplicates too (trailing-slash/default-port aware).
- **Tags + notes** per link, tag filter chips, search matches
  title/URL/tags/note. **Copy URL** and **Open** on every card.
- **Pause/resume per link**: paused links are never checked by the
  scheduler, cron, check-all or check-now; resume makes them due
  immediately. A paused working link stays working.
- **Check history** (last 100 checks per link): expandable Details with a
  coded SVG response-time sparkline, success rate, totals, recent checks
  in BDT. History survives reset. **Activity log** panel records added /
  working / reset / paused / resumed / edited / deleted / email verified.
- **Export JSON/CSV + Import JSON** (merge, duplicates skipped, counts
  reported). Exports contain links only — never keys, subscriptions or
  secrets. **Check all not-working now** button (respects pause, never
  touches working links).
- **Auto title**: if you gave no title and a working page is HTML, its
  `<title>` (read capped at 64 KB) becomes the link name. Your own titles
  are never overwritten. Cards show a coded letter-avatar (gradient from
  the domain) with the site's own `/favicon.ico` layered on top.
- **Next-check countdown** on not-working cards, extra stats (working
  today in BDT, average response, overall success rate), keyboard
  shortcuts (`/` search, `n` new link), and a celebration when a link
  turns working while the dashboard is open: hand-coded canvas confetti
  plus an optional WebAudio chime (Settings toggle, default on, only
  after your first interaction; confetti respects reduced-motion).

## Notifications

### Browser / Web Push
Click **Enable notifications**. If the page is open you get an instant
notification when a link turns working. For notifications while the page is
closed, the app registers a service worker (`/sw.js`) and a Web Push
subscription; the server sends push via `pywebpush`. VAPID keys are
auto-generated on first use and stored in the database (the private key never
leaves the server), or set `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` yourself.
Requirements: **HTTPS** (or localhost) and a supporting browser. On iPhone,
add the site to the Home Screen first (iOS 16.4+). Expired subscriptions
(404/410 from the push service) are deleted automatically.

### Email — your Gmail gets the WORKING alert

The website asks for **your Gmail address** (dashboard setup card or
Settings), emails it a 6-digit verification code, and from then on sends
the WORKING alert to that Gmail the moment a link is found working —
exactly once per detection. Any valid email is accepted, Gmail is just
the copy. Use **Send test email** in Settings (or on the setup card) to
confirm the whole path instantly.

The alert email is a designed HTML message (dark liquid-glass style,
glowing checkmark, big WORKING badge, link title/URL, HTTP status,
response time, first-detected Bangladesh time, Open link / Open dashboard
buttons) with a plain-text fallback. See `email-preview.html` /
`email-preview.png` in this folder for exactly how it looks. The
verification and test emails use the same design family.

**Sending provider — Resend (recommended).** Should you send your Resend
API key in chat? **No — never paste it in chat, frontend code, or GitHub.**
Add it yourself, one of two ways:

**Way 1 — in the website (recommended, easiest):**

1. Create a free account at resend.com and create an API key
   (resend.com → API Keys).
2. Open the website → **Settings → Email notifications → Resend API key**,
   paste the key, and tap **Save key**. The website verifies it with
   Resend, then stores it only on your server (encrypted at rest when
   `SESSION_SECRET` or `SITE_PASSWORD` is set) and never shows it again —
   only a masked form like `re_••••••••3f9a`. Replace/Remove buttons are
   in the same place, and an optional sender address can be saved there
   too. The key takes effect immediately, no restart needed.
3. Enter your Gmail in the setup card and verify it. Done — use
   **Send test email** to confirm.

**Way 2 — server environment variable:** set `RESEND_API_KEY=re_...` in
your hosting dashboard (and optionally `RESEND_FROM=...`). If the env var
is set it **takes precedence** over a key saved in Settings, and the
Settings input is disabled with an explanation. Same for `RESEND_FROM`
over the Settings sender address.

Security notes: always set `SITE_PASSWORD` on a public deployment —
without it, anyone who can open the site could change email settings
(the Settings page shows a warning banner in that state). Keep the
database file private: it holds the saved key. The key never appears in
exports, the activity log, or any API response.

Important Resend rule: the default sender `onboarding@resend.dev` can
**only send to the email address of your own Resend account** until you
verify your own domain in Resend. So either register Resend with the same
Gmail you want alerts on, or verify a domain and set `RESEND_FROM` to an
address on it — then alerts can go to any Gmail. If Resend rejects a send
for this reason, the website shows that explanation in plain language.
The free tier (3,000 emails/month at the time of writing) is far more
than link alerts need. `RESEND_API_URL` exists only so tests can point at
a local stub — leave it unset in production.

**SMTP fallback (Gmail App Password).** If no Resend key is set (neither
env var nor Settings), email goes over SMTP using server env vars only:

1. Turn on 2-Step Verification on the Google account.
2. Create an **App Password** (Google Account → Security → App passwords).
   This is a separate 16-character password for this app, not your Gmail
   password.
3. Set on the server: `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`,
   `SMTP_USERNAME=you@gmail.com`, `SMTP_PASSWORD=<app password>`,
   `SMTP_FROM=you@gmail.com`.

Settings shows which provider is active (Resend / SMTP / not configured)
without ever exposing the key. If neither is configured, the setup card
and Settings say so plainly and verification cannot be sent — nothing is
faked.

Subject: `Your Link Is Now Working!`

### Exactly-once delivery
On the not-working → working transition, notification rows are written to an
**outbox table in the same database transaction** as the status change. A
sender delivers them with exponential backoff (up to 8 attempts)
and marks them sent, so normal operation sends each notification exactly
once — including when serverless invocations overlap, because each outbox
row (and each link check) is claimed atomically in the database first. Honest caveat: if the server crashes in the tiny window after SMTP/push
accepts a message but before it's marked sent, that one notification can be
sent twice after restart — SMTP has no idempotency keys, so no system can
fully close that window. Resetting a link clears the flags, so a later
re-detection notifies again (that's intended).

## Configuration (environment variables)

See `.env.example`. The important ones:

| Variable | Purpose |
|---|---|
| `SITE_PASSWORD` | Dashboard password. **Must be set for any public deployment** — unset means anyone can open it. Login cookie is HMAC-signed, HttpOnly, 7 days. |
| `SESSION_SECRET` | Cookie signing secret (recommended; derived from the password if unset). |
| `CRON_SECRET` | Enables `GET|POST /api/internal/check-due` with header `X-Cron-Secret: …` or `Authorization: Bearer …` (external cron / Vercel Cron). Runs the exact-timing window loop; respects the pause toggle; never checks working links. |
| `DATABASE_URL` | Postgres connection string (Neon on Vercel, added automatically by the Storage integration). When set, Postgres is used; otherwise SQLite at `DATABASE_PATH`. |
| `CRON_WINDOW_SECONDS` | Window-loop length per check-due call (default 50, hard cap 55 to stay inside Vercel's 60s function limit). |
| `SERVERLESS_MODE` | `true` forces serverless behaviour (no background loops, polling instead of SSE). Auto-detected on Vercel via the `VERCEL` env var. |
| `DATABASE_PATH` | SQLite file (default `data/monitor.db`, local/Render mode). Put it on a persistent disk. Ignored when `DATABASE_URL` is set. |
| `PUBLIC_BASE_URL` | Public site URL for email verification links and the email's Open dashboard button. |
| `RESEND_API_KEY` | **Recommended email provider.** Or paste the key in website Settings instead (stored server-side, encrypted when `SESSION_SECRET`/`SITE_PASSWORD` is set). Env var takes precedence over the Settings key. Never in chat/frontend/GitHub. When a Resend key is set, SMTP is ignored. |
| `RESEND_FROM` | Sender address; overrides the Settings sender. Default `Live Link Monitor <onboarding@resend.dev>` (can only mail your own Resend account email until you verify a domain). |
| `RESEND_API_URL` | Testing only (local stub). Leave unset in production. |
| `SMTP_*` | SMTP fallback email sending (see above). |
| `VAPID_*` | Optional Web Push keys / subject. |
| `ALLOW_PRIVATE_URLS` | `true` disables SSRF protection for local/private URLs. **Local testing only — dangerous in production.** |

## Security notes

- Only `http`/`https` URLs; embedded credentials rejected. Hostnames are
  resolved and loopback/private/link-local/reserved/multicast addresses are
  blocked on the initial URL **and every redirect hop**. Checks are direct
  connections (`trust_env=False`, so proxy env vars can't bypass this).
- Residual risk: DNS rebinding (TOCTOU) — a hostile domain could resolve
  publicly during validation and privately during the actual connection.
  Fully preventing this needs IP-pinned connections with SNI/Host handling,
  which is out of scope here; the password gate + SSRF checks cover the
  realistic single-user threat model.
- Keep the database file private: it contains your links, settings
  (including the Resend API key saved in Settings, encrypted at rest when
  `SESSION_SECRET` or `SITE_PASSWORD` is set), push subscriptions, and
  the generated VAPID private key. If the server secret changes, a saved
  key can no longer be decrypted — Settings then asks you to paste it
  again instead of failing.

## Deploy on Vercel (free)

The same codebase runs on Vercel serverless. There is no background loop
there, so checking is driven by calls to `POST /api/internal/check-due`:
each call runs a ~50-second **window loop** that checks every due link
(due = last check + your exact Settings interval), sends any WORKING
alerts in the same call, and sleeps inside the window until the next link
is due. A free external cron calling it **every minute** therefore keeps
30-second to 10-minute intervals accurate to within a few seconds, day and
night, browser closed. While the dashboard tab is open it also triggers a
check pass every 30 seconds. Data lives in Neon Postgres, so links,
settings (including your Resend key), history and push subscriptions are
permanent.

Exact steps:

1. In Vercel, **Add New → Project** and import the GitHub repo
   `SamirVIP/live-link-monitor`. Framework preset: **Other**. Don't deploy
   yet if Vercel lets you configure first; if it deploys immediately,
   that's fine — finish the steps below and redeploy.
2. In the project, open **Storage → Create Database / Marketplace** and
   add **Neon Postgres** (free plan). Connect it to this project — Vercel
   adds `DATABASE_URL` automatically. (Without it the app has nowhere
   permanent to store data on Vercel.)
3. In **Settings → Environment Variables**, add:
   - `SITE_PASSWORD` — your dashboard password (required; without it
     anyone who finds the site can open it).
   - `SESSION_SECRET` — a long random string (also encrypts your saved
     Resend key; keep it stable).
   - `CRON_SECRET` — another long random string (the external cron uses
     it; keep it private).
4. **Deploy** (or Redeploy). Open the `*.vercel.app` URL, then set
   `PUBLIC_BASE_URL` to that exact URL in Environment Variables and
   redeploy once more (email buttons/verification links use it).
5. Create the free external cron at **cron-job.org**: new cronjob, URL
   `https://<your-domain>/api/internal/check-due`, schedule **every
   1 minute**, request method **POST**, and add header
   `X-Cron-Secret: <your CRON_SECRET>`. Save and enable it.
6. Open the site, log in with your site password, go to
   **Settings → Email notifications → Resend API key**, paste your Resend
   key, then enter your Gmail in the setup card, verify the code, and tap
   **Send test email**. Add links — monitoring is live.

Honest timing and limits:

- **With** the 1-minute external cron: checks happen at your set interval
  within a few seconds (the window loop sleeps to the exact due time).
  **Without** it, checks only happen while the dashboard tab is open
  (every 30s) plus the built-in daily safety cron in `vercel.json`
  (Vercel Hobby cron limit) — so do step 5.
- Free tiers have caps: Vercel Hobby function/usage limits, Neon free
  storage (~0.5 GB) and compute hours, cron-job.org free 1-minute jobs.
  A personal monitor with a handful of links is far below all of them;
  hundreds of links checking every 30 seconds would not be.
- Overlapping calls (cron + dashboard + daily cron) cannot double-check
  a link or double-send an alert: both are claimed atomically in the
  database (`checking_until` / `claimed_until`).
- Live updates on Vercel use 5-second polling instead of SSE; the
  dashboard still updates itself and celebrates WORKING links.

## Other hosting (persistent process)

- **VPS / home server / Docker** with a volume: ideal, SQLite mode.
  `docker build -t live-link-monitor . && docker run -p 8000:8000 -v llm-data:/data --env-file .env live-link-monitor`
- **Render** with the included `render.yaml` (Docker + persistent disk,
  paid instance). **Free Render sleeps when idle** — monitoring pauses
  while asleep unless an external cron calls
  `POST /api/internal/check-due` (window loop included), and without a
  paid disk the SQLite database is wiped on restart.
- Put it behind HTTPS (required for Web Push; also protects the login
  cookie). Vercel/Render provide HTTPS automatically.

## API summary

`GET /api/links?search=&filter=all|working|not_working|pinned|paused&sort=priority|recently_checked|recently_working&tag=`,
`POST /api/links`, `POST /api/links/bulk`, `POST /api/links/check-all`,
`PATCH /api/links/{id}`, `DELETE /api/links/{id}`,
`POST /api/links/{id}/pin|pause|check-now|reset`,
`GET /api/links/{id}/history`, `GET /api/activity`,
`GET /api/export.json`, `GET /api/export.csv`, `POST /api/import`,
`GET /api/stats`,
`GET /api/events` (SSE), `GET|PUT /api/settings`,
`POST|DELETE /api/settings/resend-key`, `PUT /api/settings/resend-from`,
`POST /api/settings/email`, `POST /api/settings/email/send-verification`,
`POST /api/settings/email/verify`, `POST /api/settings/email/test`,
`GET /verify-email?token=…`,
`GET /api/push/public-key`, `POST|DELETE /api/push/subscribe`,
`POST /api/push/test`, `POST /api/login|logout`, `GET /api/health`,
`POST /api/check-due-now` (dashboard driver, login-protected),
`GET|POST /api/internal/check-due` (cron secret, window loop).
Link objects include UTC ISO timestamps plus `*_bdt` formatted strings.
