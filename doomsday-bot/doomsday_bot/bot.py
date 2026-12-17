"""Core logic for the Avengers: Doomsday / Star Cineplex ticket-alert bot.

Two ways to read the site:
* source = "api" (default): the public JSON API behind starcineplex.com, see
  api.py and SITE_NOTES.md. Checked against the real site on 2026-12-16.
* source = "html": the older text-based page detection, kept as a fallback.
  The real pages build their showtimes in the browser, so this mode needs
  render_js = true and has not been verified for showtimes.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import re
import smtplib
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from . import api, blockbuster
from .dashboard import Dashboard

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    import tomli as tomllib  # type: ignore[no-redef]

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment,misc]

LOG = logging.getLogger("doomsday_bot")

# Keywords that mean "this button/link is a payment or final-confirm step" —
# the autofill code refuses to click anything whose visible text matches one
# of these. This list is deliberately broad; a false positive just means the
# bot stops a step earlier than strictly necessary, which is the safe side.
PAYMENT_KEYWORDS = [
    "pay",
    "payment",
    "checkout",
    "check out",
    "confirm",
    "confirm order",
    "confirm booking",
    "place order",
    "proceed to pay",
    "pay now",
    "complete purchase",
    "purchase",
    "finalize",
    "finish booking",
    "sslcommerz",
    "ssl commerz",
    "card payment",
    "bkash",
    "nagad",
    "rocket",
]

STAGE_SUBJECTS = {
    "stage1": "Avengers: Doomsday is now listed on Star Cineplex",
    "stage2": "Showtimes / booking link are live for Avengers: Doomsday",
    "stage3": "A showtime matches your hall/date/time -- Avengers: Doomsday",
    "stage4": "Seat/price update for your matched Avengers: Doomsday showtime",
}


class PaymentStepReached(Exception):
    """Raised when autofill finds a pay/confirm-looking control and stops."""


# --------------------------------------------------------------------------
# Config / state
# --------------------------------------------------------------------------

def load_config(path: str) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def load_state(path: Path) -> dict:
    if path.exists():
        return json.loads(path.read_text())
    return {}


def save_state(path: Path, state: dict) -> None:
    path.write_text(json.dumps(state, indent=2, default=str))


def snapshot_hash(data: Any) -> str:
    blob = json.dumps(data, sort_keys=True, default=str, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _tz(cfg: dict):
    name = cfg.get("email", {}).get("timezone", "Asia/Dhaka")
    if ZoneInfo is None:
        return None
    try:
        return ZoneInfo(name)
    except Exception:
        LOG.warning("Unknown timezone %r, falling back to naive local time", name)
        return None


def _now(cfg: dict) -> datetime:
    tz = _tz(cfg)
    return datetime.now(tz) if tz else datetime.now()


# --------------------------------------------------------------------------
# Email
# --------------------------------------------------------------------------

KEYRING_SERVICE = "doomsday-bot"


class NoLogin(RuntimeError):
    pass


def get_credentials() -> tuple[str, str]:
    """Environment first, then Windows Credential Manager (see set-password)."""
    user, pw = os.environ.get("BOT_EMAIL_USER"), os.environ.get("BOT_EMAIL_PASS")
    if not (user and pw):
        try:
            import keyring

            user = keyring.get_password(KEYRING_SERVICE, "user")
            pw = keyring.get_password(KEYRING_SERVICE, "app-password")
        except Exception:
            LOG.debug("No keyring available", exc_info=True)
    if not user or not pw:
        raise NoLogin("No Gmail login found. Run: python -m doomsday_bot set-password")
    return user, pw


def send_email(cfg: dict, subject: str, body: str) -> None:
    if cfg.get("dry_run"):
        print(f"\n----- EMAIL (dry run, not sent) -----\nSubject: {subject}\n\n{body}\n-----", flush=True)
        return
    try:
        user, pw = get_credentials()
    except NoLogin:
        # No app password: keep the alert in a file, so something else can pass it on.
        with open("alerts.log", "a", encoding="utf-8") as f:
            f.write(f"ALERT {subject}\n{body}\n=====\n")
        LOG.warning("No Gmail login; alert written to alerts.log: %s", subject)
        return

    to_addr = cfg["email"]["to"]
    from_name = cfg["email"].get("from_name", "Doomsday Bot")

    msg = MIMEText(body, _charset="utf-8")
    msg["Subject"] = subject
    msg["From"] = f"{from_name} <{user}>"
    msg["To"] = to_addr

    with smtplib.SMTP("smtp.gmail.com", 587, timeout=30) as smtp:
        smtp.starttls()
        smtp.login(user, pw)
        smtp.sendmail(user, [to_addr], msg.as_string())
    LOG.info("Sent email: %s", subject)


# --------------------------------------------------------------------------
# Fetching
# --------------------------------------------------------------------------

# One keep-alive session for the whole run: skips a fresh TCP+TLS handshake
# on every poll, which matters once polling drops to a few seconds.
_SESSION = requests.Session()
_SESSION.headers["User-Agent"] = "Mozilla/5.0 (compatible; DoomsdayBot/0.1; personal use)"


def fetch_html(url: str, render_js: bool = False, headless: bool = True, timeout: int = 20) -> str:
    if not render_js:
        resp = _SESSION.get(url, timeout=timeout)
        resp.raise_for_status()
        return resp.text

    # Lazily imported: only needed when render_js is actually used, so
    # `pip install -r requirements.txt` without `playwright install` still
    # lets the non-JS parts of the bot run.
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        try:
            page = browser.new_page()
            page.goto(url, timeout=timeout * 1000)
            page.wait_for_load_state("networkidle", timeout=timeout * 1000)
            return page.content()
        finally:
            browser.close()


# --------------------------------------------------------------------------
# Stage detection (all text-based, on purpose — no fixed CSS selectors,
# because the real page structure has not been confirmed)
# --------------------------------------------------------------------------

_TIME_RE = re.compile(r"\b\d{1,2}[:.]\d{2}\s*(?:am|pm)?\b", re.IGNORECASE)
_PRICE_RE = re.compile(r"(?:tk\.?|৳|bdt)\s?\d+(?:[.,]\d+)?", re.IGNORECASE)
_SEAT_RE = re.compile(r"\d+\s*(?:seats?\s*(?:left|available)?)", re.IGNORECASE)


def _title_variants(cfg: dict) -> list[str]:
    titles = [cfg["movie"]["title"]] + list(cfg["movie"].get("title_aliases", []))
    return [t.lower() for t in titles if t]


def stage1_listed(html: str, cfg: dict) -> Optional[dict]:
    """Is the movie mentioned anywhere on this page at all?"""
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ", strip=True).lower()
    for t in _title_variants(cfg):
        if t in text:
            return {"found": True, "matched_title": t}
    return None


def stage2_showtimes_live(html: str, cfg: dict) -> Optional[dict]:
    """Does the movie's page show a booking link or anything time-shaped?"""
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ", strip=True).lower()
    if not any(t in text for t in _title_variants(cfg)):
        return None

    booking_links = sorted(
        {
            a.get("href")
            for a in soup.find_all("a")
            if a.get("href")
            and any(k in (a.get_text() or "").lower() for k in ("book", "buy ticket", "showtime", "ticket"))
        }
    )
    time_tokens = sorted(set(_TIME_RE.findall(text)))[:50]

    if booking_links or time_tokens:
        return {"booking_links": booking_links, "time_tokens": time_tokens}
    return None


