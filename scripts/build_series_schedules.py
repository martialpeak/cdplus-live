#!/usr/bin/env python3
"""Build series_schedules.json from TVMaze: next 7 days, US/GB TV + web streaming.
Only scripted/animation/documentary shows (news/talk/sports/reality excluded)."""
import json, re, sys, urllib.request
from datetime import date, timedelta, datetime, timezone

KEEP = {"Scripted", "Animation", "Documentary", "Variety"}
def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "cdplus-live/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)

def clean(html):
    if not html: return None
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip() or None

items, seen = [], set()
today = date.today()
for d in range(7):
    day = (today + timedelta(days=d)).isoformat()
    urls = [f"https://api.tvmaze.com/schedule?country=US&date={day}",
            f"https://api.tvmaze.com/schedule?country=GB&date={day}",
            f"https://api.tvmaze.com/schedule/web?date={day}"]
    for url in urls:
        try: eps = fetch(url)
        except Exception as e:
            print(f"WARN {url}: {e}", file=sys.stderr); continue
        for ep in eps:
            show = ep.get("_embedded", {}).get("show") or ep.get("show") or {}
            if show.get("type") not in KEEP: continue
            key = (show.get("id"), ep.get("season"), ep.get("number"), ep.get("airstamp"))
            if key in seen: continue
            seen.add(key)
            net = (show.get("network") or {}).get("name") or (show.get("webChannel") or {}).get("name")
            img = (show.get("image") or {}).get("medium")
            items.append({
                "show_id": show.get("id"), "show_name": show.get("name"),
                "show_type": show.get("type"), "genres": show.get("genres") or [],
                "language": show.get("language"), "network": net,
                "image": img, "rating": (show.get("rating") or {}).get("average"),
                "episode_name": ep.get("name"), "season": ep.get("season"),
                "number": ep.get("number"), "airdate": ep.get("airdate"),
                "airtime": ep.get("airtime"), "airstamp": ep.get("airstamp"),
                "runtime": ep.get("runtime") or show.get("averageRuntime"),
                "summary": clean(ep.get("summary")) or clean(show.get("summary")),
                "tvmaze_url": ep.get("url"),
            })
items.sort(key=lambda x: x["airstamp"] or "")
out = {"generated_at": datetime.now(timezone.utc).isoformat(),
       "source": "TVMaze", "days": 7, "count": len(items), "items": items}
with open("series_schedules.json", "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=1)
print(f"series_schedules.json: {len(items)} episodes")
