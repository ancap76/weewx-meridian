#
#    Copyright (c) 2026 Matt (ancap76)
#
#    See the file LICENSE for your full rights.
#
"""Search-list extension for the Meridian WeeWX skin.

Provides the tag $m: one data model for the whole instrument panel. Every
quantity is carried as {'v': value, 'u': unit} in the skin's display units,
and rendered into the page as

    <span class="q" data-v="47.8" data-u="degree_F">47.8</span>

so meridian.js can convert any number on the page when the visitor switches
units, without a second copy of the page logic in JavaScript.

    [CheetahGenerator]
        search_list_extensions = user.meridian.Meridian
"""

import hashlib
import html
import json
import logging
import math
import os
import platform
import time

import weewx
import weewx.almanac
import weewx.tags
import weewx.units
from weewx.cheetahgenerator import SearchList
from weewx.units import ValueTuple
from weeutil.weeutil import archiveDaySpan, option_as_list, to_bool, to_float, to_int

log = logging.getLogger(__name__)

VERSION = "1.1.0"

AU_KM = 149597870.7

# Units meridian.js can show: decimals and label. Decimals/labels for weewx
# units come from the skin's [Units] sections when present.
UNIT_DEFAULTS = {
    'degree_F': (1, '°F'), 'degree_C': (1, '°C'),
    'mile_per_hour': (1, ' mph'), 'km_per_hour': (1, ' km/h'),
    'meter_per_second': (1, ' m/s'), 'knot': (1, ' kn'),
    'inHg': (2, ' inHg'), 'mbar': (1, ' hPa'), 'hPa': (1, ' hPa'), 'kPa': (2, ' kPa'),
    'mmHg': (1, ' mmHg'),
    'inch': (2, ' in'), 'mm': (1, ' mm'), 'cm': (2, ' cm'),
    'inch_per_hour': (2, ' in/h'), 'mm_per_hour': (1, ' mm/h'), 'cm_per_hour': (2, ' cm/h'),
    'foot': (0, ' ft'), 'meter': (0, ' m'), 'mile': (1, ' mi'), 'km': (1, ' km'),
    'percent': (0, '%'), 'watt_per_meter_squared': (0, ' W/m²'),
    'uv_index': (1, ''), 'lux': (0, ' lux'), 'count': (0, ''),
    'degree_compass': (0, '°'), 'kg_per_meter_cubed': (3, ' kg/m³'),
    'microgram_per_meter_cubed': (1, ' µg/m³'), 'unitless': (2, ''),
    'kilowatt': (2, ' kW'), 'kilowatt_hour': (1, ' kWh'),
}
WEEWX_FORMATTED = {'degree_F', 'degree_C', 'mile_per_hour', 'km_per_hour', 'meter_per_second',
                   'knot', 'inHg', 'mbar', 'hPa', 'kPa', 'mmHg', 'inch', 'mm', 'cm',
                   'inch_per_hour', 'mm_per_hour', 'cm_per_hour', 'foot', 'meter', 'mile', 'km'}
GROUPED_UNITS = {'foot', 'meter', 'mile', 'km', 'lux'}

ORDINALS = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE',
            'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW']

BEAUFORT = [(0.5, 'Calm'), (1.6, 'Light air'), (3.4, 'Light breeze'), (5.5, 'Gentle breeze'),
            (8.0, 'Moderate breeze'), (10.8, 'Fresh breeze'), (13.9, 'Strong breeze'),
            (17.2, 'Near gale'), (20.8, 'Gale'), (24.5, 'Strong gale'), (28.5, 'Storm'),
            (32.7, 'Violent storm'), (float('inf'), 'Hurricane force')]

# Classic aneroid barometer dial words, by sea-level pressure in inHg.
BARO_WORDS = [(29.0, 'Stormy'), (29.5, 'Rain'), (30.0, 'Change'), (30.5, 'Fair'),
              (float('inf'), 'Very dry')]

# Dew point comfort, °F
COMFORT = [(40, 'Dry'), (55, 'Comfortable'), (60, 'Slightly humid'), (65, 'Sticky'),
           (70, 'Uncomfortable'), (float('inf'), 'Oppressive')]

UV_LEVELS = [(3, 'Low', '#7bd389', 'no protection needed'),
             (6, 'Moderate', '#f5c84c', 'seek shade at midday'),
             (8, 'High', '#f2a65a', 'protection essential'),
             (11, 'Very high', '#ef6b4a', 'avoid midday sun'),
             (float('inf'), 'Extreme', '#a675e0', 'stay inside at midday')]

QUAKE_CLASS = [(4, 'minor'), (5, 'light'), (6, 'moderate'), (7, 'strong'), (8, 'major'),
               (float('inf'), 'great')]

WHO_GUIDELINE = {'o3': 100.0, 'no2': 25.0, 'so2': 40.0, 'co': 4000.0,
                 'pm2_5': 15.0, 'pm10_0': 45.0}

AQI_PM25 = [(0.0, 9.0, 0, 50), (9.1, 35.4, 51, 100), (35.5, 55.4, 101, 150),
            (55.5, 125.4, 151, 200), (125.5, 225.4, 201, 300), (225.5, 325.4, 301, 500)]
AQI_PM10 = [(0, 54, 0, 50), (55, 154, 51, 100), (155, 254, 101, 150),
            (255, 354, 151, 200), (355, 424, 201, 300), (425, 604, 301, 500)]
AQI_NAMES = [(50, 'good'), (100, 'moderate'), (150, 'unhealthy for sensitive groups'),
             (200, 'unhealthy'), (300, 'very unhealthy'), (float('inf'), 'hazardous')]

POLLEN_STEPS = {'none': 0, 'very low': 1, 'low': 1, 'moderate': 2, 'high': 3, 'very high': 4}

# WMO weather code -> icon name in the page's SVG sprite
def wmo_icon(code, is_day=True):
    if code is None:
        return None
    if code == 0:
        return 'clear-day' if is_day else 'clear-night'
    if code in (1, 2):
        return 'partly-day' if is_day else 'partly-night'
    if code == 3:
        return 'cloudy'
    if code in (45, 48):
        return 'fog'
    if code in (51, 53, 55):
        return 'drizzle'
    if code in (56, 57, 66, 67):
        return 'sleet'
    if code in (61, 63, 65, 80, 81, 82):
        return 'rain'
    if code in (71, 73, 75, 77, 85, 86):
        return 'snow'
    if code in (95, 96, 99):
        return 'thunder'
    return 'cloudy'


# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------

def clamp(x, lo, hi):
    return max(lo, min(hi, x))


def hm(ts):
    return time.strftime('%H:%M', time.localtime(ts)) if ts else '—'


def hms(ts):
    return time.strftime('%H:%M:%S', time.localtime(ts)) if ts else '—'


def dmon(ts, year=False):
    if not ts:
        return '—'
    t = time.localtime(ts)
    s = '%d %s' % (t.tm_mday, time.strftime('%b', t))
    return s + (' %d' % t.tm_year if year else '')


def duration(seconds, short=False):
    seconds = max(0, int(seconds))
    h, m = divmod(seconds // 60, 60)
    if short:
        return '%dh %02dm' % (h, m) if h else '%dm' % m
    return '%d h %02d m' % (h, m) if h else '%d m' % m


def lookup(table, x):
    for row in table:
        if x < row[0]:
            return row
    return table[-1]


def ordinal(deg):
    return ORDINALS[int((deg % 360) / 22.5 + 0.5) % 16]


def svp_kpa(t_c):
    return 0.6108 * math.exp(17.27 * t_c / (t_c + 237.3))


def epa_aqi(conc, table):
    if conc is None:
        return None
    conc = max(0.0, conc)
    for c_lo, c_hi, a_lo, a_hi in table:
        if conc <= c_hi:
            return round((a_hi - a_lo) / (c_hi - c_lo) * (conc - c_lo) + a_lo)
    return 500


ARC_LEN = 188.5  # 270° of a r=40 circle


def gauge_dash(frac):
    """stroke-dasharray for the 270° arc gauge."""
    return '%.1f 400' % (clamp(frac, 0, 1) * ARC_LEN)


def moon_path(fullness, waxing, cx=50.0, cy=50.0, r=30.0):
    f = clamp(fullness, 0.0, 1.0)
    if f <= 0.005:
        return ''
    if f >= 0.995:
        return 'M%g %g A%g %g 0 1 1 %g %g A%g %g 0 1 1 %g %g Z' % (
            cx, cy - r, r, r, cx, cy + r, r, r, cx, cy - r)
    rx = r * abs(1 - 2 * f)
    limb, term = (1, 0 if f < 0.5 else 1) if waxing else (0, 1 if f < 0.5 else 0)
    return 'M%g %g A%g %g 0 0 %d %g %g A%.2f %g 0 0 %d %g %g Z' % (
        cx, cy - r, r, r, limb, cx, cy + r, rx, r, term, cx, cy - r)


def subsolar(ts):
    """(lat, lon) of the subsolar point, degrees. Low-precision solar
    position; good to a fraction of a degree, plenty for a map."""
    n = ts / 86400.0 - 10957.5  # days since J2000.0
    L = (280.460 + 0.9856474 * n) % 360
    g = math.radians((357.528 + 0.9856003 * n) % 360)
    lam = math.radians(L + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g))
    eps = math.radians(23.439 - 0.0000004 * n)
    dec = math.asin(math.sin(eps) * math.sin(lam))
    ra = math.degrees(math.atan2(math.cos(eps) * math.sin(lam), math.cos(lam)))
    gmst = (280.46061837 + 360.98564736629 * n) % 360
    lon = (ra - gmst + 540) % 360 - 180
    return math.degrees(dec), lon


def night_path(ts):
    """SVG path (equirectangular, 360 x 180) of the night side of the Earth."""
    dec, lon_s = subsolar(ts)
    tdec = math.tan(math.radians(dec)) or 1e-6
    pts = []
    for lon in range(-180, 181, 3):
        lat = math.degrees(math.atan(-math.cos(math.radians(lon - lon_s)) / tdec))
        pts.append('%d %.1f' % (lon + 180, 90 - lat))
    edge = 180 if dec > 0 else 0
    return 'M0 %d L%s L360 %d Z' % (edge, ' L'.join(pts), edge), dec, lon_s


# -----------------------------------------------------------------------------
# Search-list extension
# -----------------------------------------------------------------------------

class Meridian(SearchList):
    """Provides $m to the Meridian templates."""

    def get_extension_list(self, timespan, db_lookup):
        return [{'m': MeridianModel(self.generator, timespan, db_lookup)}]


