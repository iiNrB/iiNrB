"""A small live page that shows the bot checking: http://127.0.0.1:47614

It listens on this PC only, but a Cloudflare tunnel may show it to friends, so
nothing private (addresses, names, file paths) may ever go on it.
A problem here must never stop the bot, so start() swallows its own errors.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

LOG = logging.getLogger(__name__)
PORT = 47614


class Dashboard:
    def __init__(self, title: str, target: list[str], count_file: Path | None = None):
        self._lock = threading.Lock()
        self._recent: deque[dict] = deque(maxlen=40)
        self._info = {"title": title, "target": target, "started": time.time(), "failed": 0}
        self._count_file = count_file  # keeps the check number across restarts
        try:
            self._count = int(count_file.read_text()) if count_file else 0
        except (OSError, ValueError):
            self._count = 0
        self._next_at = 0.0
        self._halls = [{"name": name, "status": "unknown"} for name in target[:-1]]

    def record(self, began: float, ok: bool, status: str, next_in: float, halls: list[dict] | None = None) -> None:
        """One check: when it began, how it went, and when the next one is due."""
        with self._lock:
            last = self._recent[0]["at"] if self._recent else None
            self._count += 1
            self._info["failed"] += not ok
            self._next_at = time.time() + next_in
            self._halls = halls or self._halls  # a failed check keeps the last known state
            self._recent.appendleft(
                {
                    "n": self._count,
                    "at": began,
                    "gap": round(began - last, 1) if last else None,
                    "ok": ok,
                    "status": status,
                }
            )
            try:
                if self._count_file:
                    self._count_file.write_text(str(self._count))
            except OSError:
                pass  # only the number on the page; never worth stopping the bot

    def snapshot(self) -> dict:
        with self._lock:
            return {
                **self._info,
                "now": time.time(),
                "count": self._count,
                "next_at": self._next_at,
                "recent": list(self._recent),
                "halls": self._halls,
            }

    def start(self, port: int = PORT) -> None:
        board = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 15  # drop visitors who connect and say nothing

            def do_GET(self) -> None:
                if self.path == "/status.json":
                    body, kind = json.dumps(board.snapshot()).encode(), "application/json"
                elif self.path == "/":
                    body, kind = PAGE.encode(), "text/html; charset=utf-8"
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:  # stay out of the bot's log
                pass

        try:
            server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            LOG.info("Dashboard: http://127.0.0.1:%d", port)
        except Exception:
            LOG.exception("Dashboard did not start; the bot goes on without it")


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Doomsday bot</title>
<style>
  :root { --bg:#f6f7f5; --card:#fff; --ink:#1b211d; --dim:#5d675f; --line:#dde2dc; --ok:#17703c; --bad:#b3261e; --warn:#8a5a00; }
  @media (prefers-color-scheme: dark) {
    :root { --bg:#121513; --card:#1b1f1c; --ink:#eaefea; --dim:#9da89f; --line:#2d342f; --ok:#63cf8d; --bad:#ff8d84; --warn:#f0bd5a; }
  }
  * { box-sizing:border-box }
  body { margin:0; background:var(--bg); color:var(--ink); font:16px/1.5 "Segoe UI",system-ui,sans-serif; }
  main { max-width:760px; margin:0 auto; padding:28px 16px 48px; }
  h1 { font-size:20px; margin:0; }
  .sub { color:var(--dim); margin:2px 0 20px; }
  ul { margin:8px 0 0; padding:0; list-style:none; }
  li { display:flex; flex-wrap:wrap; justify-content:space-between; gap:2px 16px; padding:8px 0; border-bottom:1px solid var(--line); }
  li:last-child { border-bottom:0; padding-bottom:0 }
  .state { font-weight:600; } .none { color:var(--dim); font-weight:400; }
  .seats { color:var(--dim); font-size:14px; margin-left:10px; }
  .best { flex-basis:100%; font-size:15px; font-variant-numeric:tabular-nums; }
  .booking { flex-basis:100%; color:var(--dim); font-size:14px; overflow-wrap:anywhere; }
  .booking a { color:inherit; } .released .booking a { color:var(--ok); }
  .card { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:20px; margin-bottom:14px; }
  .live { display:flex; align-items:center; gap:10px; font-weight:600; }
  .dot { width:12px; height:12px; border-radius:50%; background:currentColor; flex:none; }
  .ok { color:var(--ok) } .bad { color:var(--bad) } .warn { color:var(--warn) }
  .big { font-size:64px; line-height:1.1; font-weight:700; font-variant-numeric:tabular-nums; margin:12px 0 0; }
  .label { color:var(--dim); font-size:14px; }
  .grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:14px; margin-top:18px; padding-top:16px; border-top:1px solid var(--line); }
  .num { font-size:22px; font-weight:600; font-variant-numeric:tabular-nums; }
  .ticket { font-size:18px; font-weight:600; }
  table { width:100%; border-collapse:collapse; font-variant-numeric:tabular-nums; }
  th { text-align:left; color:var(--dim); font-size:13px; font-weight:500; }
  th, td { padding:7px 8px; border-bottom:1px solid var(--line); }
  tr:last-child td { border-bottom:0 }
</style>
</head>
<body>
<main>
  <h1 id="title">Doomsday bot</h1>
  <p class="sub" id="when"></p>

  <section class="card">
    <div class="live" id="live"><span class="dot"></span><span id="liveText">Connecting…</span></div>
    <div class="big" id="count">–</div>
    <div class="label">checks so far</div>
    <div class="grid">
      <div><div class="num" id="ago">–</div><div class="label">since the last check</div></div>
      <div><div class="num" id="next">–</div><div class="label">until the next check</div></div>
      <div><div class="num" id="avg">–</div><div class="label">average gap</div></div>
      <div><div class="num" id="failed">–</div><div class="label">failed checks</div></div>
    </div>
  </section>

  <section class="card">
    <div class="label">Tickets</div>
    <div class="ticket" id="ticket">–</div>
  </section>

  <section class="card">
    <div class="label">Halls being watched, best first</div>
    <ul id="halls"></ul>
    <p class="label" style="margin:12px 0 0">Until a hall is released, its link opens the branch page. After that it opens the seats directly. Best seats are side by side in one row.</p>
  </section>

  <section class="card">
    <table>
      <thead><tr><th>Check</th><th>Time</th><th>Gap</th><th>Result</th></tr></thead>
      <tbody id="rows"></tbody>
    </table>
  </section>
  <p class="label" id="started"></p>
</main>
<script>
const $ = (id) => document.getElementById(id);
const clock = (t) => new Date(t * 1000).toLocaleTimeString("en-GB");
const text = {
  waiting: ["Not open yet", ""],
  other: ["Showtimes are up, but none you asked for yet", "warn"],
  open: ["Tickets are open! Go to the seat page now", "ok"],
  unlisted: ["The movie is not on the site", "warn"],
  failed: ["No answer from the site", "bad"],
};
let data = null, offline = false;

async function load() {
  try {
    data = await (await fetch("/status.json", { cache: "no-store" })).json();
    data.skew = Date.now() / 1000 - data.now;
    offline = false;
  } catch { offline = true; }
  draw();
}

function live(message, kind) {
  $("live").className = "live " + kind;
  $("liveText").textContent = message;
}

const hallText = {
  released: ["Released", "ok"],
  sold_out: ["Released, sold out", "bad"],
  other_times: ["Released, but not at your dates or times", "warn"],
  not_released: ["Not released", "none"],
  unknown: ["Checking…", "none"],
};

function drawHalls() {
  const now = JSON.stringify(data.halls);
  if ($("halls").dataset.now === now) return;
  $("halls").dataset.now = now;
  $("halls").replaceChildren(...data.halls.map((hall) => {
    const item = document.createElement("li"), state = document.createElement("span");
    const [message, kind] = hallText[hall.status];
    const name = item.appendChild(document.createElement("span"));
    name.textContent = hall.name;
    if (hall.total) {
      const seats = name.appendChild(document.createElement("span"));
      seats.className = "seats";
      seats.textContent = hall.free === null ? `${hall.total} seats` : `${hall.free} of ${hall.total} seats free`;
    }
    item.className = hall.status;
    state.className = "state " + kind;
    state.textContent = message;
    if (hall.url) state.textContent += ", " + hall.when;
    item.appendChild(state);
    const best = item.appendChild(document.createElement("div"));
    best.className = "best";
    const line = hall.best || [];
    if (line.length) best.textContent = `Best ${line.length} in a row${hall.url ? ", free now" : ""}: ${line.join(" ")}`;
    else best.textContent = hall.status === "released" ? (hall.best ? "No seats free" : "Best seats: loading…") : "";
    const url = hall.url || hall.branch_url;
    if (url) {
      const booking = item.appendChild(document.createElement("div"));
      booking.className = "booking";
      booking.textContent = "Booking link: ";
      const link = booking.appendChild(document.createElement("a"));
      link.href = link.textContent = url;
      link.target = "_blank";
    }
    return item;
  }));
}

function draw() {
  if (offline) live("Bot is off. It should restart by itself within 5 minutes", "bad");
  if (!data) return;
  const now = Date.now() / 1000 - data.skew, last = data.recent[0];
  $("title").textContent = data.title;
  $("when").textContent = data.target.at(-1);
  drawHalls();
  $("count").textContent = data.count.toLocaleString("en-US");
  $("failed").textContent = data.failed;
  $("started").textContent = "Running since " + new Date(data.started * 1000).toLocaleString("en-GB");
  if (!last) { if (!offline) live("First check is running", "warn"); return; }

  const wait = data.next_at - now;
  $("ago").textContent = Math.max(0, now - last.at).toFixed(1) + " s";
  $("next").textContent = offline ? "–" : wait > 0 ? wait.toFixed(1) + " s" : "now";
  const gaps = data.recent.map((r) => r.gap).filter((g) => g !== null);
  $("avg").textContent = gaps.length ? (gaps.reduce((a, b) => a + b) / gaps.length).toFixed(1) + " s" : "–";
  if (!offline) {
    if (!last.ok) live("Check failed, trying again", "bad");
    else if (wait < -30) live("No check for a while", "bad");
    else live("Bot is checking", "ok");
  }
  const good = data.recent.find((r) => r.ok);
  const [message, kind] = text[good ? good.status : "failed"];
  $("ticket").textContent = message;
  $("ticket").className = "ticket " + kind;

  if ($("rows").dataset.n === String(data.count)) return;
  $("rows").dataset.n = data.count;
  $("rows").replaceChildren(...data.recent.slice(0, 20).map((r) => {
    const row = document.createElement("tr");
    for (const value of ["#" + r.n, clock(r.at), r.gap === null ? "–" : r.gap.toFixed(1) + " s", text[r.status][0]]) {
      row.appendChild(document.createElement("td")).textContent = value;
    }
    if (!r.ok) row.className = "bad";
    return row;
  }));
}

load();
setInterval(load, 1000);
setInterval(draw, 100);
</script>
</body>
</html>
"""
