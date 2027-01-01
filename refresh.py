#!/usr/bin/env python3
"""Collect snow, weather and avalanche data for the Seattle snow planner.

Writes data.json next to this file. Standard library only.

Sources
  - NWAC avalanche danger + problems   api.avalanche.org (public API)
  - NWAC mountain weather forecast      nwac.us/weather/forecast (HTML tables)
  - Avalanche Canada (Whistler)         api.avalanche.ca
  - Resort snow reports                 onthesnow.com (WA table + Whistler page)
  - Summit at Snoqualmie + Alpental     summitatsnoqualmie.com/api/reportpal (resort's own
                                        feed for snow, and midday lift counts; see merge_summit)
  - Model forecast per location         open-meteo.com
  - Observed snowpack                   NRCS SNOTEL (AWDB REST API)
  - Mountain pass conditions            wsdot.com real-time service (no key)
  - Drive times by departure time       TomTom Routing API (free key in ~/.config/pow/tomtom.key;
                                        skipped when absent)
"""
import datetime as dt
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zoneinfo import ZoneInfo

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"
HERE = Path(__file__).resolve().parent
TZ = "America/Los_Angeles"

# ---------------------------------------------------------------- places
# drive = approx hours from Seattle on dry roads. Elevations in feet.
RESORTS = [
    dict(id="alpental", name="Alpental", ots="alpental", lat=47.443, lon=-121.429, base=3140, top=5420, drive=1.0, zone=3028, pass_="Ikon"),
    dict(id="summit", name="Summit at Snoqualmie", ots="the-summit-at-snoqualmie", lat=47.405, lon=-121.405, base=3000, top=3900, drive=1.0, zone=3028, pass_="Ikon"),
    dict(id="stevens", name="Stevens Pass", ots="stevens-pass-resort", lat=47.745, lon=-121.089, base=4061, top=5845, drive=1.75, zone=3024, pass_="Epic"),
    dict(id="crystal", name="Crystal Mountain", ots="crystal-mountain-wa", lat=46.935, lon=-121.474, base=4400, top=7012, drive=2.0, zone=3023, pass_="Ikon"),
    dict(id="baker", name="Mt. Baker", ots="mt-baker", lat=48.857, lon=-121.665, base=3500, top=5089, drive=2.5, zone=3021, pass_=""),
    dict(id="whitepass", name="White Pass", ots="white-pass", lat=46.637, lon=-121.391, base=4500, top=6500, drive=2.75, zone=3023, pass_="Indy"),
    dict(id="mission", name="Mission Ridge", ots="mission-ridge", lat=47.293, lon=-120.399, base=4570, top=6820, drive=2.75, zone=3030, pass_=""),
    dict(id="whistler", name="Whistler Blackcomb", ots=None, lat=50.08, lon=-122.93, base=2214, top=7494, drive=4.5, zone="avcan", pass_="Epic"),
    dict(id="bluewood", name="Bluewood", ots="bluewood", lat=46.083, lon=-117.85, base=4545, top=5670, drive=4.75, zone=None, pass_="Indy"),
    dict(id="spokane", name="Mt. Spokane", ots="mt-spokane-ski-and-snowboard-park", lat=47.92, lon=-117.10, base=3818, top=5883, drive=5.0, zone=None, pass_="Indy"),
    dict(id="49n", name="49° North", ots="49-degrees-north", lat=48.30, lon=-117.56, base=3923, top=5774, drive=5.25, zone=None, pass_="Indy"),
]