def _parse_time_to_minutes(s: str) -> Optional[int]:
    s = s.strip().lower().replace(".", ":")
    m = re.match(r"^(\d{1,2}):(\d{2})\s*(am|pm)?$", s)
    if not m:
        return None
    hh, mm, ap = int(m.group(1)), int(m.group(2)), m.group(3)
    if ap == "pm" and hh != 12:
        hh += 12
    if ap == "am" and hh == 12:
        hh = 0
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return None
    return hh * 60 + mm


def _time_in_window(candidate: str, start_hhmm: str, end_hhmm: str) -> bool:
    c = _parse_time_to_minutes(candidate)
    s = _parse_time_to_minutes(start_hhmm)
    e = _parse_time_to_minutes(end_hhmm)
    if c is None or s is None or e is None:
        return False
    return s <= c <= e


def stage3_matching_showtime(html: str, cfg: dict) -> Optional[dict]:
    """Does any block of the page mention our hall + date, with a time in our window?"""
    target = cfg["target"]
    target_hall = str(target["hall"]).strip().lower()
    target_date = str(target["date"]).strip().lower()
    start, end = target["time_window_start"], target["time_window_end"]

    soup = BeautifulSoup(html, "html.parser")
    blocks = [el.get_text(" ", strip=True) for el in soup.find_all(["div", "li", "tr", "section", "article", "p"])]

    # Only hall/date/time go into the snapshot that gets hashed -- anything
    # else in the block (price, seat counts, ...) is stage 4's concern, and
    # must not make stage 3 re-fire when only that changes.
    matches = []
    for block in blocks:
        low = block.lower()
        if target_hall in low and target_date in low:
            for t in _TIME_RE.findall(low):
                if _time_in_window(t, start, end):
                    entry = {"hall": target["hall"], "date": target["date"], "time": t}
                    if entry not in matches:
                        matches.append(entry)

    if matches:
        return {"matches": matches}
    return None


