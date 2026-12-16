"""Build the page for friends from the running bot's dashboard.

    python share-page/build.py OUT.html [STATUS_URL]
"""
import json
import sys
import urllib.request
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
from doomsday_bot import api  # noqa: E402

url = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:47614/status.json"
status = json.load(urllib.request.urlopen(url, timeout=10))
halls = []
for h in status["halls"]:
    rows: OrderedDict = OrderedDict()
    for seat in api.hall_plan(h["name"])["seats"]:
        rows.setdefault(seat["row"], []).append([seat["column"], seat["label"]])
    keep = {k: h[k] for k in ("status", "url", "branch_url", "when", "free", "total")}
    halls.append({"name": h["name"].replace(":", ""), **keep, "best": h["best"] or [], "rows": list(rows.items())})
now = datetime.now(timezone(timedelta(hours=6)))
data = {"updated": f"{now.day} {now:%B %Y, %H:%M}", "halls": halls}
text = json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")
page = (HERE / "template.html").read_text(encoding="utf-8").replace("__DATA__", text)
Path(sys.argv[1]).write_text(page, encoding="utf-8", newline="\n")
print(len(page), "bytes;", sum(h["status"] == "released" for h in halls), "halls released")
