"""Blockbuster Cinemas, Jamuna Future Park: reads its public schedule page.

https://www.blockbusterbd.com/Schedule?date=YYYY-MM-DD is plain HTML (checked
on 2026-12-17): one block per film, one row per hall ("CLUB ROYALE",
"EXPOSURE", ...), and per show either a link to /Booking/Classic/<film id>
(on sale) or a "Booking closed" label. No sign-in or token is needed to read
it. Booking itself (sign-in, seats, payment) is left to the person.

It is a second site, so it is read less often than Star Cineplex: at most once
per `interval_seconds` (default 20), three small pages each time.
"""

from __future__ import annotations

import html as htmllib
import re
import time
from typing import Callable, Optional

SITE = "https://www.blockbusterbd.com"
NAME = "Blockbuster Jamuna"

_BLOCK = re.compile(r'<a class="show-title" href="[^"]*">(.*?)</a>(.*?)(?=<a class="show-title"|</section>|$)', re.S)
_ROW = re.compile(r'<div class="th">(.*?)</div>\s*<div class="times">(.*?)</div>', re.S)
_TIME = re.compile(r'<(a|span) class="time[^"]*"(?: href="([^"]*)")?[^>]*>\s*([0-9]{1,2}:[0-9]{2}\s*[ap]m)\s*</\1>', re.S | re.I)


def _text(s: str) -> str:
    return re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", "", s))).strip()


def _24h(t: str) -> str:
    hh, mm = t.lower().replace(" ", "")[:-2].split(":")
    h = int(hh) % 12 + (12 if t.lower().strip().endswith("pm") else 0)
    return f"{h:02d}:{int(mm):02d}"


def parse_schedule(page: str, date: str) -> list[dict]:
    """Every show on one day's schedule page."""
    out = []
    for title, body in _BLOCK.findall(page):
        for hall, times in _ROW.findall(body):
            hall = _text(hall).lstrip("★◆ ").strip()
            for tag, href, t in _TIME.findall(times):
                out.append(
                    {
                        "title": _text(title),
                        "hall": hall,
                        "date": date,
                        "time": _24h(t),
                        "open": tag.lower() == "a" and bool(href),
                        "url": SITE + href if href else f"{SITE}/Schedule?date={date}",
                    }
                )
    return out


class Blockbuster:
    def __init__(self, get_html: Callable[[str], str]):
        self._get = get_html
        self._last = 0.0
        self._shows: list[dict] = []

    def shows(self, dates: list[str], every: float = 20) -> list[dict]:
        """All shows on these dates; served from memory between refreshes."""
        if time.monotonic() - self._last >= every:
            shows = []
            for d in dates:
                shows += parse_schedule(self._get(f"{SITE}/Schedule?date={d}"), d)
            self._shows, self._last = shows, time.monotonic()
        return self._shows


def matching(shows: list[dict], titles: list[str], start: str, end: str) -> list[dict]:
    """Shows of the film, on sale, inside the time window; earliest date first."""
    keys = [t for t in titles if t] + ["doomsday"]
    hits = [
        s for s in shows
        if any(k in s["title"].lower() for k in keys) and s["open"] and start <= s["time"] <= end
    ]
    return sorted(hits, key=lambda s: (s["date"], s["time"]))


def as_show(s: dict) -> dict:
    """In the shape the rest of the bot uses for a Star Cineplex show."""
    return {
        "id": f"bb:{s['date']}:{s['time']}:{s['hall']}",
        "branch": NAME,
        "screen": s["hall"].title(),
        "date": s["date"],
        "time": s["time"],
        "format": "",
        "status": "Selling",
        "available": None,
        "total": None,
        "hold_minutes": None,
        "prices": {},
        "url": s["url"],
    }


def hall_entry(found: list[dict], any_listed: bool) -> dict:
    """One line for the dashboard, shown above the Star Cineplex halls."""
    best: Optional[dict] = found[0] if found else None
    return {
        "name": NAME,
        "status": "released" if best else ("other_times" if any_listed else "not_released"),
        "url": best["url"] if best else None,
        "branch_url": f"{SITE}/Schedule",
        "when": f"{best['date']} {best['time']}" if best else None,
        "show_id": None,  # no seat map is read for Blockbuster
        "free": None,
        "total": None,
        "best": [],
    }
