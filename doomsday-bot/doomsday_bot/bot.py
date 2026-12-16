"""Core logic for the Avengers: Doomsday / Star Cineplex ticket-alert bot.

Detection is text-based (not fixed CSS selectors) because the real page
structure of star-cineplex.com has not been observed by whoever last ran
`inspect` — only against a local mock site. Treat the URLs in
config.example.toml as guesses until `inspect` has been run against the
real site and the output reviewed.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import re
import smtplib
import time
from dataclasses import dataclass
from datetime import datetime
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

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

def send_email(cfg: dict, subject: str, body: str) -> None:
    user = os.environ.get("BOT_EMAIL_USER")
    pw = os.environ.get("BOT_EMAIL_PASS")
    if not user or not pw:
        raise RuntimeError("BOT_EMAIL_USER / BOT_EMAIL_PASS are not set in the environment")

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

def run_single_check(cfg: dict) -> dict[str, Optional[dict]]:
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


def process_results(cfg: dict, state: dict, results: dict[str, Optional[dict]]) -> dict:
    buy_links = _buy_links(cfg, results) if results.get("stage2") else []
    for stage, data in results.items():
        if data is None:
            continue
        key = f"{stage}_hash"
        h = snapshot_hash(data)
        if state.get(key) == h:
            continue  # already alerted for this exact snapshot
        state[key] = h
        subject = STAGE_SUBJECTS[stage]
        # Buy link goes first, so it is one tap from the phone notification.
        buy_block = "".join(f"BUY HERE: {link}\n" for link in buy_links)
        body = (
            f"{buy_block}\n{subject}\n\n"
            f"Details:\n{json.dumps(data, indent=2, ensure_ascii=False)}\n\n"
            f"Checked at: {_now(cfg).isoformat()}"
        )
        send_email(cfg, subject, body)
        if stage == "stage3":
            _maybe_open_booking_and_autofill(cfg, buy_links[0] if buy_links else None)
    return state


def _maybe_send_heartbeat(cfg: dict, state: dict) -> dict:
    hour = cfg.get("email", {}).get("daily_heartbeat_hour_local", 9)
    now = _now(cfg)
    last = state.get("last_heartbeat")
    last_dt = datetime.fromisoformat(last) if last else None
    already_today = last_dt is not None and last_dt.date() == now.date()
    if now.hour == hour and not already_today:
        send_email(
            cfg,
            "Doomsday bot -- still watching",
            f"Still polling Star Cineplex as of {now.isoformat()}. No action needed.",
        )
        state["last_heartbeat"] = now.isoformat()
    return state


# --------------------------------------------------------------------------
# Autofill (stops before payment, on purpose)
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

def run_loop(cfg: dict, state_path: Path, once: bool = False) -> None:
    state = load_state(state_path)
    polling = cfg.get("polling", {})
    backoff_max = polling.get("backoff_max_seconds", 900)
    # Once the movie is listed, tickets can open and sell out within ~30s,
    # so poll in a short "burst" interval and recover from errors fast.
    listed = bool(state.get("stage1_hash"))
    backoff = _backoff_start(polling, listed)
    while True:
        try:
            results = run_single_check(cfg)
            state = process_results(cfg, state, results)
            state = _maybe_send_heartbeat(cfg, state)
            save_state(state_path, state)
            listed = results["stage1"] is not None
            backoff = _backoff_start(polling, listed)
        except Exception:
            LOG.exception("Check failed; backing off %ss", backoff)
            if once:
                raise
            time.sleep(backoff + random.uniform(0, backoff * 0.2))
            backoff = min(backoff * 2, backoff_max)
            continue

        if once:
            return
        time.sleep(_next_interval(polling, listed))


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
    send_email(
        cfg,
        "Doomsday bot -- test email",
        "If you got this, BOT_EMAIL_USER / BOT_EMAIL_PASS and the Gmail SMTP setup are working.",
    )
    print("Test email sent -- check your inbox (and spam folder).")


def cmd_run(cfg: dict, once: bool) -> None:
    state_path = Path(cfg.get("state", {}).get("path", "state.json"))
    run_loop(cfg, state_path, once=once)
