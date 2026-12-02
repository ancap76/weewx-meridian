/* Meridian skin for weewx — live behaviour.
 *
 *  - Refresh: re-fetches this page every refresh_seconds and swaps each tile's
 *    contents in place (the server renders everything; no duplicated logic here).
 *  - Units: every number is <span class="q" data-v data-u>; switching °F/°C,
 *    mph/km/h, inHg/hPa or in/mm converts them all. Saved per browser.
 *  - Clock with station time, and a stale indicator when the station stops updating.
 *  - Drag tiles (or use arrow keys on a tile's handle) to rearrange each section.
 *  - Hover (or touch, or arrow keys) the temperature line to read time and temperature.
 * No dependencies.
 */
(function () {
  "use strict";

  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  var UNITS = {};
  try { UNITS = JSON.parse($("#m-units").textContent); } catch (e) { /* defaults */ }

  // ---------------------------------------------------------------- units

  var FACTORS = {
    speed: { meter_per_second: 1, mile_per_hour: 0.44704, km_per_hour: 1 / 3.6, knot: 0.514444 },
    press: { mbar: 1, hPa: 1, inHg: 33.8639, mmHg: 1.33322 },
    rain: { mm: 1, cm: 10, inch: 25.4 },
    rate: { mm_per_hour: 1, cm_per_hour: 10, inch_per_hour: 25.4 },
    alt: { meter: 1, foot: 0.3048 },
    dist: { km: 1, mile: 1.609344 }
  };
  var FAMILY = { degree_F: "temp", degree_C: "temp" };
  Object.keys(FACTORS).forEach(function (fam) {
    Object.keys(FACTORS[fam]).forEach(function (u) { FAMILY[u] = fam; });
  });
  var GROUPED = { foot: 1, meter: 1, mile: 1, km: 1, lux: 1 };
  var PREF_KEY = "meridian.units", LAYOUT_KEY = "meridian.layout";

  var prefs = {};
  try { prefs = JSON.parse(localStorage.getItem(PREF_KEY)) || {}; } catch (e) { prefs = {}; }

  function target(u) {
    switch (FAMILY[u]) {
      case "temp": return prefs.temp || u;
      case "speed": return prefs.wind || u;
      case "dist": return prefs.wind ? (prefs.wind === "km_per_hour" ? "km" : "mile") : u;
      case "press": return prefs.pressure || u;
      case "rain": return prefs.rain || u;
      case "rate": return prefs.rain ? (prefs.rain === "mm" ? "mm_per_hour" : "inch_per_hour") : u;
      case "alt": return prefs.rain ? (prefs.rain === "mm" ? "meter" : "foot") : u;
      default: return u;
    }
  }

  function convert(v, from, to, delta) {
    if (from === to || FAMILY[from] !== FAMILY[to]) return v;
    var fam = FAMILY[from];
    if (fam === "temp") {
      if (delta) return from === "degree_F" ? v * 5 / 9 : v * 9 / 5;
      return from === "degree_F" ? (v - 32) * 5 / 9 : v * 9 / 5 + 32;
    }
    return v * FACTORS[fam][from] / FACTORS[fam][to];
  }

  function format(v, u, label, sign, prec) {
    var spec = UNITS[u] || { d: 1, l: "" };
    var dec = prec === null || prec === undefined ? spec.d : prec;
    var s = Math.abs(v) >= 1000 && GROUPED[u] ? Math.round(v).toLocaleString("en-US") : v.toFixed(dec);
    if (/^-0(\.0+)?$/.test(s)) s = s.slice(1);
    if (sign && s.charAt(0) !== "-" && parseFloat(s.replace(/,/g, "")) !== 0) s = "+" + s;
    s = s.replace("-", "−");
    if (label === "deg") return s + (FAMILY[u] === "temp" ? "°" : spec.l);
    return label ? s + spec.l : s;
  }

  function applyUnits(root) {
    $$(".q[data-u]", root).forEach(function (el) {
      var u = el.getAttribute("data-u"), to = target(u);
      var v = convert(parseFloat(el.getAttribute("data-v")), u, to, el.hasAttribute("data-d"));
      var p = el.getAttribute("data-p");
      var txt = format(v, to, el.getAttribute("data-l"), el.hasAttribute("data-s"), p === null ? null : +p);
      if (el.textContent !== txt) el.textContent = txt;
    });
    $$(".qu[data-u]", root).forEach(function (el) {
      var to = target(el.getAttribute("data-u"));
      el.textContent = ((UNITS[to] || { l: "" }).l || "").trim();
    });
    syncButtons();
  }

  function defaultUnit(sys) {
    var pick = function (fam) {
      var el = $$(".q[data-u]").filter(function (e) { return FAMILY[e.getAttribute("data-u")] === fam; })[0];
      return el && el.getAttribute("data-u");
    };
    return { temp: pick("temp"), wind: pick("speed"), pressure: pick("press"), rain: pick("rain") }[sys];
  }

  function syncButtons() {
    $$(".seg[data-sys]").forEach(function (seg) {
      seg.hidden = false;
      var sys = seg.getAttribute("data-sys");
      var active = prefs[sys] || defaultUnit(sys);
      if (active === "hPa") active = "mbar";
      $$("button", seg).forEach(function (b) {
        b.setAttribute("aria-pressed", b.getAttribute("data-val") === active ? "true" : "false");
      });
    });
    var units = $('[data-f="units"]');
    if (units) units.hidden = false;
  }

  document.addEventListener("click", function (e) {
    var b = e.target.closest(".seg[data-sys] button[data-val]");
    if (!b) return;
    prefs[b.parentNode.getAttribute("data-sys")] = b.getAttribute("data-val");
    try { localStorage.setItem(PREF_KEY, JSON.stringify(prefs)); } catch (err) { /* private mode */ }
    applyUnits(document);
  });

  // ---------------------------------------------------------------- clock

  var DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  function pad(n) { return (n < 10 ? "0" : "") + n; }

  function tick() {
    var b = document.body;
    var tz = +b.getAttribute("data-tz") || 0;
    var now = Date.now() / 1000;
    var d = new Date((now + tz) * 1000);
    var clock = $('[data-f="clock"]');
    if (clock) {
      clock.textContent = DAYS[d.getUTCDay()] + " " + d.getUTCDate() + " " + MONTHS[d.getUTCMonth()] +
        " · " + pad(d.getUTCHours()) + ":" + pad(d.getUTCMinutes()) + ":" + pad(d.getUTCSeconds());
    }
    var age = now - (+b.getAttribute("data-record") || now);
    var stale = age > 3 * (+b.getAttribute("data-interval") || 300);
    var live = $('[data-f="live"]');
    if (live) {
      live.classList.toggle("stale", stale);
      live.title = "last station record " + Math.round(age / 60) + " min ago";
    }
  }

  // ---------------------------------------------------------------- refresh

  function refresh() {
    fetch(location.pathname + "?_=" + Date.now(), { cache: "no-store" })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
      .then(function (text) {
        var doc = new DOMParser().parseFromString(text, "text/html");
        ["data-record", "data-interval", "data-tz", "data-refresh"].forEach(function (a) {
          document.body.setAttribute(a, doc.body.getAttribute(a));
        });
        document.title = doc.title;
        $$("[data-tile]", doc).forEach(function (fresh) {
          var id = fresh.getAttribute("data-tile");
          var cur = $('[data-tile="' + id + '"]');
          if (!cur || cur.classList.contains("is-placeholder")) return;
          if (id === "radar") return; // keep the live iframe
          if (cur.innerHTML !== fresh.innerHTML) cur.innerHTML = fresh.innerHTML;
        });
        applyUnits(document);
        tick();
      })
      .catch(function () { /* keep the current page; the stale dot will show */ })
      .then(schedule);
  }
  function schedule() {
    var every = Math.max(15, +document.body.getAttribute("data-refresh") || 60);
    setTimeout(refresh, every * 1000);
  }

  // ---------------------------------------------------------------- layout

  var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var animating = new Set();

  function grids() { return $$("[data-grid]"); }
  function tilesOf(g) { return $$(":scope > [data-tile]", g); }

  function saveLayout() {
    var out = {};
    grids().forEach(function (g) {
      out[g.getAttribute("data-grid")] = tilesOf(g).map(function (t) { return t.getAttribute("data-tile"); });
    });
    try { localStorage.setItem(LAYOUT_KEY, JSON.stringify(out)); } catch (e) { /* ignore */ }
    $('[data-f="reset-layout"]').hidden = false;
  }

  function restoreLayout() {
    var saved;
    try { saved = JSON.parse(localStorage.getItem(LAYOUT_KEY)); } catch (e) { saved = null; }
    if (!saved) return;
    grids().forEach(function (g) {
      (saved[g.getAttribute("data-grid")] || []).forEach(function (id) {
        var t = $(':scope > [data-tile="' + id + '"]', g);
        if (t) g.appendChild(t);
      });
    });
    $('[data-f="reset-layout"]').hidden = false;
  }

  function withFlip(mutate, skip) {
    if (reduceMotion) { mutate(); return; }
    var before = new Map();
    $$("[data-tile]").forEach(function (t) { if (t !== skip) before.set(t, t.getBoundingClientRect()); });
    mutate();
    before.forEach(function (r, t) {
      var n = t.getBoundingClientRect(), dx = r.left - n.left, dy = r.top - n.top;
      if (!dx && !dy) return;
      t.style.transition = "none";
      t.style.transform = "translate(" + dx + "px," + dy + "px)";
      t.getBoundingClientRect();
      t.style.transition = "transform 200ms ease";
      t.style.transform = "";
      animating.add(t);
      var done = function () { animating.delete(t); t.style.transition = ""; t.removeEventListener("transitionend", done); };
      t.addEventListener("transitionend", done);
      setTimeout(done, 260);
    });
  }

  function inside(r, x, y) { return x >= r.left && x <= r.right && y >= r.top && y <= r.bottom; }

  // Drop position inside the tile's own grid for a pointer at (x, y).
  function dropTarget(x, y, tile) {
    if (inside(tile.getBoundingClientRect(), x, y)) return null;
    var grid = tile.parentNode, list = tilesOf(grid);
    for (var i = 0; i < list.length; i++) {
      var t = list[i];
      if (t === tile || animating.has(t)) continue;
      var r = t.getBoundingClientRect();
      if (!inside(r, x, y)) continue;
      // Tiles sit side by side in a grid: decide by horizontal position,
      // unless the tile spans the whole row.
      var full = r.width > grid.getBoundingClientRect().width * 0.9;
      var before = full ? y < r.top + r.height / 2 : x < r.left + r.width / 2;
      return before ? t : t.nextElementSibling;
    }
    var g = grid.getBoundingClientRect();
    if (inside(g, x, y) || (x >= g.left && x <= g.right && y > g.bottom && y < g.bottom + 40)) {
      var last = list.filter(function (t) { return t !== tile; }).pop();
      if (last && y > last.getBoundingClientRect().bottom) return "end";
    }
    return null;
  }

  function startDrag(e, tile) {
    if (e.button !== undefined && e.button !== 0) return;
    e.preventDefault();
    var rect = tile.getBoundingClientRect();
    var offX = e.clientX - rect.left, offY = e.clientY - rect.top;
    var sx = e.clientX, sy = e.clientY, lx = sx, ly = sy;
    var ghost = null, moved = false, raf = 0;

    function begin() {
      moved = true;
      ghost = tile.cloneNode(true);
      $$("iframe", ghost).forEach(function (f) { f.replaceWith(document.createElement("div")); });
      ghost.classList.add("drag-ghost");
      ghost.removeAttribute("data-tile");
      ghost.style.width = rect.width + "px";
      ghost.style.height = rect.height + "px";
      document.body.appendChild(ghost);
      tile.classList.add("is-placeholder");
      document.body.classList.add("is-dragging");
      raf = requestAnimationFrame(autoscroll);
    }
    function autoscroll() {
      var edge = 70, v = 0;
      if (ly < edge) v = -Math.ceil((edge - ly) / 4);
      else if (ly > innerHeight - edge) v = Math.ceil((ly - (innerHeight - edge)) / 4);
      if (v) { scrollBy(0, v); place(lx, ly); }
      raf = requestAnimationFrame(autoscroll);
    }
    function place(x, y) {
      ghost.style.left = (x - offX) + "px";
      ghost.style.top = (y - offY) + "px";
      var ref = dropTarget(x, y, tile);
      if (ref === null || ref === tile || ref === tile.nextElementSibling) return;
      if (ref === "end") { if (!tile.nextElementSibling) return; ref = null; }
      withFlip(function () { tile.parentNode.insertBefore(tile, ref); }, tile);
    }
    function onMove(ev) {
      lx = ev.clientX; ly = ev.clientY;
      if (!moved) {
        if (Math.abs(lx - sx) + Math.abs(ly - sy) < 6) return;
        begin();
      }
      place(lx, ly);
    }
    function onUp() {
      removeEventListener("pointermove", onMove);
      removeEventListener("pointerup", onUp);
      removeEventListener("pointercancel", onUp);
      cancelAnimationFrame(raf);
      if (!moved) return;
      var to = tile.getBoundingClientRect();
      var finish = function () {
        ghost.remove();
        tile.classList.remove("is-placeholder");
        document.body.classList.remove("is-dragging");
      };
      if (reduceMotion) finish();
      else {
        ghost.style.transition = "left 160ms ease, top 160ms ease";
        ghost.style.left = to.left + "px";
        ghost.style.top = to.top + "px";
        setTimeout(finish, 170);
      }
      saveLayout();
    }
    // On window: moving the tile in the DOM drops pointer capture on the handle.
    addEventListener("pointermove", onMove);
    addEventListener("pointerup", onUp);
    addEventListener("pointercancel", onUp);
  }

  function keyMove(e, tile) {
    var grid = tile.parentNode, moved = true;
    withFlip(function () {
      if ((e.key === "ArrowLeft" || e.key === "ArrowUp") && tile.previousElementSibling) {
        grid.insertBefore(tile, tile.previousElementSibling);
      } else if ((e.key === "ArrowRight" || e.key === "ArrowDown") && tile.nextElementSibling) {
        grid.insertBefore(tile.nextElementSibling, tile);
      } else {
        moved = false;
      }
    });
    if (moved) {
      e.preventDefault();
      $(".grip", tile).focus();
      saveLayout();
    }
  }

  // Delegated, so handles inside refreshed tiles keep working.
  document.addEventListener("pointerdown", function (e) {
    var grip = e.target.closest(".grip");
    if (grip) startDrag(e, grip.closest("[data-tile]"));
  });
  document.addEventListener("keydown", function (e) {
    var grip = e.target.closest && e.target.closest(".grip");
    if (grip) keyMove(e, grip.closest("[data-tile]"));
  });

  // ------------------------------------------------- temperature read-out

  // Hover, touch-drag or arrow keys on the sparkline show time and temperature
  // at that point. Delegated, because tiles are replaced on every refresh.
  var spIndex = new WeakMap();

  function series(plot) {
    try { return JSON.parse(plot.getAttribute("data-series")); } catch (e) { return null; }
  }

  function showPoint(plot, i) {
    var s = series(plot);
    if (!s || !s.p.length) return;
    i = Math.max(0, Math.min(s.p.length - 1, i));
    spIndex.set(plot, i);
    var pt = s.p[i];
    var x = pt[0] / s.n * 100, y = (1 - (pt[1] - s.lo) / (s.hi - s.lo)) * 100;
    var cursor = $(".sp-cursor", plot), dot = $(".sp-dot", plot), tip = $(".sp-tip", plot);
    cursor.style.left = dot.style.left = x + "%";
    dot.style.top = y + "%";
    var to = target(s.u);
    var d = new Date((s.s + pt[0] + (+document.body.getAttribute("data-tz") || 0)) * 1000);
    tip.innerHTML = "<i>" + pad(d.getUTCHours()) + ":" + pad(d.getUTCMinutes()) + "</i>" +
      format(convert(pt[1], s.u, to), to, true);
    // Keep the label inside the tile near the edges.
    var w = plot.getBoundingClientRect().width, half = 52;
    tip.style.left = Math.max(half, Math.min(w - half, x / 100 * w)) + "px";
    cursor.hidden = dot.hidden = tip.hidden = false;
  }

  function hidePoint(plot) {
    $$(".sp-cursor, .sp-dot, .sp-tip", plot).forEach(function (el) { el.hidden = true; });
  }

  function nearest(plot, clientX) {
    var s = series(plot);
    if (!s) return -1;
    var r = plot.getBoundingClientRect();
    var t = Math.max(0, Math.min(1, (clientX - r.left) / r.width)) * s.n;
    var best = 0, dist = Infinity;
    for (var i = 0; i < s.p.length; i++) {
      var dd = Math.abs(s.p[i][0] - t);
      if (dd < dist) { dist = dd; best = i; }
    }
    return best;
  }

  document.addEventListener("pointermove", function (e) {
    var plot = e.target.closest && e.target.closest(".spark-plot[data-series]");
    $$(".spark-plot[data-series]").forEach(function (p) {
      if (p !== plot && p !== document.activeElement) hidePoint(p);
    });
    if (plot) showPoint(plot, nearest(plot, e.clientX));
  });
  // A tap on a touch screen shows the point under the finger.
  document.addEventListener("pointerdown", function (e) {
    var plot = e.target.closest && e.target.closest(".spark-plot[data-series]");
    if (plot) showPoint(plot, nearest(plot, e.clientX));
  });
  document.addEventListener("keydown", function (e) {
    var plot = e.target.closest && e.target.closest(".spark-plot[data-series]");
    if (!plot) return;
    var s = series(plot), i = spIndex.has(plot) ? spIndex.get(plot) : s.p.length - 1;
    var step = e.shiftKey ? 12 : 1;
    if (e.key === "ArrowLeft") i -= step;
    else if (e.key === "ArrowRight") i += step;
    else if (e.key === "Home") i = 0;
    else if (e.key === "End") i = s.p.length - 1;
    else if (e.key === "Escape") { hidePoint(plot); return; }
    else return;
    e.preventDefault();
    showPoint(plot, i);
  });
  document.addEventListener("focusin", function (e) {
    if (e.target.matches && e.target.matches(".spark-plot[data-series]")) {
      showPoint(e.target, spIndex.has(e.target) ? spIndex.get(e.target) : series(e.target).p.length - 1);
    }
  });
  document.addEventListener("focusout", function (e) {
    if (e.target.matches && e.target.matches(".spark-plot[data-series]")) hidePoint(e.target);
  });

  // ---------------------------------------------------------------- start

  function init() {
    restoreLayout();
    var reset = $('[data-f="reset-layout"]');
    reset.addEventListener("click", function () {
      try { localStorage.removeItem(LAYOUT_KEY); } catch (e) { /* ignore */ }
      location.reload();
    });
    applyUnits(document);
    document.documentElement.classList.add("m-js");
    tick();
    setInterval(tick, 1000);
    schedule();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
