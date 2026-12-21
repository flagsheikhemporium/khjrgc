/* Pennystock Tool: filters and sorting keep the scroll position (the page does not jump to the top) */
(function () {
  "use strict";
  var KEY = "ps-scroll";
  try {
    var saved = JSON.parse(sessionStorage.getItem(KEY) || "null");
    sessionStorage.removeItem(KEY);
    if (saved && saved.path === location.pathname && Date.now() - saved.t < 15000) {
      window.scrollTo(0, saved.y);
    }
  } catch (e) { /* browser storage blocked: the page works without it */ }
  document.addEventListener("click", function (ev) {
    var a = ev.target.closest && ev.target.closest("a[href]");
    if (!a || ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.button !== 0) return;
    var href = a.getAttribute("href");
    // Only filter, sort and paging links of the same page (starting with "?")
    if (!href || href.charAt(0) !== "?") return;
    try {
      sessionStorage.setItem(KEY, JSON.stringify({ path: location.pathname, y: window.scrollY, t: Date.now() }));
    } catch (e) { /* no storage */ }
  });
})();

/* Pennystock Tool: charts (TradingView Lightweight Charts, served from this server) */
(function () {
  "use strict";
  if (typeof LightweightCharts === "undefined") return;

  function colors() {
    var dark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    return {
      bg: dark ? "#151a21" : "#ffffff",
      text: dark ? "#c3c9d3" : "#3d4450",
      grid: dark ? "#222a35" : "#eef0f3",
    };
  }

  function baseChart(el) {
    var c = colors();
    return LightweightCharts.createChart(el, {
      autoSize: true,
      layout: { background: { color: c.bg }, textColor: c.text, fontSize: 12 },
      grid: { vertLines: { color: c.grid }, horzLines: { color: c.grid } },
      rightPriceScale: { borderColor: c.grid },
      timeScale: { borderColor: c.grid },
      crosshair: { mode: 1 },
      localization: { locale: "en-US" },
    });
  }

  function message(el, text) {
    el.textContent = text;
    el.classList.add("chart-empty");
  }

  function renderPrice(el) {
    fetch(el.getAttribute("data-src"), { credentials: "same-origin" })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (d) {
        if (!d.candles || !d.candles.length) { message(el, "No price data."); return; }
        el.textContent = "";
        var last = d.candles[d.candles.length - 1].close;
        var precision = last < 0.1 ? 4 : last < 1 ? 3 : 2;
        var chart = baseChart(el);
        var series = chart.addCandlestickSeries({
          upColor: "#16a34a", downColor: "#dc2626", borderVisible: false,
          wickUpColor: "#16a34a", wickDownColor: "#dc2626",
          priceFormat: { type: "price", precision: precision, minMove: Math.pow(10, -precision) },
        });
        series.setData(d.candles);
        var vol = chart.addHistogramSeries({
          priceFormat: { type: "volume" }, priceScaleId: "", color: "rgba(100,116,139,0.35)",
        });
        vol.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
        vol.setData(d.volume);
        series.setMarkers(d.markers || []);
        (d.lines || []).forEach(function (l) {
          series.createPriceLine({ price: l.price, color: l.color, lineWidth: 1, lineStyle: 2,
                                   axisLabelVisible: true, title: l.title });
        });
        var range = el.getAttribute("data-range");
        if (range && d.candles.length > +range) {
          chart.timeScale().setVisibleLogicalRange({ from: d.candles.length - +range, to: d.candles.length + 5 });
        } else {
          chart.timeScale().fitContent();
        }
      })
      .catch(function () { message(el, "The chart could not be loaded."); });
  }

  function renderEquity(el) {
    fetch(el.getAttribute("data-src"), { credentials: "same-origin" })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (d) {
        if (!d || !d.length) { message(el, "No trades in this group."); return; }
        el.textContent = "";
        var chart = baseChart(el);
        var line = chart.addLineSeries({ color: "#2563eb", lineWidth: 2,
                                         priceFormat: { type: "price", precision: 3, minMove: 0.001 } });
        line.setData(d);
        line.createPriceLine({ price: 1, color: "#94a3b8", lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: "Start" });
        chart.timeScale().fitContent();
      })
      .catch(function () { message(el, "The chart could not be loaded."); });
  }

  document.querySelectorAll('[data-chart="price"]').forEach(renderPrice);
  document.querySelectorAll('[data-chart="equity"]').forEach(renderEquity);
})();