# Tours. ates: 1 simple, 2 challenging, 3 complex. bands: NWAC elevation bands the
# route enters (lower=below treeline, middle=near treeline, upper=above treeline).
# Stats are approximate.
TOURS = [
    dict(id="catherine", name="Mt. Catherine", area="Snoqualmie Pass", lat=47.385, lon=-121.385, th=2700, top=5050, gain=2400, miles=5, ates=2, fitness="Moderate",
         aspects=["N", "NE", "E"], bands=["lower", "middle"], zone=3028, snotel="672:WA:SNTL", min_depth=50, drive=1.0,
         notes="Popular low-angle-to-moderate tree skiing near Hyak. Lower trees need a deep base; the summit ridge is the only steeper, exposed bit."),
    dict(id="source", name="Source Lake & Chair Peak basin", area="Snoqualmie Pass", lat=47.46, lon=-121.46, th=3100, top=5200, gain=2100, miles=5, ates=3, fitness="Moderate",
         aspects=["N", "NE", "E", "S"], bands=["lower", "middle", "upper"], zone=3028, snotel="672:WA:SNTL", min_depth=60, drive=1.0,
         notes="Short approach from the Alpental lot, but the valley floor sits under large avalanche paths that run long. A classic place for fatal accidents; only on low danger with a stable snowpack."),
    dict(id="skyline", name="Skyline Lake & ridge", area="Stevens Pass", lat=47.755, lon=-121.095, th=4060, top=5450, gain=1400, miles=3, ates=2, fitness="Easy",
         aspects=["N", "NE", "E"], bands=["lower", "middle"], zone=3024, snotel="791:WA:SNTL", min_depth=40, drive=1.75,
         notes="Quick tour from the Stevens Pass lot (follow the backcountry parking rules). Gentle approach; steeper north-facing rolls off the ridge."),
    dict(id="jimhill", name="Jim Hill Mountain", area="Stevens Pass", lat=47.73, lon=-121.03, th=3500, top=6765, gain=3300, miles=7, ates=3, fitness="Strenuous",
         aspects=["N", "NE", "E", "NW"], bands=["lower", "middle", "upper"], zone=3024, snotel="791:WA:SNTL", min_depth=55, drive=2.0,
         notes="Big alpine objective east of the pass with long, committing slide paths. Save it for a stable spell."),
    dict(id="table", name="Table Mountain & Herman Saddle", area="Mt. Baker", lat=48.855, lon=-121.69, th=4250, top=5700, gain=1600, miles=4, ates=3, fitness="Moderate",
         aspects=["N", "NE", "E", "SE"], bands=["middle", "upper"], zone=3021, snotel="1011:WA:SNTL", min_depth=60, drive=2.5,
         notes="From the Heather Meadows upper lot. Huge snowfall and short approaches, but cliffs, cornices and terrain traps everywhere. Navigation is hard in a whiteout."),
    dict(id="artist", name="Artist Point & Huntoon", area="Mt. Baker", lat=48.846, lon=-121.69, th=4250, top=5140, gain=1000, miles=3, ates=2, fitness="Easy",
         aspects=["N", "E", "W"], bands=["middle"], zone=3021, snotel="1011:WA:SNTL", min_depth=50, drive=2.5,
         notes="Gentle tour to the plateau beside the ski area with mellow laps. People die from getting lost here in fog: carry a GPS track."),
    dict(id="mazama", name="Mazama Ridge", area="Mt. Rainier · Paradise", lat=46.78, lon=-121.715, th=5400, top=6400, gain=1100, miles=3, ates=2, fitness="Easy",
         aspects=["W", "E", "N"], bands=["middle"], zone=3023, snotel="679:WA:SNTL", min_depth=50, drive=2.5,
         notes="Mellow ridge laps above Paradise; the slopes into Stevens Canyon are much steeper. The park road gate has winter hours and chain rules."),
    dict(id="muir", name="Paradise to Camp Muir", area="Mt. Rainier · Paradise", lat=46.80, lon=-121.73, th=5400, top=10100, gain=4700, miles=9, ates=2, fitness="Strenuous",
         aspects=["S", "SE", "SW"], bands=["middle", "upper"], zone=3023, snotel="679:WA:SNTL", min_depth=50, drive=2.5,
         notes="A long, steady climb on the Muir Snowfield. The real danger is navigation in whiteouts; on cold days the snow above 8,000' is often wind-scoured."),
    dict(id="tatoosh", name="Tatoosh: Castle & Pinnacle saddles", area="Mt. Rainier · Paradise", lat=46.765, lon=-121.73, th=5400, top=6400, gain=1300, miles=4, ates=3, fitness="Moderate",
         aspects=["N", "NE", "NW"], bands=["middle", "upper"], zone=3023, snotel="679:WA:SNTL", min_depth=55, drive=2.5,
         notes="Steep, sustained north-facing chutes off the Tatoosh. Quality snow but committing terrain above Reflection Lakes."),
    dict(id="helens", name="Mt. St. Helens: Worm Flows", area="Mt. St. Helens", lat=46.18, lon=-122.18, th=2700, top=8300, gain=5600, miles=12, ates=2, fitness="Strenuous",
         aspects=["S", "SE"], bands=["lower", "middle", "upper"], zone=3023, snotel="1012:WA:SNTL", min_depth=45, drive=3.0,
         notes="The classic volcano day; climbing permit needed above 4,800'. Best in spring corn; in midwinter it is long, windy and often icy up high."),
    dict(id="diamond", name="Blewett Pass: Diamond Head", area="East Slopes Central", lat=47.36, lon=-120.66, th=4100, top=5800, gain=1800, miles=5, ates=2, fitness="Moderate",
         aspects=["N", "NE", "E"], bands=["lower", "middle"], zone=3030, snotel="352:WA:SNTL", min_depth=35, drive=2.25,
         notes="Drier, colder east-side snow, good when the west side gets rain. A shallow snowpack makes persistent weak layers more common here."),
    dict(id="hurricane", name="Hurricane Ridge", area="Olympics", lat=47.97, lon=-123.50, th=5240, top=5750, gain=900, miles=3, ates=2, fitness="Easy",
         aspects=["N", "NE", "E"], bands=["middle"], zone=3020, snotel="974:WA:SNTL", min_depth=45, drive=3.0,
         notes="Short tours with Olympic views. Check the Hurricane Ridge Road status first: winter access is limited and often weekends only."),
    dict(id="flute", name="Flute Bowl (Whistler)", area="Whistler · Sea-to-Sky", lat=50.06, lon=-122.92, th=7160, top=7600, gain=1300, miles=4, ates=2, fitness="Moderate",
         aspects=["N", "NE", "E"], bands=["middle", "upper"], zone="avcan", snotel=None, min_depth=60, drive=4.5,
         notes="Through the Whistler backcountry gate (lift ticket for access). Treat it as the backcountry it is: no patrol, no control work."),
]