def stage4_seats_and_price(html: str, cfg: dict) -> Optional[dict]:
    """Once a showtime matches, has the seat/price info around it changed?"""
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ", strip=True)
    prices = sorted({p.lower() for p in _PRICE_RE.findall(text)})
    seats = sorted({s.lower() for s in _SEAT_RE.findall(text)})
    if not prices and not seats:
        return None
    return {"prices": prices, "seat_info": seats}


# --------------------------------------------------------------------------
# One check cycle
# --------------------------------------------------------------------------

def _get_json(url: str) -> Any:
    resp = _SESSION.get(url, timeout=15)
    resp.raise_for_status()
    return resp.json()


_CINEPLEX = api.Cineplex(_get_json)
_LAST_MOVIE_CHECK = 0.0


def _get_text(url: str) -> str:
    resp = _SESSION.get(url, timeout=15)
    resp.raise_for_status()
    return resp.text


_BLOCKBUSTER = blockbuster.Blockbuster(_get_text)
_BLOCKBUSTER_PAUSED_UNTIL = 0.0


def add_blockbuster(cfg: dict, results: dict[str, Optional[dict]]) -> None:
    """Blockbuster Jamuna goes above every Star Cineplex hall: on the dashboard,
    in the alert and in the seat page that is opened. A failure there never
    stops the Star Cineplex check."""
    global _BLOCKBUSTER_PAUSED_UNTIL
    bb = cfg.get("blockbuster", {})
    if not bb.get("enabled", True) or time.monotonic() < _BLOCKBUSTER_PAUSED_UNTIL:
        return
    t = api.targets(cfg)
    try:
        shows = _BLOCKBUSTER.shows(t["dates"], bb.get("interval_seconds", 20))
    except Exception as e:
        LOG.warning("Blockbuster schedule failed (%s); trying again in a minute", e)
        _BLOCKBUSTER_PAUSED_UNTIL = time.monotonic() + 60
        return
    titles = _title_variants(cfg)
    found = blockbuster.matching(shows, titles, t["start"], t["end"])
    listed = bool(blockbuster.matching(shows, titles, "00:00", "23:59"))
    if results.get("stage1") is not None:
        results["stage1"]["_halls"] = [blockbuster.hall_entry(found, listed)] + results["stage1"].get("_halls", [])
    if not found:
        return
    mine = [blockbuster.as_show(s) for s in found]
    stage3 = results.get("stage3") or {"matches": [], "_shows": []}
    stage3["matches"] = [{k: s[k] for k in ("branch", "screen", "date", "time", "format", "url")} for s in mine] + stage3["matches"]
    stage3["_shows"] = mine + stage3["_shows"]
    results["stage3"] = stage3


def _seat_band(show: dict) -> str:
    """Coarse on purpose: exact counts change every few seconds."""
    left, total = show["available"], show["total"]
    if left is None or not total:
        return "unknown"
    if left == 0:
        return "SOLD OUT"
    for limit, name in ((0.1, "under 10% left"), (0.25, "under 25% left"), (0.5, "under half left")):
        if left / total < limit:
            return name
    return "over half left"


def run_api_check(cfg: dict) -> dict[str, Optional[dict]]:
    """Same four stages, from the JSON API. Normally one small request per check.

    Keys starting with "_" are for the alert only and are not part of the
    snapshot, so they never cause a repeat email.
    """
    global _LAST_MOVIE_CHECK
    results: dict[str, Optional[dict]] = {"stage1": None, "stage2": None, "stage3": None, "stage4": None}

    refresh = not _LAST_MOVIE_CHECK or time.monotonic() - _LAST_MOVIE_CHECK > 600
    try:
        movie = _CINEPLEX.movie(cfg["movie"]["slug"], refresh=refresh)
    except requests.HTTPError as e:
        if e.response is not None and e.response.status_code == 404:
            return results  # not listed yet
        raise
    if refresh:
        _LAST_MOVIE_CHECK = time.monotonic()
    results["stage1"] = {"title": api._en(movie["title"]), "release_date_bd": movie.get("localReleaseDate")}

    shows = _CINEPLEX.shows(movie["id"])
    results["stage1"]["_halls"] = api.hall_status(shows, cfg, _now(cfg), _CINEPLEX.branch_pages)
    if not shows:
        return results
    days = sorted({(s["date"], s["branch"], "on sale" if s["status"].lower() == "selling" else s["status"]) for s in shows})
    results["stage2"] = {"shows": [" | ".join(d) for d in days]}

    matches = api.match_shows(shows, cfg, _now(cfg), include_full=True)
    if not matches:
        return results
    free = [s for s in matches if api.is_selling(s)]
    if free:
        results["stage3"] = {
            "matches": [{k: s[k] for k in ("branch", "screen", "date", "time", "format", "url")} for s in free],
            "_shows": free,
        }
    # Stage 4 also lists full shows, so a seat that comes back is reported.
    results["stage4"] = {
        "seats": [f"{s['date']} {s['time']} {s['branch']} {s['screen']}: {_seat_band(s)}, Tk {s['prices']}" for s in matches]
    }
    return results