/* Pennystock Tool: chart tabs (own chart / live / side by side). TradingView is loaded only on request. */
(function () {
  "use strict";
  var box = document.querySelector("[data-charts]");
  if (!box) return;
  var KEY = "ps-chart-mode";
  var frame = box.querySelector("iframe[data-symbol]");
  var buttons = box.querySelectorAll(".chart-tab[data-mode]");
  // Indicators: the TradingView embed does not remember choices, so they are stored here and passed
  // to the chart on load (studies parameter, separated by \x1f as in TradingView's own tv.js)
  var SKEY = "ps-tv-studies";
  var chips = box.querySelectorAll(".tv-study[data-study]");
  var allowed = Array.prototype.map.call(chips, function (c) { return c.getAttribute("data-study"); });

  // RSI and MACD by default until the user changes the choice (an empty choice is stored and stays empty)
  // The new versions (STD;...) are the same as in TradingView's Indicators menu (RSI with a smoothing line,
  // MACD with coloured bars). Old stored choices are converted to the new ones.
  var DEFAULT = ["STD;RSI", "STD;MACD"];
  var OLD = {"RSI@tv-basicstudies": "STD;RSI", "MACD@tv-basicstudies": "STD;MACD", "MASimple@tv-basicstudies": "STD;SMA",
             "MAExp@tv-basicstudies": "STD;EMA", "BB@tv-basicstudies": "STD;Bollinger_Bands",
             "Stochastic@tv-basicstudies": "STD;Stochastic", "VWAP@tv-basicstudies": "STD;VWAP",
             "OBV@tv-basicstudies": "STD;On_Balance_Volume"};

  function studies() {
    var v = [];
    try {
      var raw = localStorage.getItem(SKEY);
      v = raw === null ? DEFAULT.slice() : JSON.parse(raw);
    } catch (e) { v = DEFAULT.slice(); }
    if (!Array.isArray(v)) return [];
    v = v.map(function (s) { return OLD[s] || s; });
    return v.filter(function (s, i) { return allowed.indexOf(s) >= 0 && v.indexOf(s) === i; });
  }

  function loadLive(force) {
    if (!frame || (frame.getAttribute("src") && !force)) return;
    var dark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    var st = studies();
    frame.setAttribute("src", "https://s.tradingview.com/widgetembed/?symbol=" +
      encodeURIComponent(frame.getAttribute("data-symbol")) +
      "&interval=D&theme=" + (dark ? "dark" : "light") +
      "&style=1&locale=en&timezone=America%2FNew_York&hide_side_toolbar=0&allow_symbol_change=0" +
      "&saveimage=0&withdateranges=1" +
      (st.length ? "&studies=" + encodeURIComponent(st.join("\x1f")) : ""));
  }

  function paintChips() {
    var st = studies();
    chips.forEach(function (c) {
      var on = st.indexOf(c.getAttribute("data-study")) >= 0;
      c.classList.toggle("on", on);
      c.setAttribute("aria-pressed", on ? "true" : "false");
    });
  }

  chips.forEach(function (c) {
    c.addEventListener("click", function () {
      var id = c.getAttribute("data-study"), st = studies(), i = st.indexOf(id);
      if (i >= 0) { st.splice(i, 1); } else { st.push(id); }
      try { localStorage.setItem(SKEY, JSON.stringify(st)); } catch (e) { /* no storage */ }
      paintChips();
      if (frame && frame.getAttribute("src")) loadLive(true);   // chart open: reload with the new indicators
    });
  });
  paintChips();

  // Full window: the live chart is expanded over the page to the size of the browser window (the address bar stays visible).
  // The same iframe is only moved with styles, so the chart does not reload and the sandbox does not change.
  var pane = box.querySelector(".pane-live");
  var expandBtn = box.querySelector(".tv-expand");

  function setExpanded(on) {
    if (!pane || !expandBtn) return;
    pane.classList.toggle("expanded", on);
    document.body.classList.toggle("tv-open", on);
    expandBtn.setAttribute("aria-pressed", on ? "true" : "false");
    expandBtn.textContent = on ? "✕ Close (Esc)" : "⛶ Full window";
    if (on) loadLive();
  }

  if (expandBtn && pane) {
    expandBtn.addEventListener("click", function () { setExpanded(!pane.classList.contains("expanded")); });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && pane.classList.contains("expanded")) setExpanded(false);
    });
  }

  function setMode(mode, remember) {
    var ok = false;
    buttons.forEach(function (b) {
      var on = b.getAttribute("data-mode") === mode;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
      ok = ok || on;
    });
    if (!ok) mode = "own";
    box.classList.remove("mode-own", "mode-live", "mode-both");
    box.classList.add("mode-" + mode);
    if (mode !== "own") loadLive();
    if (remember) {
      try { localStorage.setItem(KEY, mode); } catch (e) { /* no storage */ }
    }
  }

  buttons.forEach(function (b) {
    b.addEventListener("click", function () { setMode(b.getAttribute("data-mode"), true); });
  });
  var saved = null;
  try { saved = localStorage.getItem(KEY); } catch (e) { saved = null; }
  setMode(saved || "own", false);
})();