# ---------------------------------------------------------------- driving
# Everything is routed from one public, generic origin.
ORIGIN = dict(name="Downtown Seattle", lat=47.6062, lon=-122.3321)
# Parking lot / trailhead coordinates to route to (approximate).
PARK = {
    "alpental": (47.4447, -121.4255), "summit": (47.4243, -121.4153), "stevens": (47.7453, -121.0891),
    "crystal": (46.9355, -121.4746), "baker": (48.8621, -121.6782), "whitepass": (46.6369, -121.3913),
    "mission": (47.2924, -120.3998), "whistler": (50.1149, -122.9486), "bluewood": (46.0834, -117.8500),
    "spokane": (47.9222, -117.1121), "49n": (48.3006, -117.5636),
    "catherine": (47.3920, -121.3970), "source": (47.4447, -121.4255), "skyline": (47.7453, -121.0891),
    "jimhill": (47.7453, -121.0891), "table": (48.8570, -121.6870), "artist": (48.8570, -121.6870),
    "mazama": (46.7856, -121.7351), "muir": (46.7856, -121.7351), "tatoosh": (46.7856, -121.7351),
    "helens": (46.1336, -122.1747), "diamond": (47.3353, -120.5811), "hurricane": (47.9696, -123.4983),
    "flute": (50.1149, -122.9486),
}
# WSDOT mountain pass ids crossed on the way (Snoqualmie 11, Stevens 10, Crystal-Greenwater 5,
# White Pass 12, Mt. Baker Hwy 6, Blewett 1).
PASSES = {
    "alpental": [11], "summit": [11], "stevens": [10], "crystal": [5], "baker": [6], "whitepass": [12],
    "mission": [11, 1], "bluewood": [11], "spokane": [11], "49n": [11],
    "catherine": [11], "source": [11], "skyline": [10], "jimhill": [10], "table": [6], "artist": [6],
    "diamond": [11, 1],
}
# Typical weekend first chair (local time). Approximate; resorts change these through the season.
FIRST_CHAIR = {"alpental": "9:00", "summit": "9:00", "stevens": "9:00", "crystal": "9:00", "baker": "9:00",
               "whitepass": "8:45", "mission": "9:00", "whistler": "8:30", "bluewood": "9:00",
               "spokane": "9:00", "49n": "9:00"}


# WSDOT travel-time segments on each outbound route: (segment id, minutes after leaving
# downtown when you reach it, share of the segment's delay that applies). traffic_log.py
# records these every 15 min; unlisted roads (US 2 past Everett, SR 410, ferries) aren't covered.
_I90_PASS = [(74, 0, 1.0), (114, 30, 0.35)]   # only the west ~third of North Bend-Ellensburg
_I90_EAST = [(74, 0, 1.0), (114, 30, 1.0)]
_NORTH = [(4, 0, 1.0)]
_NORTH_FAR = [(4, 0, 1.0), (267, 30, 1.0)]
_CRYSTAL = [(33, 0, 1.0), (70, 15, 1.0)]
_SOUTH = [(20, 0, 1.0), (382, 22, 1.0), (313, 32, 1.0)]
_RAINIER = [(20, 0, 1.0), (382, 22, 1.0)]
ROUTE_SEGMENTS = {
    "alpental": _I90_PASS, "summit": _I90_PASS, "catherine": _I90_PASS, "source": _I90_PASS,
    "mission": _I90_EAST, "bluewood": _I90_EAST, "spokane": _I90_EAST, "49n": _I90_EAST, "diamond": _I90_EAST,
    "stevens": _NORTH, "skyline": _NORTH, "jimhill": _NORTH,
    "baker": _NORTH_FAR, "table": _NORTH_FAR, "artist": _NORTH_FAR, "whistler": _NORTH_FAR, "flute": _NORTH_FAR,
    "crystal": _CRYSTAL, "whitepass": _SOUTH, "helens": _SOUTH,
    "mazama": _RAINIER, "muir": _RAINIER, "tatoosh": _RAINIER, "hurricane": [],
}
TRAFFIC_LOG = Path(os.environ.get("POW_TRAFFIC_LOG", Path.home() / ".local/share/pow/wsdot_travel_times.csv"))


# ---------------------------------------------------------------- helpers
def get(url, timeout=40, binary=False):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        b = r.read()
    return b if binary else b.decode("utf-8", "replace")


def text(s):
    s = re.sub(r"<(script|style).*?</\1>", " ", s or "", flags=re.S)
    s = re.sub(r"<br\s*/?>|</p>", "\n", s)
    s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*", "\n", s)).strip()


def num(s):
    m = re.search(r"-?\d+(\.\d+)?", s or "")
    return float(m.group()) if m else None


def safe(name, fn, status):
    try:
        v = fn()
        status[name] = "ok"
        return v
    except Exception as e:  # keep going with partial data
        status[name] = f"failed: {type(e).__name__}: {e}"[:200]
        print(f"[{name}] {status[name]}", file=sys.stderr)
        return None


# ---------------------------------------------------------------- NWAC avalanche
def nwac_avy():
    layer = json.loads(get("https://api.avalanche.org/v2/public/products/map-layer/NWAC"))
    zones = {}

    def one(f):
        p = f["properties"]
        z = dict(id=f["id"], name=p["name"], link=p.get("link"), travel_advice=p.get("travel_advice"),
                 danger_level=p.get("danger_level"), off_season=p.get("off_season"))
        try:
            fc = json.loads(get(f"https://api.avalanche.org/v2/public/product?type=forecast&center_id=NWAC&zone_id={f['id']}"))
            z["published"] = fc.get("published_time")
            z["expires"] = fc.get("expires_time")
            z["bottom_line"] = text(fc.get("bottom_line"))
            z["danger"] = {d["valid_day"]: dict(lower=d["lower"], middle=d["middle"], upper=d["upper"]) for d in fc.get("danger") or []}
            z["problems"] = [dict(name=pr.get("name"), likelihood=pr.get("likelihood"), size=pr.get("size"),
                                  location=pr.get("location") or [], discussion=text(pr.get("discussion"))[:600])
                             for pr in fc.get("forecast_avalanche_problems") or []]
        except Exception as e:
            z["error"] = str(e)[:150]
        return z

    with ThreadPoolExecutor(8) as ex:
        for z in ex.map(one, layer["features"]):
            zones[str(z["id"])] = z
    return zones