def run_single_check(cfg: dict) -> dict[str, Optional[dict]]:
    if cfg.get("source", "api") == "api":
        results = run_api_check(cfg)
        add_blockbuster(cfg, results)
        return results
    render_js = cfg.get("browser", {}).get("render_js", False)
    headless = cfg.get("browser", {}).get("headless_for_render", True)

    results: dict[str, Optional[dict]] = {"stage1": None, "stage2": None, "stage3": None, "stage4": None}

    list_html = fetch_html(cfg["urls"]["movie_list"], render_js=render_js, headless=headless)
    results["stage1"] = stage1_listed(list_html, cfg)
    if not results["stage1"]:
        return results

    detail_url = cfg["urls"]["movie_detail"]
    detail_html = fetch_html(detail_url, render_js=render_js, headless=headless)
    results["stage2"] = stage2_showtimes_live(detail_html, cfg)
    if not results["stage2"]:
        return results
    results["stage2"]["booking_links"] = sorted(
        {urljoin(detail_url, href) for href in results["stage2"]["booking_links"]}
    )

    results["stage3"] = stage3_matching_showtime(detail_html, cfg)
    if not results["stage3"]:
        return results

    results["stage4"] = stage4_seats_and_price(detail_html, cfg)
    return results


def _buy_links(cfg: dict, results: dict[str, Optional[dict]]) -> list[str]:
    links = list((results.get("stage2") or {}).get("booking_links", []))
    fallback = cfg.get("urls", {}).get("booking_base")
    if not links and fallback:
        links = [fallback]
    return links


def _public(data: Any) -> Any:
    return {k: v for k, v in data.items() if not k.startswith("_")} if isinstance(data, dict) else data


_EMAIL_RETRY_AT = 0.0


def process_results(cfg: dict, state: dict, results: dict[str, Optional[dict]]) -> dict:
    global _EMAIL_RETRY_AT
    fresh = {}
    for stage, data in results.items():
        if data is not None:
            h = snapshot_hash(_public(data))
            if state.get(f"{stage}_hash") != h:
                fresh[stage] = h
    if "stage3" in fresh and cfg.get("source", "api") == "api":
        # Only a show not mailed before counts; one selling out must not re-alert.
        ids = [s["id"] for s in results["stage3"]["_shows"]]
        if set(ids) <= set(state.get("mailed_shows", [])):
            del fresh["stage3"]
    if "stage4" in fresh:
        if "stage3" in fresh:  # the match email already says it all
            state["stage4_hash"] = fresh.pop("stage4")
            state["stage4_at"] = time.time()
        elif time.time() - state.get("stage4_at", 0) < 300:  # at most one seat update per 5 minutes
            del fresh["stage4"]
    if not fresh:
        return state

    # Speed first: get the seat page on screen before any (slow) email goes out.
    # While email is failing this still runs, but only for shows not seen yet.
    waiting = time.monotonic() < _EMAIL_RETRY_AT
    seat_note = ""
    if "stage3" in fresh:
        ids = {s["id"] for s in results["stage3"].get("_shows", [])}
        seen = set(state.get("seen_shows", []))
        if not waiting or ids - seen:
            seat_note = _open_best_show(cfg, state, results["stage3"])
            state["seen_shows"] = sorted(ids | seen)
    elif "stage2" in fresh and not state.get("stage2_hash") and cfg.get("browser", {}).get("alarm", True):
        # First showtimes anywhere, though not the ones in [target]: still worth a look.
        threading.Thread(target=_alarm, daemon=True).start()
    if waiting:
        return state

    if cfg.get("source", "api") == "api":
        buy_links = [s["url"] for s in (results.get("stage3") or {}).get("_shows", [])][:5]
        if not buy_links and results.get("stage2"):
            buy_links = [f"{api.SITE}/movies/{cfg['movie']['slug']}"]
    else:
        buy_links = _buy_links(cfg, results) if results.get("stage2") else []

    for stage in sorted(fresh, key=lambda s: s != "stage3"):  # the most urgent one is mailed first
        subject = STAGE_SUBJECTS[stage].replace("Avengers: Doomsday", cfg["movie"]["title"])
        # Buy link goes first, so it is one tap from the phone notification.
        buy_block = "".join(f"BUY HERE: {link}\n" for link in buy_links)
        body = (
            f"{buy_block}\n{subject}\n\n{seat_note if stage == 'stage3' else ''}"
            f"Details:\n{json.dumps(_public(results[stage]), indent=2, ensure_ascii=False)}\n\n"
            f"Checked at: {_now(cfg).isoformat(timespec='seconds')}"
        )
        try:
            send_email(cfg, subject, body)
        except Exception:
            # Not marked as sent, so it is retried; polling goes on meanwhile.
            LOG.exception("Email failed, trying again later: %s", subject)
            _EMAIL_RETRY_AT = time.monotonic() + 60
            return state
        state[f"{stage}_hash"] = fresh[stage]
        if stage == "stage4":
            state["stage4_at"] = time.time()
        if stage == "stage3":
            mailed = {s["id"] for s in results["stage3"].get("_shows", [])}
            state["mailed_shows"] = sorted(mailed | set(state.get("mailed_shows", [])))
    return state


