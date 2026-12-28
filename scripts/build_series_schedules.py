#!/usr/bin/env python3
"""Build catalog-matched series_schedules.json for CD Plus (moviebrowser-data).

Sources (running on GitHub Actions outside Iran, zero filtering):
  1. TVMaze API (?embed[]=episodes — 1 call per show!):
     exact next-episode airtime, weekday, network, status, ended year,
     last aired episode, PLUS exact cumulative total aired seasons (tsn) & total aired episodes (tep).
  2. IMDb Suggest + GraphQL (fallback): catches regional/Iranian/Turkish shows missing from TVMaze.

Incremental smart caching:
  - Already-ended shows with tsn+tep checked within the last 30 days are reused without re-querying TVMaze.
  - Running / TBD / In Development / newly added series are refreshed every daily run.
  - Stored TVMaze IDs (tid) are always reused even on --full runs, halving total API calls.
"""
import argparse
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

CATALOG_RAW = "https://raw.githubusercontent.com/martialpeak/moviebrowser-data/main/"
OUT_FILE = "series_schedules.json"
ENDED_REUSE_SECONDS = 30 * 86400
TVMAZE_MIN_INTERVAL = 0.54

SERIES_TITLE_ALIASES = {
    "حریم سلطان": "Muhteşem Yüzyıl",
    "harime soltan": "Muhteşem Yüzyıl",
    "ماه و پیکر": "Muhteşem Yüzyıl: Kösem",
    "mah peykar": "Muhteşem Yüzyıl: Kösem",
    "آلپ ارسلان": "Alparslan: Büyük Selçuklu",
    "alparslan buyuk selcuklu": "Alparslan: Büyük Selçuklu",
    "من در این جهان نمیگنجم": "Ben Bu Cihana Sığmazam",
    "ben bu cihanna sigmazam": "Ben Bu Cihana Sığmazam",
    "درخشش دریا": "Yakamoz S-245",
    "yakamoz s 245": "Yakamoz S-245",
    "فاطما گل": "Fatmagül'ün Suçu Ne?",
    "fatmagul": "Fatmagül'ün Suçu Ne?",
    "لطیفه": "Kara Para Aşk",
    "latifeh": "Kara Para Aşk",
    "چشم چران عمارت": "Yalı Çapkını",
    "yali capkini": "Yalı Çapkını",
    "شربت زغال اخته": "Kızılcık Şerbeti",
    "kizilcik serbeti": "Kızılcık Şerbeti",
    "زندگی باشکوه من": "Şahane Hayatım",
    "sahane hayatim": "Şahane Hayatım",
    "سیب ممنوعه": "Yasak Elma",
    "sib mamnooe": "Yasak Elma",
    "گل جمال": "Gülcemal",
    "goljamal": "Gülcemal",
    "خواهران و برادران": "Kardeşlerim",
    "kardeslerim": "Kardeşlerim",
    "تو در خانه ام را بزن": "Sen Çal Kapımı",
    "sen cal kapimi": "Sen Çal Kapımı",
    "ستاره شمالی": "Kuzey Yildizi",
    "kuzey yildizi ilk ask": "Kuzey Yildizi",
    "یشیلچام": "Yeşilçam",
    "yesilcam": "Yeşilçam",
    "قیام ارطغرل": "Diriliş Ertuğrul",
    "قیام عثمان": "Kuruluş: Osman",
    "قیام اورهان": "Kuruluş: Orhan",
    "عشق سیاه و سفید": "Siyah Beyaz Aşk",
    "گودال": "Çukur",
    "تپه بادخیز": "Rüzgarlı Tepe",
    "بهار": "Bahar",
    # Iranian VOD series
    "پوست شیر": "The Lion Skin",
    "زخم کاری": "Zakhm Kari",
    "شهرزاد": "Shahrzad",
    "جیران": "Jeyran",
    "افعی تهران": "Tehran Viper",
    "در انتهای شب": "At the End of the Night",
    "تاسیان": "Tasian",
    "وحشی": "Vahshi",
    "آکتور": "The Actor",
    "یاغی": "Rebel",
    "خاتون": "Khatoon",
    "قورباغه": "Frog",
    "پایتخت": "Paytakht",
    "مختارنامه": "Mokhtarnameh",
    "یوسف پیامبر": "Prophet Joseph",
    "بامداد خمار": "Bamdad-e Khomar",
    "آبان": "Aban",
    "سووشون": "Suvashun",
    "شغال": "Shoghal",
    "محکوم": "Mahkum",
    "زیرخاکی": "Zir Khaki",
    "شب‌های برره": "Barareh Nights",
    "قهوه تلخ": "Ghahve-ye Talkh",
    "هم‌گناه": "Hamgonah",
    "آقازاده": "Aghazadeh",
    "ملکه گدایان": "Malake Gedayan",
    "مانکن": "Mannequin",
    "عاشقانه": "Asheghaneh",
    "ممنوعه": "Mamnooe",
    "قلب یخی": "Qalb-e Yakhi",
    "دل": "Del",
    "گیسو": "Gisoo",
    "میدان سرخ": "Meydan-e Sorkh",
    "خسوف": "Khosoof",
    "بی‌گناه": "Bi Gonah",
    "خون سرد": "Khoon Sard",
    "رهایم کن": "Rahayam Kon",
    "سرگیجه": "Sargijeh",
    "جنگل آسفالت": "Asphalt Jungle",
    "داریوش": "Dariush",
    "گردن‌زنی": "Gardan Zani",
    "ازازیل": "Azazil",
    "بازنده": "Bazandeh",
    "قطب شمال": "Ghotb-e Shomal",
    "شکارگاه": "Shekargah",
    "اجل معلق": "Ajal Moalagh",
    "جزر و مد": "Jazr va Mad",
}

