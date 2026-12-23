"""CAPTAIN RICK'S MOVEMENT DETECTOR — an AARPOTECH program, named and
built at Captain Rick's word (2026-12-23). Watches the live USGS
earthquake feed and detects new
seismic activity: every event the USGS network reports, filtered by
the watchman's own rules — how big, and how close to home.

One-shot mode prints an honest report of the feed right now: counted
numbers, the biggest, the nearest to home, the most recent — plus a
station analysis: how many seismic stations sit around the biggest
event and around home, and the closest five, from the IRIS/EarthScope
FDSN station service. Watch mode polls the feed and calls out each
NEW event the moment it lands, and keeps a log. Detection only — it
reports what the ground did; it does not predict anything.
USGS and FDSN data in, honest numbers out."""

import json
import math
import sys
import time
import urllib.error
import urllib.request

FEEDS = {
    "hour": "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson",
    "day": "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_day.geojson",
    "week": "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_week.geojson",
}

# Home: the Lansing/Holt ground Rick stands on. The watch measures
# every event's distance from here.
HOME_LAT, HOME_LON = 42.6915, -84.5484
HOME_NAME = "home (Lansing/Holt, MI)"


def fetch(feed="day"):
    url = FEEDS[feed]
    req = urllib.request.Request(url, headers={"User-Agent": "AARPOTECH-MovementDetector/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


# The station service: IRIS FDSN station query (service.iris.edu now
# answers from EarthScope; the redirect is followed automatically).
STATION_SERVICE = "https://service.iris.edu/fdsnws/station/1/query"
MI_PER_DEG = 69.0  # close enough for turning a mile radius into degrees


def stations_near(lat, lon, maxradius_deg):
    """Ask the FDSN station service what seismic stations sit within
    maxradius_deg of a point. Returns {"count", "operating", "closest"}
    — counted numbers and the five nearest stations on record — or
    None when the service cannot be reached, so the caller can say so
    plainly instead of failing."""
    url = (f"{STATION_SERVICE}?format=text&level=station"
           f"&latitude={lat:.4f}&longitude={lon:.4f}"
           f"&maxradius={maxradius_deg:.2f}")
    req = urllib.request.Request(url, headers={"User-Agent": "AARPOTECH-MovementDetector/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            text = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as ex:
        if ex.code in (204, 404):  # the service's way of saying "none there"
            return {"count": 0, "operating": 0, "closest": []}
        return None
    except Exception:
        return None
    # The service answers one row per station EPOCH — the same station
    # can appear several times under different start/end windows.
    # Count each distinct station once: nearest epoch sets its place,
    # and it counts as operating if any epoch is still open.
    by_station = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 6:
            continue
        try:
            slat, slon = float(parts[2]), float(parts[3])
        except ValueError:
            continue
        end = parts[7] if len(parts) > 7 else ""
        key = (parts[0], parts[1])
        dist = haversine_mi(lat, lon, slat, slon)
        cur = by_station.get(key)
        if cur is None:
            by_station[key] = {
                "network": parts[0],
                "station": parts[1],
                "name": parts[5] or "unnamed site",
                "dist_mi": dist,
                "operating": not end,
                "end": end,
            }
        else:
            cur["dist_mi"] = min(cur["dist_mi"], dist)
            if not end:
                cur["operating"] = True
                cur["end"] = ""
            elif end > cur["end"]:
                cur["end"] = end
    found = sorted(by_station.values(), key=lambda s: s["dist_mi"])
    return {
        "count": len(found),
        "operating": sum(1 for s in found if s["operating"]),
        "closest": found[:5],
    }


def station_block(label, lat, lon, radius_deg, radius_desc):
    """Formatted station-analysis lines for one point, or the plain
    unreachable note when the service does not answer."""
    res = stations_near(lat, lon, radius_deg)
    if res is None:
        return [f"{label}: station service unreachable — no station numbers this run."]
    lines = [f"{label}: {res['count']} stations on record within {radius_desc} "
             f"({res['operating']} still operating)."]
    if res["closest"]:
        lines.append("  Closest 5:")
        for s in res["closest"]:
            state = "operating" if s["operating"] else f"closed {s['end'][:4]}"
            lines.append(f"    {s['network']} {s['station']} — {s['name']} — "
                         f"{s['dist_mi']:,.0f} mi ({state})")
    else:
        lines.append("  No stations on record within that radius.")
    return lines


def haversine_mi(lat1, lon1, lat2, lon2):
    R = 3958.8  # Earth radius, miles
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def events(data):
    out = []
    for f in data.get("features", []):
        p = f.get("properties", {})
        g = f.get("geometry", {}).get("coordinates") or [None, None, None]
        if p.get("mag") is None or g[0] is None:
            continue
        out.append({
            "id": f.get("id"),
            "mag": p["mag"],
            "place": p.get("place") or "unknown place",
            "time": p.get("time"),            # epoch ms, UTC
            "depth_km": g[2],
            "lat": g[1],
            "lon": g[0],
            "dist_mi": haversine_mi(HOME_LAT, HOME_LON, g[1], g[0]),
            "tsunami": p.get("tsunami", 0),
            "felt": p.get("felt"),
            "url": p.get("url"),
        })
    return out


def when_str(epoch_ms):
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(epoch_ms / 1000))


def fmt(e):
    return (f"M{e['mag']:.1f} — {e['place']} — {when_str(e['time'])} — "
            f"depth {e['depth_km']:.0f} km — {e['dist_mi']:,.0f} mi from {HOME_NAME}")


def report(data, min_mag=0.0):
    evs = [e for e in events(data) if e["mag"] >= min_mag]
    evs.sort(key=lambda e: e["time"], reverse=True)
    lines = []
    lines.append(f"USGS feed count: {data.get('metadata', {}).get('count', len(evs))} events; "
                 f"{len(evs)} at M{min_mag:.1f} or above.")
    bands = {"under M1": 0, "M1–2.9": 0, "M3–4.9": 0, "M5+": 0}
    for e in evs:
        if e["mag"] < 1: bands["under M1"] += 1
        elif e["mag"] < 3: bands["M1–2.9"] += 1
        elif e["mag"] < 5: bands["M3–4.9"] += 1
        else: bands["M5+"] += 1
    lines.append("By size: " + ", ".join(f"{k}: {v}" for k, v in bands.items()))
    if evs:
        biggest = max(evs, key=lambda e: e["mag"])
        nearest = min(evs, key=lambda e: e["dist_mi"])
        lines.append(f"BIGGEST: {fmt(biggest)}")
        lines.append(f"NEAREST: {fmt(nearest)}")
        lines.append(f"MOST RECENT: {fmt(evs[0])}")
        lines.append("")
        lines.extend(station_block(
            f"STATION ANALYSIS — biggest event (M{biggest['mag']:.1f}, {biggest['place']})",
            biggest["lat"], biggest["lon"], 10.0, "10 degrees (~690 mi)"))
        lines.extend(station_block(
            "HOME STATIONS",
            HOME_LAT, HOME_LON, 300 / MI_PER_DEG, f"~300 mi of {HOME_NAME}"))
    return "\n".join(lines), evs


def watch(feed="hour", min_mag=2.5, near_mi=500, poll_s=60, log_path="seismic-log.txt"):
    seen = set()
    first = True
    print(f"Watching USGS {feed} feed every {poll_s}s — new events at M{min_mag}+, "
          f"NEAR flag inside {near_mi} mi of {HOME_NAME}. Ctrl-C to stop.")
    while True:
        try:
            data = fetch(feed)
            evs = events(data)
            for e in sorted(evs, key=lambda x: x["time"]):
                if e["id"] in seen:
                    continue
                seen.add(e["id"])
                if first:
                    continue  # first pass only learns what's already there
                if e["mag"] >= min_mag:
                    tag = " *** NEAR HOME ***" if e["dist_mi"] <= near_mi else ""
                    line = f"NEW: {fmt(e)}{tag}"
                    print(line, flush=True)
                    with open(log_path, "a") as fh:
                        fh.write(line + "\n")
            first = False
        except Exception as ex:
            print(f"feed read failed ({ex}); will retry", flush=True)
        time.sleep(poll_s)


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--watch" in args:
        watch()
    else:
        feed = "day"
        for a in args:
            if a in FEEDS:
                feed = a
        text, _ = report(fetch(feed))
        print(f"--- USGS past {feed}, as of {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())} ---")
        print(text)
