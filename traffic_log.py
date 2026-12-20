#!/usr/bin/env python3
"""Log WSDOT travel times for the segments on the drives to the mountains.

Run every 15 minutes (systemd timer pow-traffic-log). Appends one CSV row per segment:
    utc_iso,segment_id,current_min,average_min
to ~/.local/share/pow/wsdot_travel_times.csv (override with POW_TRAFFIC_LOG).
refresh.py turns the log into day-of-week x time-of-day profiles. Standard library only.
"""
import csv
import datetime as dt
import json
import os
import sys
import urllib.request
from pathlib import Path

URL = "https://wsdot.com/travel/real-time/service/api/GetTravelTimeInfo"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"
LOG = Path(os.environ.get("POW_TRAFFIC_LOG", Path.home() / ".local/share/pow/wsdot_travel_times.csv"))

# Outbound and return directions of every segment refresh.py uses (see ROUTE_SEGMENTS there).
SEGMENTS = {
    74: "Seattle to Issaquah", 73: "Issaquah to Seattle",
    114: "North Bend to Ellensburg (EB)", 115: "Ellensburg to North Bend (WB)",
    4: "Seattle to Everett", 1: "Everett to Seattle",
    267: "Everett to Arlington", 266: "Arlington to Everett",
    33: "Seattle to Renton", 32: "Renton to Seattle",
    70: "Renton to Auburn", 67: "Auburn to Renton",
    20: "Seattle to Federal Way", 17: "Federal Way to Seattle",
    382: "Federal Way to Tacoma", 303: "Tacoma to Federal Way",
    313: "Tacoma to Olympia", 126: "Olympia to Tacoma",
}


def main():
    req = urllib.request.Request(URL, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=40) as r:
        items = json.loads(r.read().decode("utf-8"))
    now = dt.datetime.now(dt.timezone.utc).replace(second=0, microsecond=0).isoformat().replace("+00:00", "Z")
    rows = []
    for it in items:
        sid = it.get("travelTimeID")
        cur, avg = it.get("currentTime"), it.get("averageTime")
        if sid in SEGMENTS and isinstance(cur, (int, float)) and cur > 0:
            rows.append([now, sid, cur, avg if isinstance(avg, (int, float)) else ""])
    if not rows:
        print("no matching segments in WSDOT response", file=sys.stderr)
        sys.exit(1)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    new = not LOG.exists()
    with LOG.open("a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["utc", "segment", "current", "average"])
        w.writerows(rows)
    print(f"logged {len(rows)} segments at {now}")


if __name__ == "__main__":
    main()