class MeridianModel:

    def __init__(self, generator, timespan, db_lookup):
        self.generator = generator
        self.db_lookup = db_lookup
        self.ts = timespan.stop
        self.skin = generator.skin_dict
        self.extras = self.skin.get('Extras', {})
        self.conv = generator.converter
        self.fmtr = generator.formatter
        self.stn = generator.stn_info
        self.html_root = os.path.join(generator.config_dict.get('WEEWX_ROOT', ''),
                                      self.skin.get('HTML_ROOT', ''))
        trend_dict = self.skin.get('Units', {}).get('Trend', {'time_delta': 10800,
                                                              'time_grace': 300})
        self.trend_delta = to_int(trend_dict.get('time_delta', 10800))
        self.tb = weewx.tags.TimeBinder(db_lookup, self.ts, formatter=self.fmtr,
                                        converter=self.conv,
                                        week_start=self.stn.week_start,
                                        rain_year_start=self.stn.rain_year_start,
                                        trend=trend_dict, skin_dict=self.skin)
        self.cur = weewx.tags.RecordBinder(db_lookup, self.ts, self.fmtr, self.conv,
                                           record=generator.record).current()
        self.day = self.tb.day()
        self.dbm = db_lookup(None)
        self.units = self._unit_table()
        self.ext = {
            'forecast': self._read_external('forecast', 'forecast.json', 7200),
            'airquality': self._read_external('airquality', 'airquality.json', 7200),
            'quake': self._read_external('quake', 'quake.json', 1800),
            'solar': self._read_external('solar', 'solar.json', 900),
        }
        self.alm = self._make_almanac(self.ts)

        self.header = self._safe(self._header, {})
        self.now = self._safe(self._now, {})
        self.forecast = self._safe(self._forecast, {'days': []})
        self.wind = self._safe(self._wind, {})
        self.baro = self._safe(self._baro, {})
        self.hum = self._safe(self._hum, {})
        self.rain = self._safe(self._rain, {})
        self.solar = self._safe(self._solar, {})
        self.uv = self._safe(self._uv, {})
        self.sun = self._safe(self._sun, {})
        self.moon = self._safe(self._moon, {})
        self.power = self._safe(self._power, {'available': False})
        self.earth = self._safe(self._earth, {})
        self.air = self._safe(self._air, {'gases': [], 'pollen': []})
        self.plant = self._safe(self._plant, {})
        self.lightning = self._safe(self._lightning, {})
        self.quake = self._safe(self._quake, {'available': False})
        self.radar = self._safe(self._radar, {'url': ''})
        self.nav = self._safe(lambda: [{'label': k, 'url': v}
                                       for k, v in self.extras.get('nav', {}).items()], [])
        self.footer = self._safe(self._footer, {})

    # ------------------------------------------------------------- plumbing

    @staticmethod
    def _safe(fn, default):
        try:
            return fn()
        except Exception as e:
            log.error("meridian: %s failed: %s", getattr(fn, '__name__', fn), e, exc_info=True)
            return default

    @staticmethod
    def _q(fn):
        try:
            v = fn()
            if isinstance(v, weewx.tags.AggTypeBinder):
                v = v._do_query()
            return v
        except Exception:
            return None

    def _raw(self, fn):
        v = self._q(fn)
        if v is None:
            return None
        return getattr(v, 'raw', v)

    def _unit_table(self):
        table = {}
        fmt_dict = getattr(self.fmtr, 'unit_format_dict', {}) or {}
        for unit, (dec, label) in UNIT_DEFAULTS.items():
            if unit in WEEWX_FORMATTED:
                f = fmt_dict.get(unit)
                if f and '.' in f and f.rstrip().endswith('f'):
                    try:
                        dec = int(f.split('.')[-1].rstrip('f'))
                    except ValueError:
                        pass
                try:
                    lbl = self.fmtr.get_label_string(unit, plural=True)
                    if lbl:
                        label = lbl
                except Exception:
                    pass
            table[unit] = {'d': dec, 'l': label}
        table['mbar']['l'] = table['hPa']['l']
        return table

    def item(self, value, delta=False):
        """ValueHelper / ValueTuple -> {'v', 'u'} in display units."""
        if value is None:
            return {'v': None, 'u': None}
        vt = value.value_t if isinstance(value, weewx.units.ValueHelper) else value
        if isinstance(vt, weewx.units.UnknownObsType) or vt is None or vt[0] is None:
            return {'v': None, 'u': None}
        if vt[2] is not None:
            target = self.conv.group_unit_dict.get(vt[2], vt[1])
            if target != vt[1]:
                try:
                    vt = weewx.units.convert(vt, target)
                except Exception:
                    pass
        out = {'v': vt[0], 'u': vt[1]}
        if delta:
            out['d'] = 1
        return out

    def disp(self, value, unit, group, delta=False):
        """Raw value in a given unit -> item in display units."""
        if value is None:
            return {'v': None, 'u': None}
        target = self.conv.group_unit_dict.get(group, unit)
        try:
            value = weewx.units.convert(ValueTuple(value, unit, group), target)[0]
        except Exception:
            target = unit
        out = {'v': value, 'u': target}
        if delta:
            out['d'] = 1
        return out

    def _cur(self, obs, unit=None):
        vh = self._q(lambda: getattr(self.cur, obs))
        if vh is None:
            return None
        try:
            if not vh.has_data():
                return None
            return vh.convert(unit).raw if unit else vh.raw
        except Exception:
            return None

    def fmt(self, it, label=False):
        """Format like meridian.js. label: False, True, or 'deg'."""
        if not it or it.get('v') is None:
            return '—'
        u = self.units.get(it.get('u'), {'d': 1, 'l': ''})
        v = it['v']
        dec = it.get('p', u['d'])
        if abs(v) >= 1000 and it.get('u') in GROUPED_UNITS:
            s = '{:,.0f}'.format(v)
        else:
            s = '%.*f' % (dec, v)
        if s.startswith('-') and float(s.replace(',', '')) == 0:
            s = s[1:]
        if it.get('sign') and not s.startswith('-') and float(s.replace(',', '')) != 0:
            s = '+' + s
        s = s.replace('-', '−')
        if label == 'deg':
            return s + ('°' if it.get('u') in ('degree_F', 'degree_C') else u['l'])
        return s + (u['l'] if label else '')

    # ----- HTML helpers used by the template

    @staticmethod
    def e(s):
        return html.escape('' if s is None else str(s), quote=True)

    def q(self, it, label=False):
        """A convertible number: <span class="q" ...>47.8</span>."""
        if not it or it.get('v') is None or not it.get('u'):
            return '<span class="q">%s</span>' % self.fmt(it, label)
        attrs = 'data-v="%r" data-u="%s"' % (round(it['v'], 6), it['u'])
        if label:
            attrs += ' data-l="%s"' % ('deg' if label == 'deg' else '1')
        if it.get('d'):
            attrs += ' data-d="1"'
        if it.get('sign'):
            attrs += ' data-s="1"'
        if it.get('p') is not None:
            attrs += ' data-p="%d"' % it['p']
        return '<span class="q" %s>%s</span>' % (attrs, self.e(self.fmt(it, label)))

    def ul(self, it):
        """A convertible unit label: <span class="qu" data-u="inHg">inHg</span>."""
        if not it or not it.get('u'):
            return ''
        return '<span class="qu" data-u="%s">%s</span>' % (
            it['u'], self.e(self.units.get(it['u'], {'l': ''})['l'].strip()))

    def stat(self, k, v_html):
        return {'k': k, 'h': v_html}

    def asset(self, name):
        try:
            path = os.path.join(self.generator.config_dict.get('WEEWX_ROOT', ''),
                                self.skin.get('SKIN_ROOT', 'skins'), self.skin.get('skin', ''), name)
            with open(path, 'rb') as f:
                tag = hashlib.md5(f.read()).hexdigest()[:10]
        except OSError:
            tag = VERSION
        return '%s?v=%s' % (name, tag)

    @property
    def units_json(self):
        return json.dumps(self.units, ensure_ascii=False).replace('</', '<\\/')

    # ----- data access

    def _read_external(self, key, default_file, default_age):
        conf = self.extras.get('external', {}).get(key)
        fname, max_age = default_file, default_age
        if conf:
            parts = option_as_list(conf)
            fname = parts[0]
            if len(parts) > 1:
                max_age = to_int(parts[1])
        path = fname if os.path.isabs(fname) else os.path.join(self.html_root, fname)
        try:
            with open(path, encoding='utf-8') as f:
                data = json.load(f)
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as e:
            log.warning("meridian: cannot read %s: %s", path, e)
            return None
        gen = to_float(data.get('generated', 0)) or os.path.getmtime(path)
        if time.time() - gen > max_age:
            return None
        return data

    def _make_almanac(self, ts):
        temp_c, press_mbar = 15.0, 1010.0
        try:
            rec = self.dbm.getRecord(self.ts, max_delta=3600)
            if rec and rec.get('outTemp') is not None:
                temp_c = weewx.units.convert(weewx.units.as_value_tuple(rec, 'outTemp'),
                                             'degree_C')[0]
            if rec and rec.get('barometer') is not None:
                press_mbar = weewx.units.convert(weewx.units.as_value_tuple(rec, 'barometer'),
                                                 'mbar')[0]
        except Exception:
            pass
        alt_m = weewx.units.convert(self.stn.altitude_vt, 'meter')[0]
        return weewx.almanac.Almanac(ts, self.stn.latitude_f, self.stn.longitude_f,
                                     altitude=alt_m, temperature=temp_c, pressure=press_mbar,
                                     texts=self.skin.get('Almanac', {}),
                                     formatter=self.fmtr, converter=self.conv)

    def _last_where(self, where, columns='dateTime'):
        try:
            return self.dbm.getSql(
                'SELECT %s FROM %s WHERE %s AND dateTime <= ? ORDER BY dateTime DESC LIMIT 1'
                % (columns, self.dbm.table_name, where), (self.ts,))
        except Exception:
            return None

    def _rows_since(self, start, columns):
        try:
            return list(self.dbm.genSql(
                'SELECT %s FROM %s WHERE dateTime > ? AND dateTime <= ? ORDER BY dateTime'
                % (columns, self.dbm.table_name), (start, self.ts)))
        except Exception:
            return []

    def _db_vt(self, value, obs):
        unit, group = weewx.units.getStandardUnitType(self.dbm.std_unit_system, obs)
        return ValueTuple(value, unit, group)

    def _archive_interval(self):
        try:
            return int(self.dbm.getRecord(self.dbm.lastGoodStamp())['interval']) * 60
        except Exception:
            return 300

    def at(self, it_fn, t_fn):
        """'value · HH:MM' html."""
        it = self.item(self._q(it_fn))
        if it['v'] is None:
            return '—'
        return '%s · %s' % (self.q(it), hm(self._raw(t_fn)))

    # ------------------------------------------------------------ sections

    def _header(self):
        lat, lon = self.stn.latitude_f, self.stn.longitude_f
        coords = '%.2f°%s %.2f°%s' % (abs(lat), 'N' if lat >= 0 else 'S',
                                      abs(lon), 'E' if lon >= 0 else 'W')
        lt = time.localtime(self.ts)
        return {
            'name': self.extras.get('station_name') or self.stn.location,
            'place': self.extras.get('place', ''),
            'coords': coords,
            'altitude': self.item(self.stn.altitude_vt),
            'date': '%s %d %s' % (time.strftime('%a', lt), lt.tm_mday, time.strftime('%b', lt)),
            'time': hms(self.ts),
            'record_ts': int(self.ts),
            'interval': self._archive_interval(),
            'tz_offset': lt.tm_gmtoff,
            'refresh': to_int(self.extras.get('refresh_seconds', 60)),
        }

    def _now(self):
        temp = self.item(self._q(lambda: self.cur.outTemp))
        feels = self.item(self._q(lambda: self.cur.appTemp))
        if feels['v'] is None:
            t_f = self._cur('outTemp', 'degree_F')
            key = 'heatindex' if t_f is not None and t_f >= 80 else 'windchill'
            feels = self.item(self._q(lambda: getattr(self.cur, key)))
        hi = self.item(self._q(lambda: self.day.outTemp.max))
        lo = self.item(self._q(lambda: self.day.outTemp.min))

        # Temperature change over the last hour
        trend = {'v': None, 'u': None}
        rec = None
        try:
            rec = self.dbm.getRecord(self.ts - 3600, max_delta=600)
        except Exception:
            pass
        if rec and rec.get('outTemp') is not None and temp['v'] is not None:
            then = self.item(weewx.units.as_value_tuple(rec, 'outTemp'))
            trend = {'v': temp['v'] - then['v'], 'u': temp['u'], 'd': 1, 'sign': 1}
        arrow = ''
        if trend['v'] is not None:
            arrow = '↗' if trend['v'] > 0.05 else ('↘' if trend['v'] < -0.05 else '→')

        fc = self.ext['forecast'] or {}
        current = fc.get('current') or {}
        cloud = current.get('cloud_cover')
        oktas = None if cloud is None else int(round(cloud / 12.5))
        is_day = current.get('is_day', 1) != 0

        spark = self._temp_spark()
        stats = [
            self.stat('Humidity', self.q(self.item(self._q(lambda: self.cur.outHumidity)), True)),
            self.stat('Dew point', self.q(self.item(self._q(lambda: self.cur.dewpoint)), 'deg')),
            self.stat('Cloud base', self.q(self.item(self._q(lambda: self.cur.cloudbase)), True)),
            self.stat('Cover', '%d oktas' % oktas if oktas is not None else '—'),
        ]
        return {
            'temp': temp, 'feels': feels, 'hi': hi, 'lo': lo,
            'trend': trend, 'arrow': arrow,
            'condition': current.get('condition') or '',
            'icon': wmo_icon(current.get('code'), is_day),
            'updated': hms(self.ts),
            'spark': spark, 'stats': stats,
        }

    def _temp_spark(self):
        start = archiveDaySpan(self.ts).start
        rows = self._rows_since(start, 'dateTime, outTemp')
        pts = [(t, v) for t, v in rows if v is not None]
        span = max(self.ts - start, 1)
        out = {'points': '', 'labels': []}
        if len(pts) < 2:
            return out
        step = max(1, len(pts) // 150)
        pts = pts[::step] + ([pts[-1]] if (len(pts) - 1) % step else [])
        # Convert to display units so the hover read-out matches the rest of the page.
        dbunit, group = weewx.units.getStandardUnitType(self.dbm.std_unit_system, 'outTemp')
        unit = self.conv.group_unit_dict.get(group, dbunit)
        pts = [(t, weewx.units.convert(ValueTuple(v, dbunit, group), unit)[0]) for t, v in pts]
        vals = [v for _, v in pts]
        lo, hi = min(vals), max(vals)
        pad = max((hi - lo) * 0.12, 0.5)
        lo, hi = lo - pad, hi + pad
        out['points'] = ' '.join('%.1f,%.1f' % ((t - start) / span * 400,
                                                60 - (v - lo) / (hi - lo) * 60) for t, v in pts)
        labels = []
        for h in (0, 6, 12, 18):
            x = h * 3600 / span
            if x < 0.86:
                labels.append({'x': round(x * 100, 1), 't': '%02d:00' % h})
        labels.append({'x': 100, 't': 'now', 'end': True})
        out['labels'] = labels
        # Series for the hover read-out: times relative to start, values in display units.
        out['series'] = json.dumps({'u': unit, 's': int(start), 'n': int(span),
                                    'lo': round(lo, 3), 'hi': round(hi, 3),
                                    'p': [[int(t - start), round(v, 2)] for t, v in pts]},
                                   separators=(',', ':'))
        return out

    def _forecast(self):
        fc = self.ext['forecast']
        if not fc:
            return {'available': False, 'days': [], 'summary': ''}
        units = fc.get('units') or {}
        tunit = units.get('temperature', 'degree_C')
        sunit = units.get('speed', 'km_per_hour')
        days = []
        for i, d in enumerate((fc.get('days') or [])[:5]):
            try:
                t = time.strptime(d['date'], '%Y-%m-%d')
                label = 'Today' if i == 0 else time.strftime('%a', t)
            except (KeyError, ValueError):
                label = ''
            wind = dict(self.disp(d.get('wind'), sunit, 'group_speed'), p=0)
            days.append({
                'd': label, 'icon': wmo_icon(d.get('code')), 'cond': d.get('condition', ''),
                'lo': self.disp(d.get('lo'), tunit, 'group_temperature'),
                'hi': self.disp(d.get('hi'), tunit, 'group_temperature'),
                'pop': '%d%%' % d['pop'] if d.get('pop') is not None else '—',
                'wind': wind,
                'wdir': ordinal(d['wind_dir']) if d.get('wind_dir') is not None else '',
            })
        vals = [x[k]['v'] for x in days for k in ('lo', 'hi') if x[k]['v'] is not None]
        lo_all, hi_all = (min(vals), max(vals)) if vals else (0, 1)
        span = (hi_all - lo_all) or 1
        for x in days:
            if x['lo']['v'] is None or x['hi']['v'] is None:
                x['left'] = x['width'] = 0
            else:
                x['left'] = round((x['lo']['v'] - lo_all) / span * 100, 1)
                x['width'] = round(max(3.0, (x['hi']['v'] - x['lo']['v']) / span * 100), 1)
        return {'available': True, 'days': days, 'summary': self._summary(fc, tunit, sunit),
                'issued': hm(fc.get('generated'))}

    def _summary(self, fc, tunit, sunit):
        """'Next three hours: temperature low around 39°F, winds SSE 6 mph gusting
        to 8 mph. Remaining dry through 22:00.' (HTML, with convertible numbers)"""
        parts = []
        n3 = fc.get('next3h') or {}
        temp_now = self._cur('outTemp', tunit)
        if n3.get('tmin') is not None:
            rising = temp_now is not None and n3.get('tmax') is not None and n3['tmax'] > temp_now + 0.3
            val = n3['tmax'] if rising else n3['tmin']
            parts.append('temperature %s around %s' % (
                'high' if rising else 'low',
                self.q(dict(self.disp(val, tunit, 'group_temperature'), p=0), True)))
        if n3.get('wind') is not None:
            w = dict(self.disp(n3['wind'], sunit, 'group_speed'), p=0)
            s = 'winds %s %s' % (ordinal(n3['wind_dir']) if n3.get('wind_dir') is not None else '',
                                 self.q(w, True))
            if n3.get('gust') is not None and n3['gust'] > n3['wind'] * 1.3:
                g = dict(self.disp(n3['gust'], sunit, 'group_speed'), p=0)
                s += ' gusting to %s' % self.q(g, True)
            parts.append(s)
        text = ''
        if parts:
            text = 'Next three hours: ' + ', '.join(parts) + '.'
        o = fc.get('outlook') or ''
        if o.startswith('dry until'):
            o = 'Remaining dry through %s.' % o[-5:]
        elif o == 'dry next 24 h':
            o = 'Dry for the next 24 hours.'
        elif o:
            o = o[0].upper() + o[1:] + '.'
        return (text + ' ' + self.e(o)).strip()

    def _wind(self):
        speed = self.item(self._q(lambda: self.cur.windSpeed))
        gust = self.item(self._q(lambda: self.cur.windGust))
        wdir = self._raw(lambda: self.cur.windDir)
        ms = self._cur('windSpeed', 'meter_per_second')
        bft = None
        if ms is not None:
            bft = next(i for i, (lim, _) in enumerate(BEAUFORT) if ms < lim)
        span10 = self.tb.span(time_delta=600)
        avg = self.item(self._q(lambda: span10.windSpeed.avg))
        vdir = self._raw(lambda: span10.wind.vecdir)
        stats = [
            self.stat('Max gust', self.at(lambda: self.day.windGust.max,
                                          lambda: self.day.windGust.maxtime)),
            self.stat('Beaufort', '%d · %s' % (bft, BEAUFORT[bft][1]) if bft is not None else '—'),
            self.stat('Wind run', self.q(self.item(self._q(lambda: self.day.windrun.sum)), True)),
            self.stat('10 min avg', (self.q(avg, True) + (' ' + ordinal(vdir) if vdir is not None else ''))
                      if avg['v'] is not None else '—'),
        ]
        return {'speed': speed, 'gust': gust, 'dir': None if wdir is None else round(wdir),
                'ordinal': ordinal(wdir) if wdir is not None else 'calm', 'stats': stats}

    def _scale(self, key, default):
        conf = self.extras.get('gauges', {}).get(key)
        lo, hi, unit = default
        if conf:
            p = option_as_list(conf)
            try:
                lo, hi = float(p[0]), float(p[1])
                unit = p[2] if len(p) > 2 else unit
            except (ValueError, IndexError):
                pass
        return lo, hi, unit

    def _frac(self, vh_or_raw, key, default, group=None):
        lo, hi, unit = self._scale(key, default)
        if vh_or_raw is None:
            return 0
        if isinstance(vh_or_raw, weewx.units.ValueHelper):
            try:
                v = vh_or_raw.convert(unit).raw
            except Exception:
                return 0
        else:
            v = vh_or_raw
        if v is None:
            return 0
        return clamp((v - lo) / (hi - lo), 0, 1)

    def _baro(self):
        vh = self._q(lambda: self.cur.barometer)
        val = self.item(vh)
        inhg = self._cur('barometer', 'inHg')
        word = lookup(BARO_WORDS, inhg)[1] if inhg is not None else '—'
        trend = self._q(lambda: self.tb.trend().barometer)
        tr = {'v': None, 'u': None}
        tword, arrow = 'steady', '→'
        if trend is not None and trend.has_data():
            tr = self.item(trend)
            tr['sign'] = 1
            hpa = trend.convert('mbar').raw
            if hpa >= 0.5:
                tword, arrow = 'rising', '↗'
            elif hpa <= -0.5:
                tword, arrow = 'falling', '↘'
        rho = None
        t_c, p_hpa, rh = (self._cur('outTemp', 'degree_C'), self._cur('pressure', 'mbar'),
                          self._cur('outHumidity', 'percent'))
        if t_c is not None and p_hpa is not None:
            pv = svp_kpa(t_c) * 1000 * ((rh or 0) / 100.0)
            tk = t_c + 273.15
            rho = (p_hpa * 100 - pv) / (287.058 * tk) + pv / (461.495 * tk)
        stats = [
            self.stat('Max', self.at(lambda: self.day.barometer.max, lambda: self.day.barometer.maxtime)),
            self.stat('Min', self.at(lambda: self.day.barometer.min, lambda: self.day.barometer.mintime)),
            self.stat('Air density', '%.3f kg/m³' % rho if rho else '—'),
            self.stat('Station alt', self.q(self.item(self.stn.altitude_vt), True)),
        ]
        return {'value': val, 'dash': gauge_dash(self._frac(vh, 'barometer', (28.5, 31.5, 'inHg'))),
                'word': word, 'trend': tr, 'trend_word': tword, 'arrow': arrow,
                'hours': '%g h' % (self.trend_delta / 3600.0), 'stats': stats}

    def _hum(self):
        vh = self._q(lambda: self.cur.outHumidity)
        dp_f = self._cur('dewpoint', 'degree_F')
        stats = [
            self.stat('Max', self.at(lambda: self.day.outHumidity.max, lambda: self.day.outHumidity.maxtime)),
            self.stat('Min', self.at(lambda: self.day.outHumidity.min, lambda: self.day.outHumidity.mintime)),
            self.stat('Comfort', lookup(COMFORT, dp_f)[1] if dp_f is not None else '—'),
            self.stat('Inside', self.q(self.item(self._q(lambda: self.cur.inHumidity)), True)),
        ]
        return {'value': self.item(vh), 'dash': gauge_dash(self._frac(vh, 'outHumidity', (0, 100, 'percent'))),
                'dewpoint': self.item(self._q(lambda: self.cur.dewpoint)), 'stats': stats}

    def _rain(self):
        today = self.item(self._q(lambda: self.day.rain.sum))
        rate = self.item(self._q(lambda: self.cur.rainRate))
        bars = []
        for i in range(6, -1, -1):
            d = self.tb.day(days_ago=i)
            it = self.item(self._q(lambda: d.rain.sum))
            bars.append({'it': it, 'label': 'today' if i == 0 else '%d d ago' % i})
        top = max([b['it']['v'] or 0 for b in bars] + [0])
        for b in bars:
            b['h'] = round((b['it']['v'] or 0) / top * 100, 1) if top > 0 else 0
        last = self._last_where('rain > 0')
        if last:
            d = weewx.tags.TimeBinder(self.db_lookup, last[0], formatter=self.fmtr,
                                      converter=self.conv).day()
            event = '%s · %s' % (self.q(self.item(self._q(lambda: d.rain.sum))), dmon(last[0]))
        else:
            event = 'none recorded'
        last24 = self.tb.span(hour_delta=24)
        stats = [
            self.stat('Last 24 h', self.q(self.item(self._q(lambda: last24.rain.sum)))),
            self.stat('Month', self.q(self.item(self._q(lambda: self.tb.month().rain.sum)))),
            self.stat('Year', self.q(self.item(self._q(lambda: self.tb.year().rain.sum)))),
            self.stat('Last event', event),
        ]
        return {'today': today, 'rate': rate, 'bars': bars, 'stats': stats}

    def _sunshine(self):
        """Sunshine duration today: sunshineDur if the station has it, otherwise
        the WMO definition applied to archive records (radiation >= 120 W/m²)."""
        dur = self._q(lambda: self.day.sunshineDur.sum)
        if dur is not None and dur.has_data():
            return duration(dur.convert('second').raw, short=True), 'sunshine today'
        start = archiveDaySpan(self.ts).start
        rows = self._rows_since(start, 'radiation, interval')
        if not rows or all(r[0] is None for r in rows):
            return '—', 'sunshine today'
        secs = sum((r[1] or 5) * 60 for r in rows if r[0] is not None and r[0] >= 120)
        return duration(secs, short=True), 'sunshine today (est.)'

    def _solar(self):
        vh = self._q(lambda: self.cur.radiation)
        lo, hi, _ = self._scale('radiation', (0, 1200, 'watt_per_meter_squared'))
        lux = self.item(self._q(lambda: self.cur.illuminance))
        if lux['v'] is not None:
            lux['u'] = 'lux'
            lux_html = self.q(lux, True)
        else:
            wm2 = self._cur('radiation', 'watt_per_meter_squared')
            lux_html = (self.q({'v': wm2 * 126.7, 'u': 'lux'}, True) + ' est.') if wm2 is not None else '—'
        sun_v, sun_k = self._sunshine()
        yday = self.tb.day(days_ago=1)
        stats = [
            self.stat('Max today', self.at(lambda: self.day.radiation.max, lambda: self.day.radiation.maxtime)),
            self.stat('Illuminance', lux_html),
            self.stat('Yesterday max', self.q(self.item(self._q(lambda: yday.radiation.max)))),
        ]
        return {'value': self.item(vh), 'scale_max': int(hi),
                'dash': gauge_dash(self._frac(vh, 'radiation', (0, 1200, 'watt_per_meter_squared'))),
                'sunshine': sun_v, 'sunshine_k': sun_k, 'stats': stats}

    def _uv(self):
        uv = self._cur('UV')
        lvl = lookup(UV_LEVELS, uv) if uv is not None else None
        stats = [
            self.stat('Max today', self.at(lambda: self.day.UV.max, lambda: self.day.UV.maxtime)),
            self.stat('Month max', self.q(self.item(self._q(lambda: self.tb.month().UV.max)))),
            self.stat('Year max', self.q(self.item(self._q(lambda: self.tb.year().UV.max)))),
        ]
        return {
            'value': '%.0f' % uv if uv is not None else '—',
            'level': lvl[1] if lvl else '', 'color': lvl[2] if lvl else '#8a97a5',
            'advice': lvl[3] if lvl else 'no UV sensor',
            'pct': round(clamp((uv or 0) / 12.0, 0, 1) * 100, 1), 'has': uv is not None,
            'stats': stats,
        }

    def _sun(self):
        a = self.alm
        rise, sset = self._raw(lambda: a.sunrise), self._raw(lambda: a.sunset)
        now = self.ts
        f = None
        if rise and sset and rise <= now <= sset:
            f = (now - rise) / float(sset - rise)
            head = '%s to sunset' % duration(sset - now)
        elif a.hasExtras:
            nxt = self._raw(lambda: a.sun.next_rising)
            head = '%s to sunrise' % duration(nxt - now) if nxt else ''
        else:
            head = ''
        geo = {'x': None, 'y': None, 'dash': '0 400'}
        if f is not None:
            geo = {'x': round(50 - 44 * math.cos(math.pi * f), 2),
                   'y': round(52 - 44 * math.sin(math.pi * f), 2),
                   'dash': '%.1f 400' % (f * 138.2)}
        length = (sset - rise) if rise and sset else None
        stats = []
        if a.hasExtras:
            alt, az = self._raw(lambda: a.sun.alt), self._raw(lambda: a.sun.az)
            stats.append(self.stat('Elevation / azimuth', '%.1f° / %.1f°' % (alt, az)))
            y = self._make_almanac(self.ts - 86400)
            yl = (self._raw(lambda: y.sunset) or 0) - (self._raw(lambda: y.sunrise) or 0)
            if length and yl:
                d = int(round(length - yl))
                sign = '+' if d > 0 else ('−' if d < 0 else '±')
                m, s = divmod(abs(d), 60)
                stats.append(self.stat('Day length change', '%s%d m %02d s' % (sign, m, s)))
            sol = self._raw(lambda: a.next_solstice)
            if sol:
                month = time.localtime(sol).tm_mon
                name = ('Winter' if month == 12 else 'Summer') if self.stn.latitude_f >= 0 else \
                       ('Summer' if month == 12 else 'Winter')
                stats.append(self.stat('%s solstice' % name, '%s %s' % (dmon(sol), hm(sol))))
        return dict(geo, head=head, rise=hm(rise), set=hm(sset),
                    length=duration(length, short=True) if length else '—', stats=stats)

    def _moon(self):
        a = self.alm
        fullness = self._q(lambda: a.moon_fullness)
        nfull, nnew = self._raw(lambda: a.next_full_moon), self._raw(lambda: a.next_new_moon)
        waxing = bool(nfull and nnew and nfull < nnew)
        phase = self._q(lambda: a.moon_phase) or ''
        short = {'First quarter': 'First qtr', 'Last quarter': 'Last qtr',
                 'Waxing crescent': 'Waxing cres.', 'Waning crescent': 'Waning cres.',
                 'Waxing gibbous': 'Waxing gib.', 'Waning gibbous': 'Waning gib.'}
        phase = phase[:1].upper() + phase[1:]
        stats = []
        if a.hasExtras:
            stats.append(self.stat('Rise / set', '%s / %s' % (
                hm(self._raw(lambda: a.moon.rise)), hm(self._raw(lambda: a.moon.set)))))
        stats += [self.stat('Next new', dmon(nnew)), self.stat('Next full', dmon(nfull))]
        return {'phase': short.get(phase, phase), 'phase_long': phase, 'fullness': fullness,
                'waxing': 'waxing' if waxing else 'waning',
                'path': moon_path((fullness or 0) / 100.0, waxing), 'stats': stats}

    def _power(self):
        s = self.ext['solar']
        if not s:
            return {'available': False}
        kw = lambda k: {'v': s.get(k), 'u': 'kilowatt'} if s.get(k) is not None else {'v': None, 'u': None}
        bkw = s.get('battery_kw')
        pv = s.get('pv_kw') or 0
        return {
            'available': True,
            'pv': kw('pv_kw'), 'load': kw('load_kw'), 'grid': kw('grid_kw'),
            'battery_pct': s.get('battery_pct'),
            'battery': {'v': bkw, 'u': 'kilowatt', 'sign': 1} if bkw is not None else {'v': None, 'u': None},
            'charging': bkw is not None and bkw > 0,
            'eff': s.get('inverter_efficiency'),
            'today': {'v': s.get('today_kwh'), 'u': 'kilowatt_hour'} if s.get('today_kwh') is not None else None,
            'status': 'generating' if pv > 0.02 else 'idle',
        }

    def _earth(self):
        path, dec, lon_s = night_path(self.ts)
        a = self.alm
        stats = []
        if a.hasExtras:
            stats.append(self.stat('Sun distance', '{:,.0f} km'.format(self._raw(lambda: a.sun.earth_distance) * AU_KM)))
            stats.append(self.stat('Solar declination', ('%.2f°' % self._raw(lambda: a.sun.dec)).replace('-', '−')))
            tw = a(horizon=-6).sun(use_center=1)
            stats.append(self.stat('Civil twilight', '%s – %s' % (hm(self._raw(lambda: tw.rise)),
                                                                 hm(self._raw(lambda: tw.set)))))
            eq = self._raw(lambda: a.next_equinox)
            stats.append(self.stat('Next equinox', dmon(eq, year=True)))
            stats.append(self.stat('Moon distance', '{:,.0f} km'.format(self._raw(lambda: a.moon.earth_distance) * AU_KM)))
        return {
            'night': path,
            'sun_x': round(lon_s + 180, 1), 'sun_y': round(90 - dec, 1),
            'stn_x': round(self.stn.longitude_f + 180, 1), 'stn_y': round(90 - self.stn.latitude_f, 1),
            'stats': stats,
        }

    def _air(self):
        aq = self.ext['airquality'] or {}
        model = aq.get('current') or {}

        def val(obs):
            v = self._cur(obs)
            if v is not None:
                return v, 'station'
            if model.get(obs) is not None:
                return float(model[obs]), 'model'
            return None, None

        gases = []
        for key, label in (('o3', 'O₃'), ('no2', 'NO₂'), ('so2', 'SO₂'), ('co', 'CO'),
                           ('pm2_5', 'PM2.5'), ('nh3', 'NH₃')):
            v, _ = val(key)
            g = WHO_GUIDELINE.get(key)
            gases.append({'k': label, 'v': '%.1f' % v if v is not None and v < 100 else
                          ('%.0f' % v if v is not None else '—'),
                          'u': 'µg/m³' if v is not None else '',
                          'pct': round(clamp(v / g, 0, 1) * 100, 1) if (v is not None and g) else 0,
                          'over': bool(v is not None and g and v > g)})
        aod = model.get('aod')
        gases.append({'k': 'AOD', 'v': '%.2f' % aod if aod is not None else '—', 'u': '',
                      'pct': round(clamp(aod / 0.5, 0, 1) * 100, 1) if aod is not None else 0,
                      'over': False})

        pm25 = self._cur('pm2_5', 'microgram_per_meter_cubed')
        pm10 = self._cur('pm10_0', 'microgram_per_meter_cubed')
        if pm25 is not None or pm10 is not None:
            aqi = max(x for x in (epa_aqi(pm25, AQI_PM25), epa_aqi(pm10, AQI_PM10)) if x is not None)
            badge = 'AQI %d · %s' % (aqi, lookup(AQI_NAMES, aqi - 0.5)[1])
        elif model.get('us_aqi') is not None:
            aqi = int(model['us_aqi'])
            badge = 'AQI %d · %s · model' % (aqi, lookup(AQI_NAMES, aqi - 0.5)[1])
        else:
            badge = 'AQI · no particle sensor'

        pollen = []
        for key, label in (('grass', 'Grass'), ('tree', 'Tree'), ('weed', 'Weed')):
            p = (aq.get('pollen') or {}).get(key) or {}
            level = p.get('level')
            n = POLLEN_STEPS.get((level or '').lower(), 0)
            pollen.append({'k': label, 'v': level or '—', 'n': n})
        return {'gases': gases, 'badge': badge, 'pollen': pollen,
                'pollen_note': '' if aq.get('pollen') else 'no pollen data'}

    def _plant(self):
        t_c, rh = self._cur('outTemp', 'degree_C'), self._cur('outHumidity', 'percent')
        vpd = svp_kpa(t_c) * (1 - rh / 100.0) if t_c is not None and rh is not None else None
        # VPD range today from archive records
        start = archiveDaySpan(self.ts).start
        rows = self._rows_since(start, 'outTemp, outHumidity')
        tunit, _ = weewx.units.getStandardUnitType(self.dbm.std_unit_system, 'outTemp')
        vals = []
        for t, h in rows:
            if t is None or h is None:
                continue
            tc = weewx.units.convert(ValueTuple(t, tunit, 'group_temperature'), 'degree_C')[0]
            vals.append(svp_kpa(tc) * (1 - h / 100.0))
        hour = self.tb.span(hour_delta=1)
        stats = [
            self.stat('VPD day range', '%.2f – %.2f' % (min(vals), max(vals)) if vals else '—'),
            self.stat('ET last hour', self.q(self.item(self._q(lambda: hour.ET.sum)), True)),
            self.stat('ET month', self.q(self.item(self._q(lambda: self.tb.month().ET.sum)), True)),
            self.stat('ET year', self.q(self.item(self._q(lambda: self.tb.year().ET.sum)), True)),
        ]
        return {'vpd': '%.2f' % vpd if vpd is not None else '—',
                'et': self.item(self._q(lambda: self.day.ET.sum)), 'stats': stats}

    def _lightning(self):
        count = self._raw(lambda: self.day.lightning_strike_count.sum)
        year = self._raw(lambda: self.tb.year().lightning_strike_count.sum)
        last = self._last_where('lightning_strike_count > 0', 'dateTime, lightning_distance')
        has = count is not None
        if not has:
            status = 'no lightning sensor'
        elif count:
            status = 'strikes today'
        else:
            status = 'strikes today · all clear'
        stats = [
            self.stat('This year', '%d' % year if year is not None else '—'),
            self.stat('Last detected', dmon(last[0], year=True) if last else '—'),
            self.stat('Last distance', self.q(self.item(self._db_vt(last[1], 'lightning_distance')), True)
                      if last and last[1] is not None else '—'),
        ]
        return {'count': '%d' % count if has else '—', 'status': status,
                'sensor': self.extras.get('lightning_sensor', ''), 'stats': stats}

    def _quake(self):
        q = (self.ext['quake'] or {}).get('quake')
        if not q:
            return {'available': False}
        mag = q.get('mag') or 0
        cls = lookup(QUAKE_CLASS, mag)[1]
        dist = self.disp(q.get('distance_km'), 'km', 'group_distance')
        depth = self.disp(q.get('depth_km'), 'km', 'group_distance')
        when = q.get('time')
        stats = [
            self.stat('Location', self.e(q.get('place', ''))),
            self.stat('Distance', self.q(dist, True)),
            self.stat('Depth · time', '%s · %s UTC' % (self.q(depth, True),
                                                       time.strftime('%H:%M', time.gmtime(when)) if when else '—')),
        ]
        mode = self.generator.config_dict.get('MeridianFetch', {}).get('quake_mode', 'latest')
        return {'available': True, 'mag': '%.1f' % mag, 'class': cls, 'mode': mode,
                'url': q.get('url', ''), 'stats': stats}

    def _radar(self):
        url = self.extras.get('radar_url',
                              'https://embed.windy.com/embed.html?type=map&location=coordinates'
                              '&metricRain=default&metricTemp=default&metricWind=default'
                              '&zoom=7&overlay=radar&product=radar&level=surface'
                              '&lat={lat}&lon={lon}')
        if not url or not to_bool(self.extras.get('show_radar', True)):
            return {'url': ''}
        return {'url': url.replace('{lat}', '%.3f' % self.stn.latitude_f)
                          .replace('{lon}', '%.3f' % self.stn.longitude_f)}

    def _footer(self):
        def up(secs):
            d, rem = divmod(int(secs), 86400)
            h, rem = divmod(rem, 3600)
            return '%dd %02dh %02dm' % (d, h, rem // 60)
        station = up(time.time() - weewx.launchtime_ts) if getattr(weewx, 'launchtime_ts', None) else '—'
        server = '—'
        try:
            with open('/proc/uptime') as f:
                server = up(float(f.read().split()[0]))
        except (OSError, ValueError):
            pass
        try:
            osname = platform.freedesktop_os_release().get('PRETTY_NAME', platform.system())
        except (OSError, AttributeError):
            osname = platform.system()
        osname = osname.replace('GNU/Linux ', '').split(' (')[0]
        return {'station_up': station, 'server_up': server, 'weewx': weewx.__version__,
                'python': platform.python_version(), 'os': osname, 'version': VERSION}
