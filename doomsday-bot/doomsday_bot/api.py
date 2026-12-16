"""Reads Star Cineplex's public JSON API (see SITE_NOTES.md).

The site's own pages load their data from api.kichole.com. The endpoints used
here answer a plain request with no token. Anything the site gates behind its
browser token, sign-in or Turnstile check (holding a seat, checkout) is left
alone on purpose: the person does that part in their own browser.
"""

from __future__ import annotations

import json
from collections import OrderedDict
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

API = "https://api.kichole.com"
SITE = "https://starcineplex.com"
DEAD_STATUSES = {"cancelled", "completed", "ended", "draft", "rejected"}


def _en(value: Any) -> str:
    return str(value.get("en") or "") if isinstance(value, dict) else str(value or "")


def _as_list(value: Any) -> list[str]:
    if value is None or value == "":
        return []
    items = value if isinstance(value, (list, tuple)) else [value]
    return [str(v).strip() for v in items if str(v).strip()]


def targets(cfg: dict) -> dict:
    """[target] accepts one hall/date or a list, in order of preference.

    A hall is a branch ("Sony") or a branch and a screen ("Sony: Hall 1").
    """
    t = cfg.get("target", {})
    return {
        "halls": [h.lower() for h in _as_list(t.get("halls") or t.get("hall"))],
        "screens": [s.lower() for s in _as_list(t.get("screens"))],
        "dates": _as_list(t.get("dates") or t.get("date")),
        "formats": [f.lower() for f in _as_list(t.get("formats"))],
        "start": t.get("time_window_start", "00:00"),
        "end": t.get("time_window_end", "23:59"),
    }