# ---------------------------------------------------------------- NWAC mountain weather
def nwac_wx():
    s = get("https://nwac.us/weather/forecast")
    tables = re.findall(r"<table.*?</table>", s, flags=re.S)

    def rows(tb):
        out = []
        for r in re.findall(r"<tr.*?</tr>", tb, flags=re.S):
            out.append([text(c).replace("\n", " ") for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", r, flags=re.S)])
        return out

    def heading(tb):
        pre = s[: s.find(tb)][-6000:]
        h = re.findall(r"<h[2-4][^>]*>(.*?)</h[2-4]>", pre, flags=re.S)
        return text(h[-1]) if h else ""

    out = {"precip": None, "levels": None, "temps": None, "winds": None}
    for tb in tables:
        h = heading(tb)
        rs = rows(tb)
        if not rs or rs[0][:1] != ["Zone"]:
            continue  # skip the mobile duplicates
        key = ("precip" if h.startswith("Precip") else "levels" if "Level" in h else
               "temps" if h.startswith("Temp") else "winds" if "Wind" in h else None)
        if not key or out[key]:
            continue
        nhead = 3 if key == "precip" else 2
        head, body = rs[:nhead], rs[nhead:]
        data, zone = [], None
        for r in body:
            if key == "precip":
                cells = r
                if len(cells) % 2 == 1:  # row continues previous zone (no zone cell)
                    cells = [zone] + cells
                zone = cells[0]
                data.append(dict(zone=zone, station=cells[1], values=cells[2:]))
            else:
                data.append(dict(zone=r[0], values=r[1:]))
        out[key] = dict(title=h, head=head, rows=data)
    disc = re.search(r'id="[a-z-]*synopsis" class="scroll-mt-24[^"]*">(.*?)</h[2-4]>(.*?)(<h[2-4]|<table)', s, flags=re.S)
    out["synopsis"] = text(disc.group(2))[:2000] if disc else None
    return out


# ---------------------------------------------------------------- Avalanche Canada
def avcan():
    d = json.loads(get("https://api.avalanche.ca/forecasts/en/products/point?lat=50.08&long=-122.89"))
    r = d["report"]
    lvl = {"low": 1, "moderate": 2, "considerable": 3, "high": 4, "extreme": 5}
    danger = {}
    for i, dr in enumerate(r.get("dangerRatings") or []):
        rt = dr["ratings"]
        g = lambda k: lvl.get(rt.get(k, {}).get("rating", {}).get("value"), 0)
        danger[["current", "tomorrow", "day3"][min(i, 2)]] = dict(lower=g("btl"), middle=g("tln"), upper=g("alp"))
    probs = []
    bandmap = {"Below Treeline": "lower", "Treeline": "middle", "Alpine": "upper"}
    for p in r.get("problems") or []:
        asp, elev, like, size = [], [], None, None
        for f in p.get("factors") or []:
            t = f["type"]["value"]
            alt = (f.get("graphic") or {}).get("alt", "")
            if t == "aspect":
                asp = [a.strip().lower() for a in alt.split(",") if a.strip()]
            elif t == "elevation":
                elev = [bandmap[e.strip()] for e in alt.split(",") if e.strip() in bandmap]
            elif t == "likelihood":
                like = alt.strip()
            elif t == "expectedSize":
                size = alt.strip()
        probs.append(dict(name=p["type"]["display"], likelihood=like, size=size,
                          location=[f"{a} {b}" for a in asp for b in elev], discussion=text(p.get("comment"))[:600]))
    return dict(id="avcan", name=f"Avalanche Canada · {r.get('title') or 'Sea-to-Sky'}", link=d.get("url"),
                published=r.get("dateIssued"), bottom_line=text(r.get("highlights")), danger=danger, problems=probs)


# ---------------------------------------------------------------- OnTheSnow resort reports
def ots_wa():
    s = get("https://www.onthesnow.com/washington/skireport")
    out = {}
    for r in re.findall(r"<tr class=\"[^\"]*hover:bg-primary.*?</tr>", s, flags=re.S):
        m = re.search(r'href="/washington/([a-z0-9-]+)/skireport">([^<]+)</a>', r)
        if not m:
            continue
        cells = [text(c).replace("\n", " ") for c in re.findall(r"<td[^>]*>(.*?)</td>", r, flags=re.S)]
        labels = [html.unescape(x) for x in re.findall(r'aria-label="([^"]*)"', r)]
        rep = {"source": "onthesnow", "status": cells[0] if cells else ""}

        def daily(lbl):
            return [dict(day=a.strip(), inches=num(b)) for a, b in re.findall(r"([^,·]+)·\s*([\d.]+)\"", lbl)]
        for lb in labels:
            if lb.startswith("New snow reported"):
                rep["reported"] = daily(lb.split(":", 1)[1])
                for d in rep["reported"]:
                    if "24" in d["day"]:
                        rep["new24"] = d["inches"]
            elif lb.startswith("Snow forecast"):
                rep["forecast"] = daily(lb.split(":", 1)[1])
        if len(cells) >= 7:
            rep["last3"] = num(cells[2])
            rep["next7"] = num(cells[3])
            rep["depth"] = cells[4]
            lo = re.findall(r"\d+", cells[5]); ru = re.findall(r"\d+", cells[6])
            if len(lo) == 2: rep["lifts_open"], rep["lifts_total"] = map(int, lo)
            if len(ru) == 2: rep["runs_open"], rep["runs_total"] = map(int, ru)
        out[m.group(1)] = rep
    return out


def summit_feed():
    """The Summit at Snoqualmie's own report feed (covers Alpental too).

    OnTheSnow's statewide table lags the resort by hours to days (e.g. it still said
    "Opening date to come" with 0" new on Summit's opening day), so for these two areas
    this feed's snow numbers take precedence. Its lift and trail statuses mean "running right
    now" (everything reads Closed overnight), so merge_summit() decides when to use them.
    """
    d = json.loads(get("https://www.summitatsnoqualmie.com/api/reportpal?resortName=ss&useReportPal=true"))
    areas = {a["name"]: a for a in d["facilities"]["areas"]["area"]}
    locs = {l["name"]: l for l in d["currentConditions"]["resortLocations"]["location"]}

    def items(names, kind, key):
        return [x for n in names for x in (((areas.get(n) or {}).get(kind) or {}).get(key) or [])]

    def inch(loc, k):
        v = ((locs.get(loc) or {}).get(k) or {}).get("inches")
        return num(v) if v not in (None, "") else None

    out = {}
    for rid, names, loc in [("summit", ["Summit West", "Summit Central", "Summit East"], "Summit West"),
                            ("alpental", ["Alpental"], "Alpental")]:
        lifts = items(names, "lifts", "lift")
        trails = items(names, "trails", "trail")
        lo = sum(str(x.get("status", "")).lower() == "open" for x in lifts)
        rep = {"source": "summitatsnoqualmie.com", "updated": d.get("updated"),
               "lifts_open": lo, "lifts_total": len(lifts),
               "runs_open": sum(str(x.get("status", "")).lower() == "open" for x in trails),
               "runs_total": len(trails),
               "lifts_scheduled": sum(bool(x.get("openTime")) for x in lifts)}
        n24, n48, base = inch(loc, "snow24Hours"), inch(loc, "snow48Hours"), inch(loc, "base")
        if n24 is not None: rep["new24"] = n24
        if n48 is not None: rep["last2"] = n48
        if base is not None: rep["depth"] = f'{base:g}"'
        out[rid] = rep
    return out


def feed_is_daytime(updated, now=None):
    """True if the resort feed was updated today between 9:30 AM and 3 PM Pacific,
    when all of the day's lifts should be running (Alpental's upper lifts stop at 3)."""
    tz = ZoneInfo(TZ)
    try:
        u = dt.datetime.fromisoformat((updated or "").replace("Z", "+00:00")).astimezone(tz)
    except ValueError:
        return False
    now = (now or dt.datetime.now(tz)).astimezone(tz)
    return u.date() == now.date() and dt.time(9, 30) <= u.time() <= dt.time(15, 0)


def merge_summit(ots_rep, feed, now=None):
    """Combine OnTheSnow's row with the resort's own feed for Summit or Alpental.

    Snow and base come from the feed; forecast and daily history from OnTheSnow.
    Lift and run counts: the feed if updated midday, else OnTheSnow's daily count, else
    whatever the feed shows running, else the lifts with hours posted in the feed.
    """
    rep, o = dict(ots_rep or {}), dict(feed)
    scheduled = o.pop("lifts_scheduled", 0)
    daytime = feed_is_daytime(o.get("updated"), now)
    # "Opens Dec 26" or "Closed" from OnTheSnow outranks posted hours, which may be listed early.
    not_in_season = re.search(r"\bOpens \w{3} \d|\bClosed\b", rep.get("status") or "")
    if not daytime and rep.get("lifts_open"):
        for k in ("lifts_open", "lifts_total", "runs_open", "runs_total"):
            o.pop(k, None)
    elif o["lifts_open"]:
        o["status"] = f"Open · {o['lifts_open']} of {o['lifts_total']} lifts"
    elif not daytime and scheduled and not not_in_season:
        o["lifts_open"] = scheduled
        o["status"] = f"Scheduled · {scheduled} of {o['lifts_total']} lifts"
    rep.update(o)
    if "last2" in o:
        rep["last3"] = max(rep.get("last3") or 0, o["last2"])
    if "new24" in o and rep.get("reported"):
        rep["reported"] = [dict(x, inches=o["new24"]) if "24" in x["day"] else x for x in rep["reported"]]
    return rep


def ots_whistler():
    s = get("https://www.onthesnow.com/british-columbia/whistler-blackcomb/skireport")
    t = re.sub(r"(\s*\|\s*)+", " | ", html.unescape(re.sub(r"<[^>]+>", " | ", re.sub(r"<(script|style).*?</\1>", " ", s, flags=re.S))))
    rep = {"source": "onthesnow", "status": ""}
    g = lambda pat: (re.search(pat, t) or [None, None])[1]
    rep["new24"] = num(g(r"([\d.]+)\" \| new snow in 24 hr"))
    rep["depth"] = (g(r"\| ([\d.]+\") \| summit") or "") + " summit"
    lo = re.search(r"(\d+) \| of (\d+) \| lifts open", t)
    ru = re.search(r"(\d+) \| of (\d+) \| runs open", t)
    if lo: rep["lifts_open"], rep["lifts_total"] = int(lo[1]), int(lo[2])
    if ru: rep["runs_open"], rep["runs_total"] = int(ru[1]), int(ru[2])
    rep["last7"] = num(g(r"Last 7 days \| ([\d.]+)\""))
    rep["next7"] = num(g(r"Next 7 days \| ([\d.]+)\""))
    m = re.search(r"\| ((?:Open|Closed)[^|]*)\|", t)
    rep["status"] = m.group(1).strip() if m else ""
    m = re.search(r"\| ([\d.]+)\" of fresh snow in the last three days", t)
    rep["last3"] = num(m.group(1)) if m else None
    return rep


# ---------------------------------------------------------------- Open-Meteo
HOURLY = "temperature_2m,snowfall,precipitation,rain,freezing_level_height,wind_speed_10m,wind_gusts_10m,snow_depth,cloud_cover"


def open_meteo(points):
    """points: list of (lat, lon, elev_ft). Returns list of hourly dicts."""
    q = dict(latitude=",".join(f"{p[0]:.3f}" for p in points), longitude=",".join(f"{p[1]:.3f}" for p in points),
             elevation=",".join(f"{p[2] * 0.3048:.0f}" for p in points), hourly=HOURLY, past_days=3, forecast_days=7,
             timezone=TZ, temperature_unit="fahrenheit", wind_speed_unit="mph", precipitation_unit="inch")
    d = json.loads(get("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q), timeout=60))
    d = d if isinstance(d, list) else [d]
    out = []
    for x in d:
        h = x["hourly"]
        u = x.get("hourly_units", {})
        fl = h["freezing_level_height"]
        if u.get("freezing_level_height", "m") == "m":
            fl = [None if v is None else round(v * 3.281) for v in fl]
        sd = h["snow_depth"]
        if u.get("snow_depth", "m") in ("m", "meters"):
            sd = [None if v is None else round(v * 39.37, 1) for v in sd]
        elif u.get("snow_depth") == "ft":
            sd = [None if v is None else round(v * 12, 1) for v in sd]
        out.append(dict(time=h["time"], t=h["temperature_2m"], snow=h["snowfall"], precip=h["precipitation"], rain=h["rain"],
                        fl=fl, wind=h["wind_speed_10m"], gust=h["wind_gusts_10m"], depth=sd, cloud=h["cloud_cover"],
                        units=u))
    return out


# ---------------------------------------------------------------- SNOTEL
def snotel(triplets):
    end = dt.date.today()
    beg = end - dt.timedelta(days=10)
    q = dict(stationTriplets=",".join(triplets), elements="SNWD,WTEQ,TMAX,TMIN", duration="DAILY",
             beginDate=beg.isoformat(), endDate=end.isoformat())
    d = json.loads(get("https://wcc.sc.egov.usda.gov/awdbRestApi/services/v1/data?" + urllib.parse.urlencode(q), timeout=90))
    meta = {}
    try:
        st = json.loads(get("https://wcc.sc.egov.usda.gov/awdbRestApi/services/v1/stations?" +
                            urllib.parse.urlencode(dict(stationTriplets=",".join(triplets))), timeout=60))
        meta = {s["stationTriplet"]: s for s in st}
    except Exception:
        pass
    out = {}
    for s in d:
        series = {}
        for el in s.get("data", []):
            code = el["stationElement"]["elementCode"]
            for v in el.get("values", []):
                series.setdefault(v["date"][:10], {})[code] = v.get("value")
        m = meta.get(s["stationTriplet"], {})
        out[s["stationTriplet"]] = dict(name=m.get("name"), elev=m.get("elevation"),
                                         series=[dict(date=k, **v) for k, v in sorted(series.items())])
    return out


def wsdot_passes():
    """Current WSDOT pass conditions and restrictions, keyed by WSDOT pass id."""
    d = json.loads(get("https://wsdot.com/travel/real-time/service/api/MountainPass"))
    out = {}
    for it in d:
        mp, c = it.get("mountainPass") or {}, it.get("condition") or {}
        restr = []
        for k in ("restrictionOne", "restrictionTwo"):
            r = c.get(k) or {}
            if r.get("publicPage"):
                restr.append(dict(dir=r.get("travelDirectionName", ""), text=" ".join(r["publicPage"].split())))
        out[str(mp.get("mountainPassId"))] = dict(
            name=" ".join(str(mp.get("mountainPassName", "")).split()), temp=c.get("temperature"),
            weather=c.get("weather"), road=(c.get("roadCondition") or "").strip(), advisory=c.get("travelAdvisoryFlag"),
            restrictions=restr, updated=c.get("displayDate"),
            url=f"https://wsdot.com/travel/real-time/mountainpasses/{mp.get('friendlyName', '')}")
    return out


def sunrise_local(day, lat, lon):
    """Approximate local sunrise (datetime, America/Los_Angeles) — NOAA low-precision formula."""
    import math
    n = day.timetuple().tm_yday
    g = 2 * math.pi / 365 * (n - 1)
    eq = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g) - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = 0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g)
    ha = math.degrees(math.acos(math.cos(math.radians(90.833)) / (math.cos(math.radians(lat)) * math.cos(decl)) - math.tan(math.radians(lat)) * math.tan(decl)))
    utc_min = 720 - 4 * (lon + ha) - eq
    base = dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc) + dt.timedelta(minutes=utc_min)
    return base.astimezone(ZoneInfo(TZ))


def tomtom_key():
    p = Path(os.environ.get("POW_TOMTOM_KEY_FILE", Path.home() / ".config/pow/tomtom.key"))
    k = os.environ.get("POW_TOMTOM_KEY") or (p.read_text().strip() if p.exists() else "")
    return k or None


def tomtom_drives(dests, days):
    """Predicted drive minutes from ORIGIN for a few departure times around each target.

    dests: list of (id, lat, lon, target_fn, static_hours) where target_fn(day) gives the
    local arrival target. For future departures TomTom uses historical traffic for that
    weekday and hour; departures within the next hour include live traffic.
    Returns {id: {date: [{"depart": iso, "minutes": m, "free": m0}, ...]}}.
    """
    key = tomtom_key()
    if not key:
        raise RuntimeError("no TomTom key (put one in ~/.config/pow/tomtom.key)")
    tz = ZoneInfo(TZ)
    now = dt.datetime.now(tz)
    jobs = []
    for did, lat, lon, target_fn, hours in dests:
        for day in days:
            target = target_fn(day)
            t0 = target - dt.timedelta(hours=hours)
            t0 = t0.replace(minute=(t0.minute // 15) * 15, second=0, microsecond=0)
            for k in range(-4, 3):
                dep = t0 + dt.timedelta(minutes=30 * k)
                if dep > now + dt.timedelta(minutes=5):
                    jobs.append((did, day.isoformat(), dep, lat, lon))

    def one(job):
        did, day, dep, lat, lon = job
        url = (f"https://api.tomtom.com/routing/1/calculateRoute/{ORIGIN['lat']},{ORIGIN['lon']}:{lat},{lon}/json?"
               + urllib.parse.urlencode(dict(key=key, departAt=dep.isoformat(timespec="seconds"), traffic="true",
                                             routeType="fastest", travelMode="car", computeTravelTimeFor="all")))
        for attempt in range(3):
            try:
                sm = json.loads(get(url, timeout=30))["routes"][0]["summary"]
                return did, day, dict(depart=dep.isoformat(timespec="minutes"),
                                      minutes=round(sm["travelTimeInSeconds"] / 60),
                                      free=round(sm.get("noTrafficTravelTimeInSeconds", sm["travelTimeInSeconds"]) / 60),
                                      km=round(sm["lengthInMeters"] / 1000))
            except urllib.error.HTTPError as e:
                if e.code in (403, 401):
                    raise
                time.sleep(1.5 * (attempt + 1))
            except Exception:
                time.sleep(1.5 * (attempt + 1))
        return did, day, None

    out = {}
    with ThreadPoolExecutor(4) as ex:   # free tier allows ~5 requests/second
        for did, day, r in ex.map(one, jobs):
            if r:
                out.setdefault(did, {}).setdefault(day, []).append(r)
    for v in out.values():
        for lst in v.values():
            lst.sort(key=lambda x: x["depart"])
    if jobs and not out:
        raise RuntimeError("TomTom returned no routes")
    return out


def traffic_profile(weeks=12):
    """Day-of-week x 15-min profiles from traffic_log.py's CSV.

    Returns (lookup, info). lookup(seg, local_datetime) -> (delay_minutes, source, n) or None.
    Prefers our own observed readings for that weekday and time (+/-15 min, >=3 samples);
    otherwise WSDOT's own time-of-day average from the log. Delay is measured against the
    segment's free-flow time (10th percentile of everything logged), and is only offered once
    a segment has a full day of history so that baseline includes the quiet overnight hours.
    """
    import csv
    import statistics
    if not TRAFFIC_LOG.exists():
        return None, {"samples": 0}
    tz = ZoneInfo(TZ)
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(weeks=weeks)
    obs, avg, allv, span = {}, {}, {}, {}
    n = 0
    with TRAFFIC_LOG.open() as f:
        for row in csv.DictReader(f):
            try:
                t = dt.datetime.fromisoformat(row["utc"].replace("Z", "+00:00"))
                seg, cur = int(row["segment"]), float(row["current"])
            except (ValueError, KeyError):
                continue
            if t < cutoff:
                continue
            n += 1
            lt = t.astimezone(tz)
            slot = (lt.hour * 60 + lt.minute) // 15
            obs.setdefault((seg, lt.weekday(), slot), []).append(cur)
            allv.setdefault(seg, []).append(cur)
            if row.get("average"):
                a = float(row["average"])
                avg.setdefault((seg, slot), []).append(a)
                allv[seg].append(a)
            lo, hi = span.get(seg, (t, t))
            span[seg] = (min(lo, t), max(hi, t))
    base = {}
    for seg, vals in allv.items():
        lo, hi = span[seg]
        if hi - lo >= dt.timedelta(hours=22):
            vals = sorted(vals)
            base[seg] = vals[max(0, int(len(vals) * 0.1) - 1)]

    def near(d, key_fn, slot):
        vals = []
        for sl in (slot - 1, slot, slot + 1):
            vals += d.get(key_fn(sl % 96), [])
        return vals

    def lookup(seg, when):
        if seg not in base:
            return None
        lt = when.astimezone(tz)
        slot = (lt.hour * 60 + lt.minute) // 15
        o = near(obs, lambda sl: (seg, lt.weekday(), sl), slot)
        if len(o) >= 3:
            return max(0.0, statistics.median(o) - base[seg]), "observed", len(o)
        a = near(avg, lambda sl: (seg, sl), slot)
        if a:
            return max(0.0, statistics.median(a) - base[seg]), "wsdot-average", len(a)
        return None

    days = (max(h for _, h in span.values()) - min(l for l, _ in span.values())).total_seconds() / 86400 if span else 0
    return lookup, {"samples": n, "days": round(days, 1), "segments_ready": len(base)}


def learned_delay(lookup, dest, depart):
    """Sum of logged WSDOT delays along dest's covered segments for a departure time."""
    segs = ROUTE_SEGMENTS.get(dest) or []
    if not lookup or not segs:
        return None
    total, srcs, nmin = 0.0, set(), None
    for seg, off, frac in segs:
        r = lookup(seg, depart + dt.timedelta(minutes=off))
        if r is None:
            return None
        d, src, n = r
        total += frac * d
        srcs.add(src)
        nmin = n if nmin is None else min(nmin, n)
    return dict(delay=round(total), src="observed" if srcs == {"observed"} else "wsdot-average", n=nmin)


# ---------------------------------------------------------------- main
def main():
    status = {}
    data = dict(generated=dt.datetime.now().astimezone().isoformat(timespec="minutes"),
                today=dt.date.today().isoformat(), status=status)

    with ThreadPoolExecutor(6) as ex:
        f_avy = ex.submit(safe, "nwac_avalanche", nwac_avy, status)
        f_wx = ex.submit(safe, "nwac_weather", nwac_wx, status)
        f_ac = ex.submit(safe, "avalanche_canada", avcan, status)
        f_ots = ex.submit(safe, "onthesnow_wa", ots_wa, status)
        f_wb = ex.submit(safe, "onthesnow_whistler", ots_whistler, status)
        f_ss = ex.submit(safe, "summit_feed", summit_feed, status)
        f_wp = ex.submit(safe, "wsdot_passes", wsdot_passes, status)
        trip = sorted({t["snotel"] for t in TOURS if t["snotel"]})
        f_sn = ex.submit(safe, "snotel", lambda: snotel(trip), status)
        pts = [(r["lat"], r["lon"], (r["base"] + r["top"]) / 2) for r in RESORTS] + \
              [(t["lat"], t["lon"], (t["th"] + t["top"]) / 2) for t in TOURS]
        f_om = ex.submit(safe, "open_meteo", lambda: open_meteo(pts), status)

    zones = f_avy.result() or {}
    if f_ac.result():
        zones["avcan"] = f_ac.result()
    data["zones"] = zones
    data["nwac_wx"] = f_wx.result()
    ots = f_ots.result() or {}
    ss = f_ss.result() or {}
    om = f_om.result() or []
    sn = f_sn.result() or {}

    res = []
    for i, r in enumerate(RESORTS):
        r = dict(r)
        r["pass"] = r.pop("pass_")
        r["report"] = (f_wb.result() if r["id"] == "whistler" else ots.get(r["ots"])) or None
        if r["id"] in ss:
            r["report"] = merge_summit(r["report"], ss[r["id"]])
        r["model"] = om[i] if i < len(om) else None
        res.append(r)
    data["resorts"] = res

    # ---- driving: arrival targets are first chair minus 45 min (resorts) or sunrise (tours);
    # the page refines the buffer (weekend, powder day) and picks the leave-by time.
    tz = ZoneInfo(TZ)
    days = [dt.date.today() + dt.timedelta(days=i) for i in range(6)]

    def at(day, hhmm):
        h, m = map(int, hhmm.split(":"))
        return dt.datetime(day.year, day.month, day.day, h, m, tzinfo=tz)
    dests = []
    for r in RESORTS:
        la, lo = PARK[r["id"]]
        first = FIRST_CHAIR.get(r["id"], "9:00")
        dests.append((r["id"], la, lo, lambda d, f=first: at(d, f) - dt.timedelta(minutes=45), r["drive"]))
    for t in TOURS:
        la, lo = PARK[t["id"]]
        dests.append((t["id"], la, lo, lambda d, la=la, lo=lo: sunrise_local(d, la, lo), t["drive"]))
    if tomtom_key():
        drives = safe("tomtom", lambda: tomtom_drives(dests, days), status) or {}
    else:
        drives = {}
        status["tomtom"] = "not configured (no key in ~/.config/pow/tomtom.key)"
    lookup, tinfo = traffic_profile()
    data["traffic_log"] = tinfo
    for did, per_day in drives.items():
        for lst in per_day.values():
            for p_ in lst:
                ld = learned_delay(lookup, did, dt.datetime.fromisoformat(p_["depart"]))
                if ld:
                    p_["learned"] = ld
    data["origin"] = ORIGIN
    data["passes"] = f_wp.result() or {}
    for r in res:
        r["park"] = PARK[r["id"]]
        r["passes"] = PASSES.get(r["id"], [])
        r["first_chair"] = FIRST_CHAIR.get(r["id"], "9:00")
        r["drives"] = drives.get(r["id"])

    tours = []
    for j, t in enumerate(TOURS):
        t = dict(t)
        k = len(RESORTS) + j
        t["model"] = om[k] if k < len(om) else None
        t["snotel_data"] = sn.get(t["snotel"]) if t["snotel"] else None
        la, lo = PARK[t["id"]]
        t["park"] = [la, lo]
        t["passes"] = PASSES.get(t["id"], [])
        t["sunrise"] = {d.isoformat(): sunrise_local(d, la, lo).strftime("%H:%M") for d in days}
        t["drives"] = drives.get(t["id"])
        tours.append(t)
    data["tours"] = tours

    out = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else HERE / "data.json"
    out.write_text(json.dumps(data, separators=(",", ":")))
    print(f"wrote {out} ({out.stat().st_size // 1024} KB)")
    for k, v in status.items():
        print(f"  {k:20s} {v}")


if __name__ == "__main__":
    main()
