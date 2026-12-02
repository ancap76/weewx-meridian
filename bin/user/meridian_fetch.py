#
#    Copyright (c) 2026 Matt (ancap76)
#
#    See the file LICENSE for your full rights.
#
"""Fetch the optional external data used by the Meridian skin.

Writes small JSON files into the Meridian HTML_ROOT:

    forecast.json     Open-Meteo forecast: 5 days, current condition, rain outlook
    airquality.json   Open-Meteo air quality (O3, NO2, SO2, CO, NH3, PM, AOD, US AQI)
                      + pollen (Open-Meteo in Europe, or Google Pollen API with a key)
    quake.json        USGS earthquake feed: latest / nearest / largest M2.5+ event

Runs two ways:

  1. As a weewx service (installed by default). A background thread fetches on
     its own schedule, so it never delays archive records or reports:

        [Engine]
            [[Services]]
                restful_services = ..., user.meridian_fetch.MeridianFetch

  2. From the command line or cron, e.g. to test:

        python3 /etc/weewx/bin/user/meridian_fetch.py --config /etc/weewx/weewx.conf --once

Configuration, all optional, in weewx.conf:

    [MeridianFetch]
        enable = true
        # html_root = /var/www/html/weewx/meridian   (default: the Meridian report's HTML_ROOT)
        forecast_interval = 3600
        airquality_interval = 3600
        quake_interval = 900
        quake_mode = latest          # latest | nearest | largest
        quake_min_magnitude = 2.5
        pollen_api_key = ""          # Google Pollen API key, for pollen outside Europe

solar.json is not fetched here; see examples/solar.json in the repository for the format.
"""

import argparse
import json
import logging
import math
import os
import threading
import time
import urllib.parse
import urllib.request

log = logging.getLogger(__name__)

VERSION = "1.0.0"
USER_AGENT = "weewx-meridian/%s (+https://github.com/ancap76/weewx-meridian)" % VERSION

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
AIRQUALITY_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
POLLEN_URL = "https://pollen.googleapis.com/v1/forecast:lookup"
USGS_URL = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/2.5_day.geojson"

# WMO weather interpretation codes (Open-Meteo)
WMO = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Freezing fog",
    51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle",
    56: "Freezing drizzle", 57: "Freezing drizzle",
    61: "Light rain", 63: "Rain", 65: "Heavy rain",
    66: "Freezing rain", 67: "Freezing rain",
    71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains",
    80: "Rain showers", 81: "Rain showers", 82: "Violent showers",
    85: "Snow showers", 86: "Heavy snow showers",
    95: "Thunderstorm", 96: "Thunderstorm with hail", 99: "Thunderstorm with hail",
}
SNOW_CODES = {71, 73, 75, 77, 85, 86}


# -----------------------------------------------------------------------------
# HTTP + file helpers
# -----------------------------------------------------------------------------

