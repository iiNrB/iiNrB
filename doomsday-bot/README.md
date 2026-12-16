# Doomsday Bot

Emails you the moment *Avengers: Doomsday* tickets open on
[Star Cineplex](https://starcineplex.com) (Bangladesh), and puts the right
seat page in front of you with the best free seats already selected. You press
Continue, pass the site's security check and pay. The bot never does.

1. **Listed**: the movie is on the site, or its release date changes.
2. **Showtimes live**: any branch has a showtime.
3. **Your show is on sale**: branch, date and time match `[target]`. The seat
   page opens in Chrome, the PC beeps, and the email names the best seats.
4. **Seats**: it is nearly full, sold out, or seats came back (at most one
   email per 5 minutes).

Each alert is sent once. Every alert starts with `BUY HERE: <link>`.

**Speed:** one small API request every 2-5s once the movie is listed. If the
site answers 403 or 429 the bot waits at least a minute. If it cannot see the
site for 5 minutes it emails you to check by hand.

How the real site works is written down in [SITE_NOTES.md](SITE_NOTES.md).

## Status (2026-12-16)

Checked against the real site, using *Dune: Part Three*, which was on sale:
all four stages (emails printed, not sent), the seat picker, and the
pre-selection script on a real seat map.

Not checked: holding a seat, checkout and payment (they need your sign-in and
the site's security check), and Doomsday's own sale, which has not opened.

## Setup

```powershell
cd doomsday-bot
python -m venv .venv
.venv\Scripts\Activate.ps1      # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
copy config.example.toml config.toml
```

Edit `config.toml`: `[target]` (branches, dates, times), `[seats]` (how many,
which rows) and `[email].to`.

### Chrome seat helper (once)

1. Open `chrome://extensions` and turn on **Developer mode** (top right).
2. **Load unpacked**, then choose the `chrome-helper` folder.
3. Sign in on <https://starcineplex.com/login> and stay signed in. Seats
   cannot be held without an account.

### Gmail app password

1. Google Account -> Security -> turn on 2-Step Verification (required).
2. Security -> App passwords -> generate one for "Mail".
3. Run `python -m doomsday_bot set-password` and type it there. It is kept in
   Windows Credential Manager, not in a file. `BOT_EMAIL_USER` and
   `BOT_EMAIL_PASS` still work and win if both are set.

Without a Gmail login the bot still runs: it beeps, opens the seat page and
writes each alert to `alerts.log` instead of emailing it.

## Live dashboard

While the bot runs, open <http://127.0.0.1:47614> on the same PC: check number,
time of each check, seconds between them, and whether tickets are open.

## Commands

```powershell
python -m doomsday_bot shows        # live showtimes, your matches, the seats it would pick
python -m doomsday_bot test-email   # verify Gmail SMTP creds, sends one email
python -m doomsday_bot inspect      # fetch the real pages, save to inspect_out/
python -m doomsday_bot run          # loop forever, jittered 10-30s polling, backoff on errors
python -m doomsday_bot run --once --dry-run   # one check, emails printed instead of sent
python -m doomsday_bot run --once   # single check and exit (what GitHub Actions uses)
```

`inspect` never sends email or touches state; it only writes
`inspect_out/*.html`, `*.txt` and `summary.json` for review.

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
powershell -ExecutionPolicy Bypass -File install-autostart.ps1
```

This adds the scheduled task "Doomsday Bot": it starts at login, and every 5
minutes Windows checks it and restarts it if it stopped. Log: `bot.log`.
Remove it with `install-autostart.ps1 -Remove`.

The bot keeps the PC from falling asleep by itself. Closing the lid, shutting
down or signing out still stops it.

## Show the dashboard to friends

```powershell
cloudflared tunnel --no-autoupdate --url http://127.0.0.1:47614
```

It prints a public `https://....trycloudflare.com` address. Anyone with the
address can look, nobody can change anything. The name can take a few minutes
to work. Closing cloudflared ends the link, and the next start gives a new one.