def _maybe_send_heartbeat(cfg: dict, state: dict) -> dict:
    hour = cfg.get("email", {}).get("daily_heartbeat_hour_local", 9)
    now = _now(cfg)
    last = state.get("last_heartbeat")
    last_dt = datetime.fromisoformat(last) if last else None
    already_today = last_dt is not None and last_dt.date() == now.date()
    if now.hour >= hour and not already_today:
        send_email(
            cfg,
            "Doomsday bot -- still watching",
            f"Still polling Star Cineplex as of {now.isoformat()}. No action needed.",
        )
        state["last_heartbeat"] = now.isoformat()
    return state


# --------------------------------------------------------------------------
# Seat page: opened in the person's own browser, seats pre-selected by the
# small extension in chrome-helper/. Nothing here holds a seat or pays.
# --------------------------------------------------------------------------

def _open_best_show(cfg: dict, state: dict, stage3: Optional[dict]) -> str:
    shows = (stage3 or {}).get("_shows") or []
    if not shows:  # html mode
        _maybe_open_booking_and_autofill(cfg, cfg.get("urls", {}).get("booking_base"))
        return ""

    best, groups = shows[0], []
    # Blockbuster (always first when it has a show) has no seat map to read.
    for show in [] if best["id"].startswith("bb:") else shows[:3]:  # first match with enough seats together
        try:
            groups = api.pick_seats(_CINEPLEX.availability(show["id"]), cfg)
        except Exception:
            LOG.exception("Could not read the seat map of %s", show["url"])
            groups = []
        if groups:
            best = show
            break

    opened = state.setdefault("opened_shows", [])
    if best["id"] not in opened and os.environ.get("GITHUB_ACTIONS") != "true":
        opened.append(best["id"])
        if cfg.get("browser", {}).get("auto_open", True):
            open_in_browser(best["url"] + pick_hash(groups), cfg.get("browser", {}).get("chrome_profile", ""))
        if cfg.get("browser", {}).get("alarm", True):
            threading.Thread(target=_alarm, daemon=True).start()

    lines = [
        f"Best match: {best['branch']}, {best['screen']}, {best['date']} {best['time']} {best['format']}",
        best["url"],
    ]
    if groups:
        lines.append("Best seats right now: " + "  or  ".join(", ".join(g) for g in groups[:4]))
    else:
        lines.append("No free seats side by side were found; pick by hand.")
    hold = f" The seats are held for {best['hold_minutes']} minutes after you press Continue." if best["hold_minutes"] else ""
    lines.append("Your part: sign in, press Continue, pass the security check, pay." + hold)
    return "\n".join(lines) + "\n\n"


def pick_hash(groups: list[list[str]]) -> str:
    return "#pick=" + "|".join(",".join(g) for g in groups) if groups else ""


