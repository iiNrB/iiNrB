# Doomsday Bot

Emails you the moment *Avengers: Doomsday* tickets appear on
[Star Cineplex](https://www.star-cineplex.com) (Bangladesh), with four
alert stages:

1. **Listed** -- the movie title appears anywhere on the site.
2. **Showtimes / booking link live** -- a booking link or any time-shaped
   text shows up on the movie's page.
3. **Matching showtime** -- a showtime matches the hall, date and time
   window you configured.
4. **Seat/price changes** -- once stage 3 has matched, further changes to
   seat counts or price on that page.

Each stage emails you once, then again only if that stage's snapshot
changes. Once booking is live, every alert starts with `BUY HERE: <link>`,
the booking link found on the movie's page, so it is one tap from your
phone's notification. On your PC the bot also opens that link in your
browser when your showtime matches.

**Speed:** polling is relaxed (10-30s) until Doomsday is listed, then
switches to a 2-5s burst with 5s error retries, because tickets may sell
out within ~30s. A keep-alive connection is reused between polls. Polling
much faster than this risks the site blocking you.

## Status -- read this before trusting it

- Detection is **text-based**, not tied to fixed CSS selectors, because the
  real page structure of star-cineplex.com has not been confirmed.
- The URLs in `config.example.toml` are **guesses**.
- This has only been exercised against a local mock site, not the real one.
- Real emails have not been sent; Playwright (`render_js`, autofill) has not
  been run.

**Run `python -m doomsday_bot inspect` against the real site before relying
on this**, and fix `config.toml`'s URLs and, if needed, the detection
functions in `doomsday_bot/bot.py` based on what it finds.

## Setup

```powershell
cd doomsday-bot
python -m venv .venv
.venv\Scripts\Activate.ps1      # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
copy config.example.toml config.toml
```

Edit `config.toml`:
- `[target]` hall, date, time window (not decided yet -- fill in the real
  ones; "Bashundhara City" is only a placeholder).
- `[urls]` -- verify/replace with what `inspect` finds.
- `[email].to` -- where alerts go.

### Gmail app password

1. Google Account -> Security -> turn on 2-Step Verification (required).
2. Security -> App passwords -> generate one for "Mail".
3. Use that 16-character password as `BOT_EMAIL_PASS` below -- not your
   normal Gmail password.

```powershell
$env:BOT_EMAIL_USER = "youraddress@gmail.com"
$env:BOT_EMAIL_PASS = "<16-char app password>"
```

## Commands

```powershell
python -m doomsday_bot test-email   # verify Gmail SMTP creds, sends one email
python -m doomsday_bot inspect      # fetch the real pages, save to inspect_out/
python -m doomsday_bot run          # loop forever, jittered 10-30s polling, backoff on errors
python -m doomsday_bot run --once   # single check and exit (what GitHub Actions uses)
```

`inspect` never sends email or touches state; it only writes
`inspect_out/*.html`, `*.txt` and `summary.json` for review.

## Autofill -- what it will and won't do

Disabled by default (`[autofill].enabled = false`). When enabled, once stage
3 finds a matching showtime it opens the booking page and fills in only the
text fields you listed under `[autofill.fields]` (matched by label or
placeholder text). It then scans every button/link on the page; if any of
their visible text looks like a pay/confirm/checkout step (a broad keyword
list in `bot.py`, including bKash/Nagad/Rocket/SSLCommerz), it stops
immediately and leaves the browser window open (non-headless by default) so
**you** click pay and finish the purchase. It never clicks "next" or
"select seat" style navigation on its own, since the real flow has never
been observed -- it only fills recognizable fields and then stops.

## Running on GitHub Actions

`.github/workflows/doomsday-bot.yml` runs `run --once` on a schedule
(roughly every 5 minutes, GitHub's effective minimum) and persists
`state.json` between runs via `actions/cache`. Set these repository
secrets:

- `BOT_EMAIL_USER`, `BOT_EMAIL_PASS` -- same as above.
- `BOT_CONFIG_TOML` -- the full contents of your `config.toml`, pasted as
  one secret.

GitHub Actions runners have no display, so auto-open and autofill are
skipped there automatically (`GITHUB_ACTIONS=true` short-circuits it) --
Actions mode only ever sends the alert emails.

## Running on your own PC

```powershell
python -m doomsday_bot run
```

Leave the window open (or run it as a scheduled task). This is the only
mode where auto-open and autofill can run, since they need a real display.
