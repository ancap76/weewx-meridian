# weewx-meridian

![Meridian dashboard](docs/screenshot.png)

*Meridian at 1440 px wide, shown with simulated station data.*

**Meridian** is an instrument-panel dashboard skin for [WeeWX](https://weewx.com) 5.1+. It's a refined dark page of grouped tiles. Each tile has one main instrument (an arc gauge, compass, chart or map) and a short ledger of stats below it.

- **Current conditions:** a large temperature with a weather icon, a temperature sparkline since midnight (hover or tap it to read the time and temperature at any point), and humidity, dew point, cloud base and cloud cover.
- **Forecast:** a plain-language summary of the next three hours, then five days with icons, temperature range bars, chance of rain and wind.
- **Wind · pressure · water:** wind compass, barometer and humidity arc gauges, and rain with a 7-day bar chart.
- **Sun · sky · energy:** solar radiation gauge with hours of sunshine, UV on the EPA scale, sun arc, moon phase, solar power flow, and an Earth day/night map.
- **Air · ground · events:** air quality against WHO guidelines, pollen risk, plant & soil (vapour pressure deficit and evapotranspiration), lightning, the latest earthquake, and radar.

It also:

- Renders on the server, so it works with JavaScript off.
- Refreshes the tiles in place every minute without reloading the page, so the radar keeps playing.
- Lets visitors switch **°F/°C, mph/km/h, inHg/hPa and in/mm**. Every number on the page converts, including those in sentences such as the forecast summary.
- Lets visitors **drag tiles** by their ⠿ handle to rearrange a section, or focus a handle and use the arrow keys. Layout and units are saved per browser, and **Reset layout** in the footer restores the default.
- Shows a green "live" dot that turns amber, labelled *stale*, when the station stops updating.
- Weighs about 175 KB including fonts and the world map, not counting the radar embed.

## Requirements

- WeeWX 5.1 or later with the `wview_extended` schema (the default since WeeWX 4).
- Python `ephem` (PyEphem) for sun elevation, moonrise and moonset, twilight, solstice and equinox, and Earth–Sun and Earth–Moon distances. Without it those stats show "—"; everything else still works.
  - Debian/Ubuntu package install: `sudo apt install python3-ephem`
  - pip install: `pip install ephem` inside the WeeWX virtual environment

## Install

```bash
weectl extension install https://github.com/ancap76/weewx-meridian/archive/refs/heads/main.zip --config /path/to/weewx.conf
sudo systemctl restart weewx     # or restart the container
```

If `weectl` can't find `weewx.conf` (Docker images often keep it in `/data`), add `--config` as shown. If the repo is private, download the zip with your GitHub token first and install from the file.

The installer:

1. copies the skin to `skins/Meridian/`, and `meridian.py` and `meridian_fetch.py` to `bin/user/`
2. adds the report, written to `<HTML_ROOT>/meridian/`:
   ```ini
   [StdReport]
       [[Meridian]]
           skin = Meridian
           HTML_ROOT = meridian
           enable = true
   ```
3. adds the `user.meridian_fetch.MeridianFetch` service to `restful_services`, plus a `[MeridianFetch]` section

The page appears after the next archive interval, usually at `http://<host>/weewx/meridian/`. Uninstall with `weectl extension uninstall meridian`.

Meridian only writes to its own folder, so it runs alongside any other skin (Horizon, DivumWX, Seasons…).

## Configuration

Options are in `skins/Meridian/skin.conf` under `[Extras]`. To keep your settings through upgrades, override them in `weewx.conf` under `[StdReport] [[Meridian]] [[[Extras]]]` instead.

| Option | Default | What it does |
|---|---|---|
| `station_name` | `[Station] location` | Name in the header |
| `place` | empty | Place line before the coordinates, e.g. `Kings Gap · Cumberland County, PA` |
| `refresh_seconds` | `60` | How often the tiles refresh |
| `lightning_sensor` | empty | Label in the Lightning tile header, e.g. `AS3935` |
| `radar_url` | Windy radar | Iframe URL; `{lat}` and `{lon}` are filled in. A RainViewer example is in `skin.conf` |
| `show_radar` | `true` | Set to `false` to remove the radar tile |
| `[[nav]]` | `../` for each | Header links, `Label = URL`. "Now" (this page) is always first |
| `[[external]]` | see `skin.conf` | Optional data files: `name = file, max_age_seconds` |
| `[[gauges]]` | barometer 28.5–31.5 inHg, humidity 0–100 %, radiation 0–1200 W/m² | Arc gauge ranges: `id = min, max, unit` |

Default display units are set in `[Units] [[Groups]]` (US units). Visitors can change them in the page.

### Where the numbers come from

| Tile | Station data | Extra |
|---|---|---|
| Current conditions | outTemp, appTemp, dewpoint, outHumidity, cloudbase | condition, icon and cloud cover from the forecast |
| Wind | windSpeed, windDir, windGust, windrun; 10-min vector average | — |
| Barometer | barometer and its 3-hour trend; air density from pressure, temperature and humidity | word from a classic barometer dial |
| Humidity | outHumidity, dewpoint, inHumidity | comfort from dew point |
| Rain | rain, rainRate; daily totals for 7 days | — |
| Solar radiation | radiation, illuminance | sunshine from `sunshineDur`, or estimated from records at ≥ 120 W/m² (WMO definition) |
| UV | UV; today, month and year max | — |
| Sun, Moon, Earth daylight | almanac (needs `ephem`) | the day/night map is computed from the time; no ephem needed |
| Plant & soil | ET; VPD worked out from temperature and humidity | — |
| Lightning | lightning_strike_count, lightning_distance | — |
| Air quality | o3, no2, so2, co, pm2_5, nh3 if your station has them | otherwise Open-Meteo |
| Pollen, forecast, earthquake | — | `meridian_fetch` |
| Solar power flow | — | `solar.json` (you provide it) |

Any value your station doesn't have shows "—".

## External data (`meridian_fetch`)

The installed `MeridianFetch` service runs in a background thread, so it never delays archive records or reports. It writes into the Meridian `HTML_ROOT`:

| File | Source | Default refresh |
|---|---|---|
| `forecast.json` | [Open-Meteo](https://open-meteo.com) forecast (no key) with the next-three-hours summary | 1 h |
| `airquality.json` | Open-Meteo air quality (no key); pollen from Open-Meteo (Europe only) or Google Pollen API | 1 h |
| `quake.json` | [USGS](https://earthquake.usgs.gov/earthquakes/feed/) M2.5+ past day | 15 min |
| `solar.json` | **you provide it** from your inverter, Home Assistant, etc. | — |

```ini
[MeridianFetch]
    enable = true
    # html_root = /var/www/html/weewx/meridian   # default: the Meridian report's HTML_ROOT
    forecast_interval = 3600
    airquality_interval = 3600
    quake_interval = 900
    quake_mode = latest          # latest | nearest | largest
    quake_min_magnitude = 2.5
    pollen_api_key = ""          # Google Pollen API key (needed for pollen in North America)
```

To test it by hand:

```bash
python3 /etc/weewx/bin/user/meridian_fetch.py --config /etc/weewx/weewx.conf --once
```

### solar.json

`battery_kw` is positive while the battery is charging. `inverter_efficiency` (%) and `today_kwh` are optional. See [`examples/solar.json`](examples/solar.json):

```json
{"generated": 1796154000, "pv_kw": 1.24, "load_kw": 0.82, "battery_pct": 78, "battery_kw": 0.42,
 "grid_kw": 0.0, "today_kwh": 3.1, "inverter_efficiency": 96}
```

The other files in [`examples/`](examples) let you preview every tile before the fetcher has run. Set `generated` to the current time first, or they'll be treated as stale.

## Files

```
skins/Meridian/
  skin.conf            options, units, gauge ranges
  index.html.tmpl      the dashboard (server-rendered, includes the weather icon sprite)
  meridian.css
  meridian.js          refresh in place, unit switching, clock, drag-and-drop
  world.svg            land shapes for the Earth daylight map
  fonts/               IBM Plex Sans + IBM Plex Mono (OFL 1.1), Latin subset
bin/user/
  meridian.py          search-list extension ($m): builds the data model
  meridian_fetch.py    forecast / air quality / earthquake fetcher (service + CLI)
install.py             weectl extension installer
examples/              sample external data files
```

## License

MIT; see [LICENSE](LICENSE). IBM Plex fonts © IBM, under the SIL Open Font License 1.1. Map land shapes from [Natural Earth](https://www.naturalearthdata.com) (public domain) via [world-atlas](https://github.com/topojson/world-atlas).