def open_in_browser(url: str, profile: str = "") -> None:
    """Chrome if it is installed (the helper extension lives there), else the default browser.

    Naming the profile skips Chrome's "Who's using Chrome?" window, which would
    otherwise sit in front of the seat page.
    """
    LOG.info("Opening %s", url)
    for root in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"):
        base = os.environ.get(root)
        exe = Path(base) / "Google/Chrome/Application/chrome.exe" if base else None
        if exe and exe.exists():
            subprocess.Popen([str(exe), *([f"--profile-directory={profile}"] if profile else []), url])
            return
    import webbrowser

    webbrowser.open(url)


def _alarm() -> None:
    try:
        import winsound

        for _ in range(12):
            winsound.Beep(1200, 350)
            winsound.Beep(900, 350)
    except Exception:
        LOG.debug("No alarm sound here", exc_info=True)


# --------------------------------------------------------------------------
# Autofill (html mode only; stops before payment, on purpose)
# --------------------------------------------------------------------------

def _maybe_open_booking_and_autofill(cfg: dict, booking_url: Optional[str]) -> None:
    if os.environ.get("GITHUB_ACTIONS") == "true":
        LOG.info("Running in GitHub Actions: skipping browser auto-open/autofill (no GUI here).")
        return

    if not booking_url:
        return

    try:
        import webbrowser

        webbrowser.open(booking_url)
    except Exception:
        LOG.exception("Could not auto-open the booking page; open it yourself: %s", booking_url)

    if cfg.get("autofill", {}).get("enabled"):
        try:
            autofill_booking_page(booking_url, cfg)
        except PaymentStepReached as e:
            LOG.warning("Autofill stopped on purpose, right before a pay/confirm step: %s", e)
        except Exception:
            LOG.exception("Autofill failed; finish the booking manually at %s", booking_url)


def autofill_booking_page(url: str, cfg: dict) -> None:
    """Best-effort fill of simple text fields, then refuse to go further.

    This intentionally never clicks "next"/"select seat"/navigation controls
    on its own, because the real booking flow has never been observed. It
    only fills fields it can find by label or placeholder text, then scans
    every button/link on the page and raises PaymentStepReached if any of
    them look like a pay/confirm step -- at which point it stops and leaves
    the browser open (non-headless by default) for you to finish and pay
    yourself.
    """
    from playwright.sync_api import sync_playwright

    headless = cfg.get("browser", {}).get("headless_for_autofill", False)
    fields: dict[str, str] = cfg.get("autofill", {}).get("fields", {})

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        page = browser.new_page()
        page.goto(url, timeout=30000)

        for label_hint, value in fields.items():
            try:
                _best_effort_fill(page, label_hint, str(value))
            except Exception:
                LOG.warning("Could not autofill field %r; fill it in yourself", label_hint)

        try:
            _guard_against_payment_step(page)
        finally:
            if headless:
                browser.close()
            # If not headless, leave the window open so the user can finish.


def _best_effort_fill(page, label_hint: str, value: str) -> None:
    locator = page.get_by_label(label_hint, exact=False)
    if locator.count() == 0:
        locator = page.get_by_placeholder(label_hint)
    if locator.count() > 0:
        locator.first.fill(value)


def _guard_against_payment_step(page) -> None:
    clickable = page.locator("button, a[role=button], input[type=submit]")
    for i in range(clickable.count()):
        el = clickable.nth(i)
        try:
            label = (el.inner_text() or "").strip().lower()
        except Exception:
            continue
        if any(k in label for k in PAYMENT_KEYWORDS):
            raise PaymentStepReached(f"found control {label!r} -- refusing to click it")


# --------------------------------------------------------------------------
# Polling loop
# --------------------------------------------------------------------------

def _keep_pc_awake() -> None:
    """Stops idle sleep while this process runs. Closing the lid still sleeps."""
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)


def _single_instance_lock() -> Optional[socket.socket]:
    sock = socket.socket()
    try:
        sock.bind(("127.0.0.1", 47613))
        return sock
    except OSError:
        sock.close()
        return None


def _retry_wait(exc: Exception, backoff: float) -> float:
    """Ease off properly when the site itself says so."""
    resp = getattr(exc, "response", None)
    if resp is not None and resp.status_code in (401, 403, 429):
        after = resp.headers.get("Retry-After", "")
        return max(backoff, float(after) if after.isdigit() else 60)
    return backoff + random.uniform(0, backoff * 0.2)