/* Pennystock Tool: long tables show N rows at first (data-paginate="N"): "Show N more" and "Show all" */
(function () {
  "use strict";
  document.querySelectorAll("table[data-paginate]").forEach(function (table) {
    var step = parseInt(table.getAttribute("data-paginate"), 10) || 5;
    var rows = Array.prototype.slice.call(table.querySelectorAll("tbody tr.pg-row"));
    if (!rows.length) {   // without a mark: all body rows except the "no results" row
      rows = Array.prototype.slice.call(table.querySelectorAll("tbody > tr")).filter(function (r) { return !r.querySelector("td.empty"); });
    }
    if (rows.length <= step) return;
    var shown = step;
    var bar = document.createElement("div");
    bar.className = "pg-bar";
    var info = document.createElement("span");
    info.className = "muted small";
    var more = document.createElement("button");
    more.type = "button";
    more.className = "chart-tab";
    var all = document.createElement("button");
    all.type = "button";
    all.className = "chart-tab";
    all.textContent = "Show all";
    bar.appendChild(info);
    bar.appendChild(more);
    bar.appendChild(all);
    var wrap = table.closest(".table-wrap") || table;
    wrap.parentNode.insertBefore(bar, wrap.nextSibling);

    function render() {
      rows.forEach(function (r, i) { r.hidden = i >= shown; });
      info.textContent = "Showing " + Math.min(shown, rows.length) + " / " + rows.length;
      var left = rows.length - shown;
      more.textContent = "Show " + Math.min(step, Math.max(left, 0)) + " more";
      more.hidden = all.hidden = left <= 0;
    }
    more.addEventListener("click", function () { shown += step; render(); });
    all.addEventListener("click", function () { shown = rows.length; render(); });
    render();
  });
})();

/* Pennystock Tool: the Learning Centre is divided into topic pages. Links of the form /learn#anchor are redirected to the right
   one: the map comes from the page (script type="application/json"), so nothing from the page content is executed. */
(function () {
  "use strict";
  var el = document.getElementById("learn-map");
  if (!el || !location.hash) return;
  var map;
  try { map = JSON.parse(el.textContent); } catch (e) { return; }
  var id = decodeURIComponent(location.hash.slice(1));
  if (!Object.prototype.hasOwnProperty.call(map, id)) return;
  var g = map[id];
  if (!/^[a-z0-9-]+$/.test(g) || !/^[a-z0-9_-]+$/.test(id)) return;
  location.replace("/learn/" + g + (g === id ? "" : "#" + id));
})();
