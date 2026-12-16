"""A small live page that shows the bot checking: http://127.0.0.1:47614

Only this PC can open it. It shows check numbers and times, nothing private.
A problem here must never stop the bot, so start() swallows its own errors.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOG = logging.getLogger(__name__)
PORT = 47614


class Dashboard:
    def __init__(self, title: str, target: str):
        self._lock = threading.Lock()
        self._recent: deque[dict] = deque(maxlen=40)
        self._info = {"title": title, "target": target, "started": time.time(), "failed": 0}
        self._count = 0
        self._next_at = 0.0

    def record(self, began: float, ok: bool, status: str, next_in: float) -> None:
        """One check: when it began, how it went, and when the next one is due."""
        with self._lock:
            last = self._recent[0]["at"] if self._recent else None
            self._count += 1
            self._info["failed"] += not ok
            self._next_at = time.time() + next_in
            self._recent.appendleft(
                {
                    "n": self._count,
                    "at": began,
                    "gap": round(began - last, 1) if last else None,
                    "ok": ok,
                    "status": status,
                }
            )

    def snapshot(self) -> dict:
        with self._lock:
            return {
                **self._info,
                "now": time.time(),
                "count": self._count,
                "next_at": self._next_at,
                "recent": list(self._recent),
            }

    def start(self, port: int = PORT) -> None:
        board = self

        class Handler(BaseHTTPRequestHandler):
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
<html lang="bn">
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
  body { margin:0; background:var(--bg); color:var(--ink); font:16px/1.5 "Nirmala UI","Segoe UI",sans-serif; }
  main { max-width:760px; margin:0 auto; padding:28px 16px 48px; }
  h1 { font-size:20px; margin:0; }
  .sub { color:var(--dim); margin:2px 0 20px; }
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
  <p class="sub" id="target"></p>

  <section class="card">
    <div class="live" id="live"><span class="dot"></span><span id="liveText">যুক্ত হচ্ছে…</span></div>
    <div class="big" id="count">–</div>
    <div class="label">নম্বর check</div>
    <div class="grid">
      <div><div class="num" id="ago">–</div><div class="label">শেষ check-এর পর</div></div>
      <div><div class="num" id="next">–</div><div class="label">পরের check</div></div>
      <div><div class="num" id="avg">–</div><div class="label">গড়ে কতক্ষণ পরপর</div></div>
      <div><div class="num" id="failed">–</div><div class="label">fail করেছে</div></div>
    </div>
  </section>

  <section class="card">
    <div class="label">টিকিটের অবস্থা</div>
    <div class="ticket" id="ticket">–</div>
  </section>

  <section class="card">
    <table>
      <thead><tr><th>Check</th><th>সময়</th><th>কতক্ষণ পরে</th><th>ফল</th></tr></thead>
      <tbody id="rows"></tbody>
    </table>
  </section>
  <p class="label" id="started"></p>
</main>
<script>
const $ = (id) => document.getElementById(id);
const clock = (t) => new Date(t * 1000).toLocaleTimeString("en-GB");
const text = {
  waiting: ["এখনো খোলেনি", ""],
  other: ["অন্য hall বা তারিখের showtime এসেছে", "warn"],
  open: ["টিকিট খুলেছে! এখনই seat page-এ যাও", "ok"],
  unlisted: ["Movie-টা site-এ পাওয়া যাচ্ছে না", "warn"],
  failed: ["Site থেকে উত্তর আসেনি", "bad"],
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

function draw() {
  if (offline) live("Bot বন্ধ। ৫ মিনিটের মধ্যে নিজে আবার চালু হওয়ার কথা", "bad");
  if (!data) return;
  const now = Date.now() / 1000 - data.skew, last = data.recent[0];
  $("title").textContent = data.title;
  $("target").textContent = data.target;
  $("count").textContent = data.count.toLocaleString("en-US");
  $("failed").textContent = data.failed + " বার";
  $("started").textContent = "গোনা শুরু: " + new Date(data.started * 1000).toLocaleString("en-GB");
  if (!last) { if (!offline) live("প্রথম check চলছে", "warn"); return; }

  const wait = data.next_at - now;
  $("ago").textContent = Math.max(0, now - last.at).toFixed(1) + " সেকেন্ড";
  $("next").textContent = offline ? "–" : wait > 0 ? wait.toFixed(1) + " সেকেন্ডে" : "এখন চলছে";
  const gaps = data.recent.map((r) => r.gap).filter((g) => g !== null);
  $("avg").textContent = gaps.length ? (gaps.reduce((a, b) => a + b) / gaps.length).toFixed(1) + " সেকেন্ড" : "–";
  if (!offline) {
    if (!last.ok) live("Check fail করেছে, আবার চেষ্টা করছে", "bad");
    else if (wait < -30) live("অনেকক্ষণ check হয়নি", "bad");
    else live("Bot check করছে", "ok");
  }
  const good = data.recent.find((r) => r.ok);
  const [message, kind] = text[good ? good.status : "failed"];
  $("ticket").textContent = message;
  $("ticket").className = "ticket " + kind;

  if ($("rows").dataset.n === String(data.count)) return;
  $("rows").dataset.n = data.count;
  $("rows").replaceChildren(...data.recent.slice(0, 20).map((r) => {
    const row = document.createElement("tr");
    for (const value of ["#" + r.n, clock(r.at), r.gap === null ? "–" : r.gap.toFixed(1) + " সেকেন্ড", text[r.status][0]]) {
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