def _warn_if_blind(cfg: dict, state: dict, failing_for: float, exc: Exception) -> None:
    """A silent bot is worse than none: say so after 5 bad minutes, at most every 6 hours."""
    if failing_for < 300 or time.time() - state.get("last_blind_warning", 0) < 6 * 3600:
        return
    state["last_blind_warning"] = time.time()
    try:
        send_email(
            cfg,
            "Doomsday bot CANNOT SEE the site -- check tickets yourself",
            f"{api.SITE}/movies/{cfg['movie'].get('slug', '')}\n\nEvery check has failed for 5 minutes. "
            f"Last error: {exc}\nIt keeps trying.",
        )
    except Exception:
        LOG.exception("Could not send the warning email either")


_BEST_SEATS: dict[str, tuple[float, list[str]]] = {}
_BEST_SEATS_PAUSED_UNTIL = 0.0


def _add_best_seats(cfg: dict, halls: list[dict]) -> None:
    """Live best seats for the dashboard. One seat map per check, oldest first,
    and only after the alerts went out, so this never holds them up."""
    global _BEST_SEATS_PAUSED_UNTIL
    released = [h for h in halls if h["show_id"]]
    if released and time.monotonic() > _BEST_SEATS_PAUSED_UNTIL:
        show_id = min((h["show_id"] for h in released), key=lambda i: _BEST_SEATS.get(i, (0.0, []))[0])
        try:
            _BEST_SEATS[show_id] = (time.monotonic(), api.best_seats(_CINEPLEX.availability(show_id), cfg))
        except Exception as e:
            LOG.warning("Seat map for the dashboard failed (%s); pausing it for a minute", e)
            _BEST_SEATS_PAUSED_UNTIL = time.monotonic() + 60
    for h in released:
        if h["show_id"] in _BEST_SEATS:
            h["best"] = _BEST_SEATS[h["show_id"]][1]


def _board_status(results: dict) -> str:
    for stage, status in (("stage3", "open"), ("stage2", "other"), ("stage1", "waiting")):
        if results.get(stage):
            return status
    return "unlisted"


def _board_target(cfg: dict) -> list[str]:
    t = cfg.get("target", {})
    halls = t.get("halls") or t.get("hall") or "Any hall"
    when = api.targets(cfg)
    return [
        *([halls] if isinstance(halls, str) else halls),
        f"{', '.join(when['dates']) or 'Any date'}, shows from {when['start']} to {when['end']}",
    ]


def run_loop(cfg: dict, state_path: Path, once: bool = False) -> None:
    lock = None if once else _single_instance_lock()
    if not once:
        if lock is None:
            LOG.info("The bot is already running; nothing to do.")
            return
        _keep_pc_awake()
    state = load_state(state_path)
    polling = cfg.get("polling", {})
    backoff_max = polling.get("backoff_max_seconds", 900)
    # Once the movie is listed, tickets can open and sell out within ~30s,
    # so poll in a short "burst" interval and recover from errors fast.
    listed = bool(state.get("stage1_hash"))
    backoff = _backoff_start(polling, listed)
    failing_since: Optional[float] = None
    checks = 0
    last_ok_log = float("-inf")
    board = Dashboard(cfg["movie"]["title"], _board_target(cfg), None if once else state_path.with_name("check_count.txt"))
    if not once:
        board.start()
    while True:
        began = time.time()
        try:
            results = run_single_check(cfg)
            failing_since = None
            before = json.dumps(state, default=str)
            state = process_results(cfg, state, results)
            listed = results["stage1"] is not None
            backoff = _backoff_start(polling, listed)
            if not once:
                try:
                    state = _maybe_send_heartbeat(cfg, state)
                except Exception:
                    LOG.exception("Daily email failed")
                    state["last_heartbeat"] = _now(cfg).isoformat()
            if json.dumps(state, default=str) != before:
                save_state(state_path, state)
        except Exception as e:
            if once:
                raise
            wait = _retry_wait(e, backoff)
            LOG.warning("Check failed (%s); next try in %.0fs", e, wait)
            board.record(began, False, "failed", wait)
            failing_since = failing_since or time.monotonic()
            _warn_if_blind(cfg, state, time.monotonic() - failing_since, e)
            time.sleep(wait)
            # Once listed, never wait long: that is when a slot is easily missed.
            backoff = min(backoff * 2, 60 if listed else backoff_max)
            continue

        if once:
            return
        checks += 1
        if time.monotonic() - last_ok_log > 600:  # a sign of life every 10 minutes
            last_ok_log = time.monotonic()
            LOG.info("Check %d ok: %s", checks, ", ".join(s for s, d in results.items() if d) or "not listed")
        halls = (results["stage1"] or {}).get("_halls") or []
        _add_best_seats(cfg, halls)
        wait = _next_interval(polling, listed)
        board.record(began, True, _board_status(results), wait, halls)
        time.sleep(wait)