class Cineplex:
    def __init__(self, get_json: Callable[[str], Any]):
        self._get = get_json
        self._movie: dict[str, dict] = {}
        self._venues: dict[str, str] = {}
        self._halls: dict[str, str] = {}
        self.branch_pages: dict[str, str] = {}  # branch name -> its page, with showtimes per hall

    def movie(self, slug: str, refresh: bool = False) -> dict:
        if refresh or slug not in self._movie:
            self._movie[slug] = self._get(f"{API}/catalog/api/movies/{slug}")
        return self._movie[slug]

    def _load_places(self) -> None:
        venues = self._get(f"{API}/catalog/api/venues")
        self._venues = {v["id"]: _en(v["name"]) for v in venues}
        self.branch_pages = {_en(v["name"]): f"{SITE}/branches/{v['slug']}" for v in venues if v.get("slug")}
        self._halls = {h["id"]: _en(h["name"]) for h in self._get(f"{API}/catalog/api/halls")}

    def shows(self, movie_id: str) -> list[dict]:
        raw = self._get(f"{API}/inventory/api/shows?movieId={movie_id}")
        if not self._venues:
            self._load_places()
        out = []
        for s in raw:
            if str(s.get("status", "")).lower() in DEAD_STATUSES:
                continue
            out.append(
                {
                    "id": s["id"],
                    "branch": self._venues.get(s["venueId"], s["venueId"]),
                    "screen": self._halls.get(s["hallId"], s["hallId"]),
                    "date": s["date"],
                    "time": s["time"][:5],
                    "format": s.get("format") or "",
                    "status": s.get("status") or "",
                    "available": s.get("availableSeats"),
                    "total": s.get("totalSeats"),
                    "hold_minutes": s.get("holdDurationMinutes"),
                    "prices": {p["category"]: p["price"] // 100 for p in s.get("pricing") or []},
                    "url": f"{SITE}/shows/{s['id']}/seats",
                }
            )
        return sorted(out, key=lambda s: (s["date"], s["time"], s["branch"], s["screen"]))

    def availability(self, show_id: str) -> dict:
        return self._get(f"{API}/inventory/api/shows/{show_id}/availability")


def is_selling(show: dict) -> bool:
    return show["status"].lower() == "selling" and (show["available"] is None or show["available"] > 0)


def _fits(wanted: str, show: dict) -> bool:
    branch, _, screen = (part.strip() for part in wanted.partition(":"))
    return branch in show["branch"].lower() and screen in show["screen"].lower()


def match_shows(
    shows: list[dict], cfg: dict, now: Optional[datetime] = None, include_full: bool = False
) -> list[dict]:
    """Shows on sale that fit [target], best preference first."""
    t = targets(cfg)
    now_key = now.strftime("%Y-%m-%d %H:%M") if now else ""
    ranked = []
    for s in shows:
        hall_rank = next((i for i, h in enumerate(t["halls"]) if _fits(h, s)), None)
        if t["halls"] and hall_rank is None:
            continue
        if t["dates"] and s["date"] not in t["dates"]:
            continue
        if t["screens"] and not any(x in s["screen"].lower() for x in t["screens"]):
            continue
        if t["formats"] and s["format"].lower() not in t["formats"]:
            continue
        if not (t["start"] <= s["time"] <= t["end"]):
            continue
        if not is_selling(s) and not (include_full and s["status"].lower() == "selling"):
            continue
        if now_key and f"{s['date']} {s['time']}" <= now_key:
            continue
        date_rank = t["dates"].index(s["date"]) if t["dates"] else 0
        ranked.append(((hall_rank or 0, date_rank, s["date"], s["time"]), s))
    return [s for _, s in sorted(ranked, key=lambda r: r[0])]


def hall_plan(name: str) -> dict:
    """Every seat of a hall, all shown as free: for before its tickets open.

    hall_seats.json was read on 2026-12-16 from other films' shows there.
    """
    if not _PLANS:
        raw = json.loads(Path(__file__).with_name("hall_seats.json").read_text(encoding="utf-8"))
        for place, seats in raw.items():
            branch, _, screen = place.partition("|")
            keys = ("row", "column", "label", "category", "wheelchair")
            _PLANS.append(
                {"branch": branch, "screen": screen, "seats": [dict(zip(keys, s), status="Available") for s in seats]}
            )
    return next((p for p in _PLANS if _fits(name.lower(), p)), {"seats": []})


_PLANS: list[dict] = []


def best_seats(avail: dict, cfg: dict, how_many: int = 10) -> list[str]:
    """The best ten seats in one unbroken line in one row, lowest number first.

    If no row has ten free together, the longest line there is.
    """
    for count in range(how_many, 0, -1):
        line = pick_seats(avail, {**cfg, "seats": {**cfg.get("seats", {}), "count": count}}, max_groups=1)
        if line:
            return sorted(line[0], key=lambda label: (len(label), label))
    return []


def hall_status(
    shows: list[dict], cfg: dict, now: Optional[datetime] = None, branch_pages: Optional[dict] = None
) -> list[dict]:
    """For the dashboard: is each hall in [target] on sale yet?"""
    fitting = match_shows(shows, cfg, now, include_full=True)
    out = []
    for name in _as_list(cfg.get("target", {}).get("halls") or cfg.get("target", {}).get("hall")):
        mine = [s for s in fitting if _fits(name.lower(), s)]
        free = [s for s in mine if is_selling(s)]
        if free:
            status = "released"
        elif mine:
            status = "sold_out"
        elif any(_fits(name.lower(), s) and is_selling(s) for s in shows):
            status = "other_times"
        else:
            status = "not_released"
        best = free[0] if free else None
        branch = name.partition(":")[0].strip().lower()
        plan = hall_plan(name)
        out.append(
            {
                "name": name,
                "status": status,
                "url": best["url"] if best else None,
                "branch_url": next((u for b, u in (branch_pages or {}).items() if branch in b.lower()), None),
                "when": f"{best['date']} {best['time']}" if best else None,
                "show_id": best["id"] if best else None,
                "free": best["available"] if best else None,
                "total": best["total"] if best else len(plan["seats"]) or None,
                "best": None if best else best_seats(plan, cfg),
            }
        )
    return out


def pick_seats(avail: dict, cfg: dict, max_groups: int = 8) -> list[list[str]]:
    """Best groups of seats that are side by side (no aisle between), best first."""
    want = cfg.get("seats", {})
    count = max(1, int(want.get("count", 2)))
    rows_wanted = [r.upper() for r in _as_list(want.get("rows"))]
    classes = [c.lower() for c in _as_list(want.get("classes"))]
    depth = float(want.get("depth", 0.6))  # 0 = row next to the screen, 1 = back row

    rows: "OrderedDict[str, list[dict]]" = OrderedDict()
    for seat in avail.get("seats", []):
        rows.setdefault(seat["row"], []).append(seat)
    # The API lists rows A, B, C ... and the real seat page draws A next to the
    # screen (checked 2026-12-16 at Bashundhara City and Military Museum).
    order = list(rows)
    columns = [s["column"] for seats in rows.values() for s in seats]
    if not columns:
        return []
    middle = (min(columns) + max(columns)) / 2
    half = max((max(columns) - min(columns)) / 2, 1)

    scored = []
    for i, row in enumerate(order):
        if rows_wanted and row.upper() not in rows_wanted:
            continue
        if rows_wanted:
            row_cost = rows_wanted.index(row.upper()) * 0.15
        else:
            off = i / max(len(order) - 1, 1) - depth
            row_cost = off * 2 if off > 0 else -off * 3  # too close to the screen is worse than too far
        free = sorted(
            (
                s
                for s in rows[row]
                if s["status"] == "Available"
                and not s.get("onlineLocked")
                and not s.get("onlineHold")
                and not s.get("wheelchair")
                and (not classes or s["category"].lower() in classes)
            ),
            key=lambda s: s["column"],
        )
        for j in range(len(free) - count + 1):
            group = free[j : j + count]
            if any(b["column"] - a["column"] != 1 for a, b in zip(group, group[1:])):
                continue
            centre = (group[0]["column"] + group[-1]["column"]) / 2
            scored.append((row_cost + abs(centre - middle) / half, [s["label"] for s in group]))
    scored.sort(key=lambda g: g[0])

    # Keep groups that share no seat, so one quick buyer cannot spoil them all.
    picked: list[list[str]] = []
    used: set[str] = set()
    for _, labels in scored:
        if used.isdisjoint(labels):
            picked.append(labels)
            used.update(labels)
        if len(picked) >= max_groups:
            break
    return picked
