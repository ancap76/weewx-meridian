# Changelog

## 1.0.0 — 2026-12-02

First release.

- Instrument-panel dashboard. Current conditions with a temperature sparkline since midnight
  and a weather icon; a 5-day forecast with a next-three-hours summary.
- Wind · pressure · water: wind compass, barometer and humidity arc gauges, rain with 7-day bars.
- Sun · sky · energy: solar radiation gauge with sunshine hours, UV with EPA scale, sun arc,
  moon phase, solar power flow, and an Earth day/night map.
- Air · ground · events: air quality against WHO guidelines, pollen risk, plant & soil
  (VPD, ET), lightning, latest earthquake, radar.
- Every number is unit-aware: switch °F/°C, mph/km/h, inHg/hPa, in/mm in the page.
- Tiles refresh in place without reloading; drag tiles (or use arrow keys) to rearrange them
  within a section. Layout and units are saved per browser.
- Works with JavaScript off.
- `meridian_fetch` service: Open-Meteo forecast and air quality, USGS earthquakes,
  optional Google Pollen API.