def _next_interval(polling: dict, listed: bool) -> float:
    if listed:
        return random.uniform(polling.get("burst_min_interval_seconds", 2), polling.get("burst_max_interval_seconds", 5))
    return random.uniform(polling.get("min_interval_seconds", 10), polling.get("max_interval_seconds", 30))


def _backoff_start(polling: dict, listed: bool) -> float:
    if listed:
        return polling.get("burst_backoff_initial_seconds", 5)
    return polling.get("backoff_initial_seconds", 30)


# --------------------------------------------------------------------------
# CLI command implementations
# --------------------------------------------------------------------------

def cmd_set_password() -> None:
    """Stores the Gmail login in Windows Credential Manager, never in a file."""
    import getpass

    import keyring

    user = input("Gmail address to send alerts from: ").strip()
    pw = getpass.getpass("Gmail app password, 16 letters (typing stays hidden): ").replace(" ", "")
    if not user or not pw:
        print("Nothing saved.")
        return
    keyring.set_password(KEYRING_SERVICE, "user", user)
    keyring.set_password(KEYRING_SERVICE, "app-password", pw)
    print("Saved in Windows Credential Manager as 'doomsday-bot'.")


def cmd_shows(cfg: dict) -> None:
    """What the bot sees right now, and which seats it would choose."""
    movie = _CINEPLEX.movie(cfg["movie"]["slug"])
    shows = _CINEPLEX.shows(movie["id"])
    matches = api.match_shows(shows, cfg, _now(cfg))
    print(f"{api._en(movie['title'])}: {len(shows)} live shows, {len(matches)} match your [target]")
    for s in matches[:10]:
        print(
            f"  {s['date']} {s['time']} {s['format']:3} {s['branch']}, {s['screen']}: "
            f"{s['available']} of {s['total']} free, Tk {s['prices']}"
        )
    if matches:
        groups = api.pick_seats(_CINEPLEX.availability(matches[0]["id"]), cfg)
        print("Seats for the first one:", "  or  ".join(", ".join(g) for g in groups) or "none side by side")
        print(matches[0]["url"] + pick_hash(groups))


def cmd_inspect(cfg: dict) -> None:
    out_dir = Path("inspect_out")
    out_dir.mkdir(exist_ok=True)
    render_js = cfg.get("browser", {}).get("render_js", False)
    headless = cfg.get("browser", {}).get("headless_for_render", True)

    targets = {
        "home": cfg.get("urls", {}).get("home"),
        "movie_list": cfg.get("urls", {}).get("movie_list"),
        "movie_detail": cfg.get("urls", {}).get("movie_detail"),
    }
    title = cfg["movie"]["title"].lower()
    summary: dict[str, Any] = {}

    for name, url in targets.items():
        if not url:
            continue
        try:
            html = fetch_html(url, render_js=render_js, headless=headless)
        except Exception as e:
            summary[name] = {"url": url, "error": str(e)}
            print(f"[inspect] {name}: FAILED -- {e}")
            continue

        (out_dir / f"{name}.html").write_text(html, encoding="utf-8")
        soup = BeautifulSoup(html, "html.parser")
        text = soup.get_text("\n", strip=True)
        (out_dir / f"{name}.txt").write_text(text, encoding="utf-8")

        hits = [line for line in text.splitlines() if title in line.lower()]
        links = [
            {"text": a.get_text(strip=True), "href": a.get("href")}
            for a in soup.find_all("a")
            if a.get_text(strip=True)
            and (title in a.get_text(strip=True).lower() or "book" in a.get_text(strip=True).lower())
        ]
        summary[name] = {"url": url, "title_hits": hits[:20], "candidate_links": links[:30]}
        print(f"[inspect] {name}: saved {name}.html / {name}.txt -- {len(hits)} title hits, {len(links)} candidate links")

    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\nWrote inspect_out/. Send these files back so detection and config.toml URLs can be fixed against the real site.")


def cmd_test_email(cfg: dict) -> None:
    get_credentials()  # fail loudly here instead of falling back to alerts.log
    send_email(
        cfg,
        "Doomsday bot -- test email",
        "If you got this, BOT_EMAIL_USER / BOT_EMAIL_PASS and the Gmail SMTP setup are working.",
    )
    print("Test email sent -- check your inbox (and spam folder).")


def cmd_run(cfg: dict, once: bool, dry_run: bool = False) -> None:
    if dry_run:
        cfg["dry_run"] = True
    state_path = Path(cfg.get("state", {}).get("path", "state.json"))
    run_loop(cfg, state_path, once=once)