IMDB_TT_RE = re.compile(r"^tt\d{5,}$")
_last_tvmaze_ts = 0.0


def norm_search(s: str) -> str:
    if not s:
        return ""
    s = s.replace("ي", "ی").replace("ئ", "ی").replace("ك", "ک").replace("ة", "ه").replace("ؤ", "و")
    s = s.replace("آ", "ا").replace("أ", "ا").replace("إ", "ا").replace("\u200c", " ")
    s = re.sub(r"[^\w\s\u0600-\u06FF]", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def to_ascii_query(raw: str) -> str:
    if not raw:
        return ""
    tr = str.maketrans("ıİğĞşŞçÇöÖüÜ", "iIgGsScCoOuU")
    s = unicodedata.normalize("NFD", raw.translate(tr))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    s = re.sub(r"[^a-zA-Z0-9\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def resolve_alias(title: str, english_title: str) -> str:
    nfa = norm_search(title)
    nen = norm_search(english_title)
    for alias, target in SERIES_TITLE_ALIASES.items():
        na = norm_search(alias)
        if not na:
            continue
        if nfa == na or nen == na or (len(na) >= 5 and (na in nfa or na in nen)):
            return target
    raw = (english_title or title or "")
    raw = re.sub(r"[\(（].*?[\)）]", "", raw)
    return re.sub(r"\s+", " ", raw).strip()


def pace_tvmaze():
    global _last_tvmaze_ts
    now = time.monotonic()
    wait = TVMAZE_MIN_INTERVAL - (now - _last_tvmaze_ts)
    if wait > 0:
        time.sleep(wait)
    _last_tvmaze_ts = time.monotonic()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_no_redir_opener = urllib.request.build_opener(NoRedirect)


def http_json(url: str, headers=None, data=None, timeout=25, is_tvmaze=False):
    hdrs = {"User-Agent": "cdplus-live/2.1"}
    if headers:
        hdrs.update(headers)
    for attempt in range(4):
        if is_tvmaze:
            pace_tvmaze()
        req = urllib.request.Request(url, data=data, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code == 429 and attempt < 3:
                time.sleep(3.0 * (attempt + 1))
                continue
            if e.code in (500, 502, 503, 504) and attempt < 3:
                time.sleep(2.0 * (attempt + 1))
                continue
            return None
        except Exception:
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
                continue
            return None
    return None


def tvmaze_lookup_id_by_imdb(imdb_id: str):
    url = f"https://api.tvmaze.com/lookup/shows?imdb={urllib.parse.quote(imdb_id)}"
    for attempt in range(4):
        pace_tvmaze()
        req = urllib.request.Request(url, headers={"User-Agent": "cdplus-live/2.1"})
        try:
            with _no_redir_opener.open(req, timeout=15) as r:
                data = json.loads(r.read().decode("utf-8"))
                return data.get("id")
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308):
                loc = e.headers.get("Location", "")
                m = re.search(r"/shows/(\d+)", loc)
                return int(m.group(1)) if m else None
            if e.code == 404:
                return None
            if e.code == 429 and attempt < 3:
                time.sleep(3.0 * (attempt + 1))
                continue
            return None
        except Exception:
            if attempt < 2:
                time.sleep(1.5)
                continue
            return None
    return None


def map_tvmaze_status(raw: str) -> str:
    s = (raw or "").lower()
    if s == "running":
        return "running"
    if s == "ended":
        return "ended"
    if s == "to be determined":
        return "tbd"
    if s == "in development":
        return "in_development"
    return "unknown"


def parse_ep_epoch(ep: dict):
    ts = ep.get("airstamp") or ""
    if ts:
        try:
            return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
        except Exception:
            pass
    ad = ep.get("airdate") or ""
    if len(ad) >= 10:
        try:
            return datetime.fromisoformat(ad[:10] + "T18:00:00+00:00").timestamp()
        except Exception:
            pass
    return None


def parse_tvmaze_show(show: dict, now_ts: int) -> dict:
    emb = show.get("_embedded") or {}
    raw_eps = emb.get("episodes") or []
    reg_eps = [e for e in raw_eps if isinstance(e, dict) and (e.get("type") or "regular") == "regular"]
    if not reg_eps and raw_eps:
        reg_eps = [e for e in raw_eps if isinstance(e, dict)]

    aired = []
    upcoming = []
    for ep in reg_eps:
        ep_ts = parse_ep_epoch(ep)
        if ep_ts is None:
            continue
        if ep_ts <= now_ts:
            aired.append((ep_ts, ep))
        else:
            upcoming.append((ep_ts, ep))

    aired.sort(key=lambda x: (x[0], int(x[1].get("season") or 0), int(x[1].get("number") or 0)))
    upcoming.sort(key=lambda x: (x[0], int(x[1].get("season") or 0), int(x[1].get("number") or 0)))

    nxt = upcoming[0][1] if upcoming else emb.get("nextepisode")
    prv = aired[-1][1] if aired else emb.get("previousepisode")

    aired_seasons = {int(ep.get("season")) for _, ep in aired if ep.get("season") and int(ep.get("season")) > 0}
    total_seasons = len(aired_seasons)
    if prv and prv.get("season") and int(prv["season"]) > total_seasons:
        total_seasons = int(prv["season"])
    total_episodes = len(aired)

    net = (show.get("network") or {}).get("name") or (show.get("webChannel") or {}).get("name") or ""
    sched = show.get("schedule") or {}
    days = sched.get("days") or []
    t_str = sched.get("time") or ""
    ended = show.get("ended") or ""
    end_year = ended[:4] if len(ended) >= 4 else ""

    entry = {
        "s": map_tvmaze_status(show.get("status", "")),
        "src": "tvmaze",
        "tid": show.get("id"),
        "ck": now_ts,
    }
    if net:
        entry["net"] = net
    if days:
        entry["days"] = days
    if t_str:
        entry["time"] = t_str
    if end_year:
        entry["end"] = end_year
    if total_seasons > 0:
        entry["tsn"] = total_seasons
    if total_episodes > 0:
        entry["tep"] = total_episodes

    if isinstance(nxt, dict) and (nxt.get("airstamp") or nxt.get("airdate")):
        nx_obj = {}
        if nxt.get("season"):
            nx_obj["s"] = int(nxt["season"])
        if nxt.get("number"):
            nx_obj["e"] = int(nxt["number"])
        if nxt.get("name"):
            nx_obj["n"] = str(nxt["name"])[:80]
        if nxt.get("airdate"):
            nx_obj["d"] = str(nxt["airdate"])
        if nxt.get("airstamp"):
            nx_obj["ts"] = str(nxt["airstamp"])
        entry["nx"] = nx_obj

    if isinstance(prv, dict) and (prv.get("season") or prv.get("airdate")):
        pv_obj = {}
        if prv.get("season"):
            pv_obj["s"] = int(prv["season"])
        if prv.get("number"):
            pv_obj["e"] = int(prv["number"])
        if prv.get("airdate"):
            pv_obj["d"] = str(prv["airdate"])
        entry["pv"] = pv_obj

    return entry


def is_iranian_tvmaze_show(show: dict) -> bool:
    if not isinstance(show, dict):
        return False
    lang = (show.get("language") or "").lower()
    if lang in ("persian", "farsi"):
        return True
    for k in ("network", "webChannel"):
        c = ((show.get(k) or {}).get("country") or {}).get("code") or ""
        if c.upper() == "IR":
            return True
    return False


def tvmaze_search_iranian(query: str):
    if len(query) < 2:
        return None
    q_url = "https://api.tvmaze.com/search/shows?q=" + urllib.parse.quote(query)
    hits = http_json(q_url, is_tvmaze=True)
    if not isinstance(hits, list):
        return None
    for h in hits[:8]:
        sh = (h or {}).get("show") or {}
        if sh.get("id") and is_iranian_tvmaze_show(sh):
            full = http_json(
                f"https://api.tvmaze.com/shows/{int(sh['id'])}?embed[]=episodes",
                is_tvmaze=True,
            )
            if full and full.get("id"):
                return full
    return None


def resolve_imdb_fallback(imdb_id: str, query: str, now_ts: int, require_iran: bool = False):
    candidates = []
    if IMDB_TT_RE.match(imdb_id or ""):
        candidates.append(imdb_id)
    else:
        clean = to_ascii_query(query)
        if len(clean) >= 2 and clean[0].isalnum():
            url = f"https://v3.sg.media-imdb.com/suggestion/{clean[0].lower()}/{urllib.parse.quote(clean)}.json"
            sug = http_json(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=12)
            for item in (sug or {}).get("d") or []:
                cid = (item.get("id") or "").strip()
                qid = (item.get("qid") or "").lower()
                ql = (item.get("q") or "").lower()
                if IMDB_TT_RE.match(cid) and (qid in ("tvseries", "tvminiseries") or "tv" in ql):
                    candidates.append(cid)
                    if len(candidates) >= (4 if require_iran else 1):
                        break
    if not candidates:
        return None

    gql = (
        "query SeriesInfo($id: ID!) { title(id: $id) { "
        "countriesOfOrigin { countries { id } } "
        "releaseYear { year endYear } "
        "episodes { seasons { number } episodes(first: 1) { total } displayableSeasons(first: 25) { total } "
        "latest: episodes(first: 12, sort: { by: RELEASE_DATE, order: DESC }) { "
        "edges { node { titleText { text } releaseDate { year month day } "
        "series { episodeNumber { seasonNumber episodeNumber } } } } } } } }"
    )
    hdrs = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "x-imdb-client-name": "imdb-web-next",
        "x-imdb-user-country": "US",
        "x-imdb-user-language": "en-US",
        "Origin": "https://www.imdb.com",
        "Referer": "https://www.imdb.com/",
    }
    title_obj = None
    for target_id in candidates:
        payload = json.dumps({"query": gql, "variables": {"id": target_id}}).encode("utf-8")
        resp = http_json("https://api.graphql.imdb.com/", headers=hdrs, data=payload, timeout=15)
        cand_obj = ((resp or {}).get("data") or {}).get("title")
        if not cand_obj:
            continue
        if require_iran and not IMDB_TT_RE.match(imdb_id or ""):
            c_ids = [
                (c or {}).get("id", "").upper()
                for c in ((cand_obj.get("countriesOfOrigin") or {}).get("countries") or [])
            ]
            if "IR" not in c_ids:
                continue
        title_obj = cand_obj
        break
    if not title_obj:
        return None
    ry = title_obj.get("releaseYear") or {}
    end_y = ry.get("endYear")
    eps = title_obj.get("episodes") or {}
    total_seasons = max(len(eps.get("seasons") or []), (eps.get("displayableSeasons") or {}).get("total") or 0)
    total_episodes = (eps.get("episodes") or {}).get("total") or 0
    if not ry.get("year") and not total_seasons and not total_episodes:
        return None

    today_dt = datetime.now(timezone.utc)
    today_num = today_dt.year * 10000 + today_dt.month * 100 + today_dt.day
    next_ep, next_num = None, 99999999
    last_ep, last_rank, last_dnum = None, -1, -1

    for edge in ((eps.get("latest") or {}).get("edges") or []):
        node = (edge or {}).get("node") or {}
        rd = node.get("releaseDate") or {}
        y, m, d = rd.get("year"), rd.get("month"), rd.get("day")
        if not (y and m and d):
            continue
        dnum = int(y) * 10000 + int(m) * 100 + int(d)
        dstr = f"{int(y):04d}-{int(m):02d}-{int(d):02d}"
        ep_num = ((node.get("series") or {}).get("episodeNumber") or {})
        sn = int(ep_num.get("seasonNumber") or 0)
        en = int(ep_num.get("episodeNumber") or 0)
        ename = ((node.get("titleText") or {}).get("text") or "")[:80]
        if dnum > today_num:
            if dnum < next_num:
                next_num = dnum
                next_ep = {"s": sn, "e": en, "n": ename, "d": dstr, "ts": f"{dstr}T18:00:00Z"}
        else:
            rank = sn * 10000 + en
            if last_ep is None or rank > last_rank or (rank == last_rank and dnum > last_dnum):
                last_rank, last_dnum = rank, dnum
                last_ep = {"s": sn, "e": en, "d": dstr}

    entry = {
        "s": "ended" if end_y else "running",
        "src": "imdb",
        "net": "IMDb",
        "ck": now_ts,
    }
    if end_y:
        entry["end"] = str(end_y)
    if total_seasons:
        entry["tsn"] = int(total_seasons)
    if total_episodes:
        entry["tep"] = int(total_episodes)
    if next_ep:
        entry["nx"] = next_ep
    if last_ep:
        entry["pv"] = last_ep
    return entry


def is_series(m: dict) -> bool:
    cat = (m.get("category") or "").lower()
    if "series" in cat:
        return True
    if m.get("media_type") == "series":
        return True
    if (m.get("seasons_count") or 0) > 0 or (m.get("episodes_count") or 0) > 0:
        return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true", help="Ignore 30-day cache for ended shows (still reuses stored TVMaze tid)")
    args = ap.parse_args()

    now_ts = int(time.time())
    prev_items = {}
    if os.path.exists(OUT_FILE):
        try:
            old = json.load(open(OUT_FILE, "r", encoding="utf-8"))
            if old.get("schema") == 2 and isinstance(old.get("items"), dict):
                prev_items = old["items"]
        except Exception:
            prev_items = {}

    manifest = http_json(CATALOG_RAW + "manifest.json", timeout=25)
    if not manifest:
        raise SystemExit("Failed to fetch manifest.json from moviebrowser-data")

    movie_shards = [f["path"] for f in (manifest.get("data_files") or []) if f.get("path", "").startswith("data/movies-")]
    if not movie_shards:
        movie_shards = [f"data/movies-{i:02d}.json" for i in range(10)]

    series_list = []
    for sp in movie_shards:
        shard = http_json(CATALOG_RAW + sp, timeout=30)
        if not isinstance(shard, list):
            continue
        for m in shard:
            if isinstance(m, dict) and m.get("message_id") and is_series(m):
                series_list.append(m)

    print(f"Catalog version={manifest.get('version')} total_series={len(series_list)}")

    items = {}
    by_imdb = {}
    stats = {"reused": 0, "tvmaze": 0, "imdb": 0, "missed": 0}

    for idx, m in enumerate(series_list, 1):
        mid = str(m["message_id"])
        title = (m.get("title") or "").strip()
        en_title = (m.get("english_title") or "").strip()
        imdb_id = (m.get("imdb_id") or "").strip()
        query = resolve_alias(title, en_title)

        is_iranian = (
            (m.get("category") or "").lower() == "iranian_series"
            or "ایران" in (m.get("country") or "")
            or "iran" in (m.get("country") or "").lower()
        )
        prev = prev_items.get(mid)
        if (
            not args.full
            and isinstance(prev, dict)
            and prev.get("s") == "ended"
            and prev.get("tep")
            and (now_ts - int(prev.get("ck") or 0)) < ENDED_REUSE_SECONDS
            and not (is_iranian and prev.get("src") == "tvmaze")
        ):
            items[mid] = prev
            if IMDB_TT_RE.match(imdb_id):
                by_imdb[imdb_id] = mid
            stats["reused"] += 1
            continue

        entry = None
        # 1a. Fast path: reuse stored TVMaze show ID directly with embed[]=episodes (1 call!)
        if isinstance(prev, dict) and prev.get("tid"):
            show = http_json(
                f"https://api.tvmaze.com/shows/{int(prev['tid'])}?embed[]=episodes",
                is_tvmaze=True,
            )
            if show and show.get("id") and (not is_iranian or is_iranian_tvmaze_show(show)):
                entry = parse_tvmaze_show(show, now_ts)

        # 1b. TVMaze lookup by IMDb ID (301 header -> 1 full GET with embed[]=episodes)
        if entry is None and IMDB_TT_RE.match(imdb_id):
            tid = tvmaze_lookup_id_by_imdb(imdb_id)
            if tid:
                show = http_json(
                    f"https://api.tvmaze.com/shows/{tid}?embed[]=episodes",
                    is_tvmaze=True,
                )
                if show and show.get("id") and (not is_iranian or is_iranian_tvmaze_show(show)):
                    entry = parse_tvmaze_show(show, now_ts)

        # 1c. TVMaze lookup by Persian/Finglish alias or English title
        # For Iranian series that already have a real IMDb ID (not indexed on TVMaze),
        # NEVER fall back to unguarded TVMaze singlesearch — go straight to IMDb GraphQL by imdb_id!
        if entry is None and len(query) >= 2:
            if is_iranian:
                if not IMDB_TT_RE.match(imdb_id):
                    show = tvmaze_search_iranian(query)
                    if show and show.get("id"):
                        entry = parse_tvmaze_show(show, now_ts)
            else:
                q_url = (
                    "https://api.tvmaze.com/singlesearch/shows?q="
                    + urllib.parse.quote(query)
                    + "&embed[]=episodes"
                )
                show = http_json(q_url, is_tvmaze=True)
                if show and show.get("id"):
                    entry = parse_tvmaze_show(show, now_ts)

        # 2. IMDb GraphQL fallback for anything missing from TVMaze
        if entry is None:
            entry = resolve_imdb_fallback(imdb_id, query, now_ts, require_iran=is_iranian)

        if entry is not None:
            items[mid] = entry
            if IMDB_TT_RE.match(imdb_id):
                by_imdb[imdb_id] = mid
            stats[entry["src"]] += 1
        else:
            stats["missed"] += 1

        if idx % 50 == 0 or idx == len(series_list):
            print(f"Progress {idx}/{len(series_list)}: {stats}", flush=True)

    tvmaze_total = sum(1 for v in items.values() if v.get("src") == "tvmaze")
    imdb_total = sum(1 for v in items.values() if v.get("src") == "imdb")
    upcoming_total = sum(1 for v in items.values() if v.get("nx"))
    with_tep = sum(1 for v in items.values() if v.get("tep"))

    out = {
        "schema": 2,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "catalog_version": manifest.get("version") or "",
        "series_total": len(series_list),
        "resolved_count": len(items),
        "tvmaze_count": tvmaze_total,
        "imdb_count": imdb_total,
        "upcoming_count": upcoming_total,
        "with_total_episodes": with_tep,
        "items": items,
        "by_imdb": by_imdb,
    }
    with open(OUT_FILE, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    size_kb = os.path.getsize(OUT_FILE) / 1024.0
    print(f"Wrote {OUT_FILE} ({size_kb:.1f} KB): resolved={len(items)}/{len(series_list)} with_tep={with_tep} upcoming={upcoming_total}")


if __name__ == "__main__":
    main()