def get_json(url, params=None, timeout=20):
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def write_json(path, data):
    """Write atomically so the web server never serves a half-written file."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


# -----------------------------------------------------------------------------
# Jobs. Each returns the dict to write; pure functions of the API responses so
# they can be tested offline.
# -----------------------------------------------------------------------------

def build_forecast(resp, now=None):
    now = now or time.time()
    cur = resp.get("current") or {}
    code = cur.get("weather_code")
    daily = resp.get("daily") or {}
    days = []
    for i, date in enumerate((daily.get("time") or [])[:5]):
        dcode = _idx(daily, "weather_code", i)
        days.append({
            "date": date,
            "code": dcode,
            "condition": WMO.get(dcode, ""),
            "lo": _idx(daily, "temperature_2m_min", i),
            "hi": _idx(daily, "temperature_2m_max", i),
            "pop": _idx(daily, "precipitation_probability_max", i),
            "wind": _idx(daily, "wind_speed_10m_max", i),
            "wind_dir": _idx(daily, "wind_direction_10m_dominant", i),
        })
    return {
        "generated": int(now),
        "source": "open-meteo",
        "units": {"temperature": "degree_C", "speed": "km_per_hour"},
        "current": {"code": code, "condition": WMO.get(code, ""),
                    "cloud_cover": cur.get("cloud_cover"), "is_day": cur.get("is_day")},
        "outlook": outlook(resp, cur.get("time")),
        "next3h": next_hours(resp, cur.get("time"), 3),
        "days": days,
    }


def next_hours(resp, current_time, n):
    """Temperature range, mean wind, prevailing direction and peak gust over the next n hours."""
    hourly = resp.get("hourly") or {}
    times = hourly.get("time") or []
    if not times:
        return None
    key = (current_time or times[0])[:13]
    start = next((i for i, t in enumerate(times) if t[:13] > key), None)
    if start is None:
        return None
    idx = range(start, min(start + n, len(times)))

    def col(name):
        return [v for v in (_idx(hourly, name, i) for i in idx) if v is not None]

    temps, winds, gusts = col("temperature_2m"), col("wind_speed_10m"), col("wind_gusts_10m")
    dirs = col("wind_direction_10m")
    wdir = None
    if dirs:
        x = sum(math.sin(math.radians(d)) for d in dirs)
        y = sum(math.cos(math.radians(d)) for d in dirs)
        wdir = round(math.degrees(math.atan2(x, y))) % 360
    return {
        "tmin": min(temps) if temps else None,
        "tmax": max(temps) if temps else None,
        "wind": round(sum(winds) / len(winds), 1) if winds else None,
        "wind_dir": wdir,
        "gust": max(gusts) if gusts else None,
    }


def _idx(d, key, i):
    try:
        return d[key][i]
    except (KeyError, IndexError, TypeError):
        return None


def outlook(resp, current_time):
    """'dry until 22:00', 'rain from 15:00', 'snow until 09:00', 'dry next 24 h'."""
    hourly = resp.get("hourly") or {}
    times = hourly.get("time") or []
    if not times:
        return ""
    start_key = (current_time or times[0])[:13]  # 'YYYY-MM-DDTHH'
    start = next((i for i, t in enumerate(times) if t[:13] >= start_key), 0)
    window = range(start, min(start + 24, len(times)))

    def wet(i):
        pop = _idx(hourly, "precipitation_probability", i) or 0
        mm = _idx(hourly, "precipitation", i) or 0
        return pop >= 50 or mm >= 0.2

    def kind(i):
        return "snow" if _idx(hourly, "weather_code", i) in SNOW_CODES else "rain"

    idx = list(window)
    if not idx:
        return ""
    if wet(idx[0]):
        word = kind(idx[0])
        stop = next((i for i in idx if not wet(i)), None)
        return "%s until %s" % (word, times[stop][11:16]) if stop is not None else "%s next 24 h" % word
    first = next((i for i in idx if wet(i)), None)
    if first is None:
        return "dry next 24 h"
    return "dry until %s" % times[first][11:16]


POLLEN_LEVELS = [(0, "None"), (10, "Low"), (50, "Moderate"), (200, "High")]


def grains_level(v):
    if v is None:
        return None
    if v <= 0:
        return "None"
    for limit, name in POLLEN_LEVELS[1:]:
        if v < limit:
            return name
    return "Very high"


def build_airquality(resp, pollen_resp=None, now=None):
    cur = resp.get("current") or {}
    out = {
        "generated": int(now or time.time()),
        "source": "open-meteo",
        "units": "microgram_per_meter_cubed",
        "current": {
            "o3": cur.get("ozone"), "no2": cur.get("nitrogen_dioxide"),
            "so2": cur.get("sulphur_dioxide"), "co": cur.get("carbon_monoxide"),
            "nh3": cur.get("ammonia"), "pm2_5": cur.get("pm2_5"),
            "pm10_0": cur.get("pm10"), "aod": cur.get("aerosol_optical_depth"),
            "us_aqi": cur.get("us_aqi"),
        },
        "pollen": None,
        "pollen_source": None,
    }
    if pollen_resp:
        out["pollen"] = google_pollen(pollen_resp)
        out["pollen_source"] = "google"
    else:
        def worst(*keys):
            vals = [cur.get(k) for k in keys if cur.get(k) is not None]
            return max(vals) if vals else None
        grass = worst("grass_pollen")
        tree = worst("birch_pollen", "alder_pollen", "olive_pollen")
        weed = worst("mugwort_pollen", "ragweed_pollen")
        if any(v is not None for v in (grass, tree, weed)):
            out["pollen"] = {k: {"level": grains_level(v), "value": v}
                             for k, v in (("grass", grass), ("tree", tree), ("weed", weed))}
            out["pollen_source"] = "open-meteo"
    return out


def google_pollen(resp):
    out = {}
    try:
        types = resp["dailyInfo"][0].get("pollenTypeInfo", [])
    except (KeyError, IndexError, TypeError):
        types = []
    for t in types:
        key = (t.get("code") or "").lower()
        if key not in ("grass", "tree", "weed"):
            continue
        info = t.get("indexInfo") or {}
        out[key] = {"level": info.get("category") or "None", "value": info.get("value", 0)}
    return out


def build_quake(resp, lat, lon, mode="latest", min_mag=2.5, now=None):
    best = None
    for feat in resp.get("features") or []:
        p = feat.get("properties") or {}
        g = (feat.get("geometry") or {}).get("coordinates") or []
        if p.get("mag") is None or p["mag"] < min_mag or len(g) < 3:
            continue
        q = {
            "mag": round(p["mag"], 1),
            "place": p.get("place") or "",
            "time": int(p.get("time", 0) / 1000),
            "depth_km": round(g[2], 1),
            "lat": g[1], "lon": g[0],
            "distance_km": round(haversine_km(lat, lon, g[1], g[0]), 1),
            "url": p.get("url", ""),
        }
        if best is None:
            best = q
        elif mode == "nearest" and q["distance_km"] < best["distance_km"]:
            best = q
        elif mode == "largest" and q["mag"] > best["mag"]:
            best = q
        elif mode == "latest" and q["time"] > best["time"]:
            best = q
    if best:
        # USGS places read "48 km SSW of Somewhere, Chile"; keep the locality.
        if " of " in best["place"]:
            best["place"] = best["place"].split(" of ", 1)[1]
    return {"generated": int(now or time.time()), "source": "usgs", "quake": best}


# -----------------------------------------------------------------------------
# Runner
# -----------------------------------------------------------------------------

class Fetcher:
    def __init__(self, config_dict):
        self.cfg = config_dict.get("MeridianFetch", {})
        stn = config_dict.get("Station", {})
        self.lat = float(stn.get("latitude"))
        self.lon = float(stn.get("longitude"))
        self.html_root = self.cfg.get("html_root") or self._report_root(config_dict)
        self.jobs = {
            "forecast": (int(self.cfg.get("forecast_interval", 3600)), self.fetch_forecast),
            "airquality": (int(self.cfg.get("airquality_interval", 3600)), self.fetch_airquality),
            "quake": (int(self.cfg.get("quake_interval", 900)), self.fetch_quake),
        }
        self.last = {k: 0 for k in self.jobs}

    @staticmethod
    def _report_root(config_dict):
        root = config_dict.get("WEEWX_ROOT", "")
        sr = config_dict.get("StdReport", {})
        html = sr.get("Meridian", {}).get("HTML_ROOT") or \
            os.path.join(sr.get("HTML_ROOT", "public_html"), "meridian")
        return os.path.join(root, html)

    def _path(self, name):
        os.makedirs(self.html_root, exist_ok=True)
        return os.path.join(self.html_root, name)

    def fetch_forecast(self):
        resp = get_json(FORECAST_URL, {
            "latitude": self.lat, "longitude": self.lon, "timezone": "auto",
            "current": "weather_code,cloud_cover,is_day",
            "hourly": "precipitation_probability,precipitation,weather_code,temperature_2m,"
                      "wind_speed_10m,wind_direction_10m,wind_gusts_10m",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                     "precipitation_probability_max,wind_speed_10m_max,"
                     "wind_direction_10m_dominant",
            "forecast_days": 6,
        })
        write_json(self._path("forecast.json"), build_forecast(resp))

    def fetch_airquality(self):
        resp = get_json(AIRQUALITY_URL, {
            "latitude": self.lat, "longitude": self.lon, "timezone": "auto",
            "current": "us_aqi,pm10,pm2_5,carbon_monoxide,nitrogen_dioxide,sulphur_dioxide,"
                       "ozone,aerosol_optical_depth,ammonia,grass_pollen,birch_pollen,"
                       "alder_pollen,olive_pollen,mugwort_pollen,ragweed_pollen",
        })
        pollen = None
        key = self.cfg.get("pollen_api_key")
        if key:
            try:
                pollen = get_json(POLLEN_URL, {"key": key, "location.latitude": self.lat,
                                               "location.longitude": self.lon, "days": 1})
            except Exception as e:
                log.warning("meridian_fetch: pollen request failed: %s", e)
        write_json(self._path("airquality.json"), build_airquality(resp, pollen))

    def fetch_quake(self):
        resp = get_json(USGS_URL)
        data = build_quake(resp, self.lat, self.lon,
                           mode=self.cfg.get("quake_mode", "latest"),
                           min_mag=float(self.cfg.get("quake_min_magnitude", 2.5)))
        write_json(self._path("quake.json"), data)

    def run_due(self, force=False, only=None):
        now = time.time()
        for name, (interval, fn) in self.jobs.items():
            if only and name not in only:
                continue
            if force or now - self.last[name] >= interval:
                try:
                    fn()
                    self.last[name] = now
                    log.debug("meridian_fetch: %s updated", name)
                except Exception as e:
                    # Retry after a fifth of the interval rather than waiting a full cycle.
                    self.last[name] = now - interval * 0.8
                    log.warning("meridian_fetch: %s failed: %s", name, e)


try:
    from weewx.engine import StdService
except ImportError:  # running stand-alone without weewx on the path
    StdService = object


class MeridianFetch(StdService):
    """weewx service that runs the fetcher in a daemon thread."""

    def __init__(self, engine, config_dict):
        super().__init__(engine, config_dict)
        cfg = config_dict.get("MeridianFetch", {})
        if str(cfg.get("enable", "true")).lower() in ("false", "no", "0"):
            log.info("meridian_fetch: disabled")
            return
        try:
            self.fetcher = Fetcher(config_dict)
        except (TypeError, ValueError) as e:
            log.error("meridian_fetch: bad configuration: %s", e)
            return
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._loop, name="meridian-fetch", daemon=True)
        self.thread.start()
        log.info("meridian_fetch %s: writing to %s", VERSION, self.fetcher.html_root)

    def _loop(self):
        self._stop.wait(15)  # let weewx finish starting up
        while not self._stop.is_set():
            self.fetcher.run_due()
            self._stop.wait(60)

    def shutDown(self):
        if hasattr(self, "_stop"):
            self._stop.set()


def main():
    import configobj
    ap = argparse.ArgumentParser(description="Fetch external data for the Meridian weewx skin")
    ap.add_argument("--config", default="/etc/weewx/weewx.conf", help="path to weewx.conf")
    ap.add_argument("--once", action="store_true", help="fetch everything once and exit")
    ap.add_argument("--job", action="append", choices=["forecast", "airquality", "quake"],
                    help="only run this job (repeatable)")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    cfg = configobj.ConfigObj(args.config, encoding="utf-8", file_error=True)
    # Resolve WEEWX_ROOT the way weewxd does: relative to the config file's directory.
    config_dir = os.path.dirname(os.path.abspath(args.config))
    cfg["WEEWX_ROOT"] = os.path.abspath(os.path.join(config_dir, cfg.get("WEEWX_ROOT", "")))
    f = Fetcher(cfg)
    log.info("writing to %s", f.html_root)
    if args.once or args.job:
        f.run_due(force=True, only=args.job)
        return
    while True:
        f.run_due()
        time.sleep(60)


if __name__ == "__main__":
    main()
