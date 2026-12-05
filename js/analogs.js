/* Analogs (experimental) tab: past days whose teleconnection pattern best matches the
   current / forecast pattern, what followed them in the US, and a detail view of each
   analog (its period maps, its calendar month, and the indices around the date).
   Reads data/outlook/analogs.json (pipeline/make_outlook.py), data/analogs/history.json
   and data/analogs/months.json (pipeline/build_outlook_model.py).
   Exposes window.TeleAnalogs = { render }. */
(function () {
  "use strict";
  const TC = window.TeleCharts, el = TC.el, text = TC.text;
  const PERIODS = [["d6_10", "6–10 day"], ["d8_14", "8–14 day"], ["wk34", "Week 3–4"]];
  const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const MONL = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  const DAYMS = 86400000;
  const LABEL = { nao: "NAO", ao: "AO", pna: "PNA", epo: "EPO", aam: "AAM", oni: "ONI", bering: "Bering" };
  const LINE = { nao: ["#1098ad", "diamond"], ao: ["#e8590c", "triangle"], pna: ["#364fc7", "square"], epo: ["#c2255c", "circle"], aam: ["#5c940d", "diamond"] };
  const st = { period: "d6_10", sel: 0, cvar: "t", mvar: "t", mshift: 0 };
  const parseD = s => new Date(s + "T00:00:00Z");
  const fmtD = s => { const d = parseD(s); return `${MON[d.getUTCMonth()]} ${d.getUTCDate()}`; };
  const fmtDY = s => { const d = parseD(s); return `${MON[d.getUTCMonth()]} ${d.getUTCDate()}, ${d.getUTCFullYear()}`; };
  const sgn = v => v == null || !isFinite(v) ? "—" : (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(1);

  async function render(main, ctx) {
    const C = ctx.C, TI = window.TeleImpacts, TM = window.TeleMaps;
    main.innerHTML = `<div class="card"><div class="an-head"></div><div class="an-ctl"></div><div class="an-now"></div>
        <div class="an-two"><div class="an-list"></div><div><div class="an-cctl"></div><div class="chart" id="anComp"></div></div></div></div>
      <div class="card" id="anDetail"></div>
      <div class="card"><details class="imp-about"><summary>How the analogs are found</summary><div id="anAbout"></div></details></div>`;
    let A = null, us = null;
    try { [A, us] = await Promise.all([ctx.getJSON("outlook/analogs.json", true), fetch("geo/us.json").then(r => r.json())]); } catch (e) { A = null; }
    if (!A || !A.analogs || !Object.keys(A.analogs).length) {
      main.innerHTML = `<div class="empty">No analogs yet. They need the analog history built by the <b>Setup (run once)</b> workflow (it trains the experimental outlook), and then appear after the next ingest.</div>`;
      return;
    }
    const G = TI.gridInfo({ grid: A.grid, cells: A.cells, regions: [] });
    const home = Object.assign({ name: "Jackson, KY", lat: 37.59, lon: -83.32 }, C.home || {});
    const hlon = home.lon < 0 ? home.lon + 360 : home.lon;
    const $ = s => main.querySelector(s);
    let hist = null, months = null, coast = null;              // loaded when first needed
    const lazy = {
      hist: () => hist || (hist = ctx.getJSON("analogs/history.json").catch(() => null)),
      months: () => months || (months = ctx.getJSON("analogs/months.json").catch(() => null)),
      coast: () => coast || (coast = fetch("geo/coast.json").then(r => r.json()).catch(() => null))
    };
    const sampler = (arr, Gi) => TM.gridSampler((Gi || G).meta, TI.dilate(TI.toFull(Gi || G, arr, 1), (Gi || G).meta.nrows, (Gi || G).meta.ncols, 3));
    const decT = b => TI.unpack(b, 5, 0), decP = b => TI.unpack(b, 0.5, 100);

    function seg(box, opts, cur, pick, label) {
      const wrap = document.createElement("div"); wrap.className = "ctl";
      wrap.innerHTML = `${label ? `<span class="lab">${label}</span>` : ""}<div class="seg"></div>`;
      const b = wrap.querySelector(".seg");
      opts.forEach(([v, l]) => { const x = document.createElement("button"); x.textContent = l; x.className = v === cur ? "on" : ""; x.onclick = () => pick(v); b.appendChild(x); });
      box.appendChild(wrap);
    }
    const mjoTxt = v => { const a = Math.hypot(v.rmm1, v.rmm2); return a >= 1 ? `phase ${TC.LAYOUTS.mjo.phaseOf(v.rmm1, v.rmm2)} (${a.toFixed(1)})` : `weak (${a.toFixed(1)})`; };
    const gwoTxt = v => { const a = Math.hypot(v.gwox, v.gwoy); return a >= 1 ? `phase ${TC.LAYOUTS.gwo.phaseOf(v.gwox, v.gwoy)} (${a.toFixed(1)})` : `weak (${a.toFixed(1)})`; };
    const matchPct = (a, d) => Math.max(0, Math.round(100 * (1 - d / a.median_dist)));
    function usMap(box, title, sub, kind, arr, extraHover) {
      const F = TI.FIELDS[kind], s = sampler(arr);
      TI.usMap(box, { title, sub, field: F, us, home, sample: s,
        hover: (lat, lon) => { const v = s(lat, lon); return v == null ? null : `<b>${lat.toFixed(1)}N ${(360 - lon).toFixed(1)}W</b><div>${F.short}: ${F.fmt(v)}</div>${extraHover ? extraHover(lat, lon) : ""}`; } });
      return s;
    }

    function draw() {
      const a = A.analogs[st.period];
      const per = A.periods[st.period];
      $(".an-head").innerHTML = `<div class="ol-title">Pattern Analogs <span class="ol-exp">EXPERIMENTAL</span></div>
        <div class="tc-muted">Issued ${fmtD(A.issued)} · ${PERIODS.find(p => p[0] === st.period)[1]} period: <b>${fmtD(per.start)} – ${fmtD(per.end)}</b> · searched ${A.model_period[0]}–${A.model_period[1]}, ${a ? a.candidates.toLocaleString() : 0} days in this season</div>`;
      const ctl = $(".an-ctl"); ctl.innerHTML = "";
      seg(ctl, PERIODS.filter(p => A.analogs[p[0]]), st.period, v => { st.period = v; st.sel = 0; st.mshift = 0; draw(); }, "Period");
      if (!a) { $(".an-list").innerHTML = `<div class="empty">No analogs for this period.</div>`; return; }
      const t = a.target;
      $(".an-now").innerHTML = `<b>Pattern being matched</b> (${st.period === "wk34" ? "observed 5-day mean at issue time" : "consensus forecast mean over the period"}): ` +
        ["nao", "ao", "pna", "epo", "aam"].map(k => `<span class="an-chip">${LABEL[k]} ${sgn(t[k])}</span>`).join("") +
        `<span class="an-chip">MJO ${mjoTxt(t)}</span><span class="an-chip">GWO ${gwoTxt(t)}</span><span class="an-chip">ONI ${sgn(t.oni)}</span>` +
        `<span class="an-chip">Bering ${sgn(t.bering)}σ</span>`;
      // ranked list
      const hT = ev => { const s = TM.gridSampler(G.meta, TI.toFull(G, decT(ev.t), 1)); return s(home.lat, hlon); };
      const hP = ev => { const s = TM.gridSampler(G.meta, TI.toFull(G, decP(ev.p), 1)); return s(home.lat, hlon); };
      const cell = (v, k) => { const d = v - t[k]; const c = Math.abs(d) < 0.5 ? "an-ok" : Math.abs(d) < 1 ? "an-mid" : "an-far"; return `<td class="${c}">${sgn(v)}</td>`; };
      $(".an-list").innerHTML = `<table class="ol-tab an-tab"><tr><th>#</th><th>Analog date</th><th>Match</th><th>NAO</th><th>AO</th><th>PNA</th><th>EPO</th><th>AAM</th><th>MJO</th><th>GWO</th><th>ONI</th><th>Bering</th><th title="What followed at ${TI.esc(home.name)} over the ${PERIODS.find(p => p[0] === st.period)[1]} window">${TI.esc(home.name)}</th></tr>` +
        a.events.map((ev, i) => {
          const v = ev.values, m = matchPct(a, ev.dist), ht = hT(ev), hp = hP(ev);
          return `<tr class="an-row${i === st.sel ? " on" : ""}" data-i="${i}"><td>${i + 1}</td><td><b>${fmtDY(ev.date)}</b></td>
            <td><div class="an-bar"><span style="width:${m}%"></span></div>${m}%</td>
            ${["nao", "ao", "pna", "epo", "aam"].map(k => cell(v[k], k)).join("")}
            <td>${mjoTxt(v)}</td><td>${gwoTxt(v)}</td>${cell(v.oni, "oni")}${cell(v.bering, "bering")}
            <td>${ht == null ? "—" : TI.FIELDS.t.fmt(ht)} · ${hp == null ? "—" : Math.round(hp) + "%"}</td></tr>`;
        }).join("") + `</table><p class="tc-muted an-note">Separate events, closest first (days within ${10} days of a listed one are left out). Index cells: green = within 0.5σ of today's value, amber = within 1σ. The last column is what followed at ${TI.esc(home.name)}: temperature departure and precipitation as % of normal. Click a row for details.</p>`;
      main.querySelectorAll(".an-row").forEach(r => r.onclick = () => { st.sel = +r.dataset.i; st.mshift = 0; draw(); });
      // composite
      const cc = $(".an-cctl"); cc.innerHTML = "";
      seg(cc, [["t", "Temperature"], ["p", "Precipitation"], ["w", "% warmer"]], st.cvar, v => { st.cvar = v; draw(); }, `Composite of the ${a.k} closest days`);
      const comp = { t: decT(a.composite.t), p: decP(a.composite.p), w: TI.unpack(a.composite.above, 1, 0) }[st.cvar];
      const bw = a.blend_weight[st.cvar === "p" ? "p" : "t"];
      usMap($("#anComp"), `Analog composite — ${st.cvar === "t" ? "temperature" : st.cvar === "p" ? "precipitation" : "share of analogs warmer than normal"}`,
        `${a.k} analog days (≤3 per year) · ${fmtD(per.start)}–${fmtD(per.end)} · weight in the blended outlook: ${bw == null ? "—" : Math.round(100 * bw) + "%"}`, st.cvar, comp);
      detail(a);
    }

    async function detail(a) {
      const ev = a.events[st.sel], box = $("#anDetail");
      if (!ev) { box.innerHTML = ""; return; }
      const d0 = parseD(ev.date), v = ev.values, t = a.target;
      const off = ol => { const x = new Date(d0.getTime() + ol * DAYMS); return x.toISOString().slice(0, 10); };
      const [pa, pb] = { d6_10: [6, 10], d8_14: [8, 14], wk34: [15, 28] }[st.period];
      box.innerHTML = `<div class="ol-title">Analog #${st.sel + 1}: ${fmtDY(ev.date)} <span class="tc-muted">match ${matchPct(a, ev.dist)}%${ev.in_blend ? " · used in the composite" : ""}</span></div>
        <div class="an-two"><div><table class="ol-tab an-cmp"><tr><th></th><th>Now</th><th>${fmtDY(ev.date)}</th></tr>
          ${["nao", "ao", "pna", "epo", "aam"].map(k => `<tr><td>${LABEL[k]}${st.period === "wk34" ? " (5-day mean)" : " (period mean)"}</td><td>${sgn(t[k])}</td><td>${sgn(v[k])}</td></tr>`).join("")}
          <tr><td>MJO</td><td>${mjoTxt(t)}</td><td>${mjoTxt(v)}</td></tr><tr><td>GWO</td><td>${gwoTxt(t)}</td><td>${gwoTxt(v)}</td></tr>
          <tr><td>ONI</td><td>${sgn(t.oni)}</td><td>${sgn(v.oni)}</td></tr><tr><td>Bering index (18 days earlier)</td><td>${sgn(t.bering)}σ</td><td>${sgn(v.bering)}σ</td></tr></table></div>
          <div class="an-maps2"><div class="chart" id="anEvT"></div><div class="chart" id="anEvP"></div></div></div>
        <div class="chart" id="anSeries"></div>
        <div class="an-mctl"></div><div class="an-maps3"><div class="chart" id="anMonUS"></div><div class="chart" id="anMonZ"></div></div>`;
      const sub = `What followed: ${fmtD(off(pa))}–${fmtDY(off(pb))}`;
      usMap($("#anEvT"), "Temperature after this analog", sub, "t", decT(ev.t));
      usMap($("#anEvP"), "Precipitation after this analog", sub, "p", decP(ev.p));
      // index time series around the date
      const H = await lazy.hist();
      if (H && H.series) {
        const start = parseD(H.start).getTime(), i0 = Math.round((d0.getTime() - start) / DAYMS);
        const series = ["nao", "ao", "pna", "epo", "aam"].map(k => {
          const pts = [];
          for (let i = i0 - 30; i <= i0 + pb; i++) { const y = H.series[k][i]; if (i >= 0 && y != null) pts.push({ t: start + i * DAYMS, v: y }); }
          return { label: LABEL[k], color: LINE[k][0], symbol: LINE[k][1], filled: true, points: pts, ms: 0, lw: 2 };
        });
        TC.lineChart($("#anSeries"), { title: `Indices around ${fmtDY(ev.date)}`, sub: `30 days before through the end of the ${PERIODS.find(p => p[0] === st.period)[1]} window (reanalysis, standardized)`,
          series, x0: d0.getTime() - 30 * DAYMS, x1: d0.getTime() + pb * DAYMS, initTime: d0.getTime(), initLabel: "analog date", width: 1100, height: 430, labelEvery: 5, legendX: 560, legendColW: 105, legendPerRow: 5 });
      } else $("#anSeries").innerHTML = `<div class="empty">Index history not available.</div>`;
      monthView(ev);
    }

    async function monthView(ev) {
      const M = await lazy.months(), cst = await lazy.coast();
      const mc = $(".an-mctl"); if (!mc) return;
      const d0 = parseD(ev.date);
      const mi = d0.getUTCFullYear() * 12 + d0.getUTCMonth() + st.mshift, y = Math.floor(mi / 12), m = mi % 12;
      const key = `${y}-${String(m + 1).padStart(2, "0")}`;
      mc.innerHTML = `<div class="ctl"><span class="lab">Calendar month</span><div class="seg"><button data-s="-1">◀</button><button class="on">${MONL[m]} ${y}</button><button data-s="1">▶</button></div></div>`;
      mc.querySelectorAll("button[data-s]").forEach(b => b.onclick = () => { st.mshift += +b.dataset.s; monthView(ev); });
      seg(mc, [["t", "Temperature"], ["p", "Precipitation"]], st.mvar, v => { st.mvar = v; monthView(ev); }, "");
      const e = M && M.months && M.months[key];
      if (!e) { $("#anMonUS").innerHTML = `<div class="empty">No data for ${MONL[m]} ${y}.</div>`; $("#anMonZ").innerHTML = ""; return; }
      const MG = TI.gridInfo({ grid: M.grid, cells: M.cells, regions: [] });
      const arr = st.mvar === "t" ? TI.unpack(e.t, M.enc.t[0], M.enc.t[1]) : TI.unpack(e.p, M.enc.p[0], M.enc.p[1]);
      const F = TI.FIELDS[st.mvar], s = sampler(arr, MG);
      TI.usMap($("#anMonUS"), { title: `${MONL[m]} ${y} — ${st.mvar === "t" ? "temperature" : "precipitation"}`, sub: st.mvar === "t" ? "Monthly mean departure from the trend-adjusted normal" : "Monthly total, % of normal",
        field: F, us, home, sample: s, hover: (la, lo) => { const v = s(la, lo); return v == null ? null : `<b>${la.toFixed(1)}N ${(360 - lo).toFixed(1)}W</b><div>${F.fmt(v)}</div>`; } });
      if (e.z && M.zgrid) {
        const z = TI.unpack(e.z, M.enc.z[0], M.enc.z[1]);
        TM.bsrMap($("#anMonZ"), { title: `${MONL[m]} ${y} — 500 mb height anomaly`, sub: "Monthly mean departure from normal (m), NCEP/NCAR Reanalysis-1",
          bounds: { latN: 78, latS: 20, lonW: 140, lonE: 340 }, field: "z500a", meta: M.zgrid, z500a: z, coast: cst, width: 1000, height: 560 });
      } else $("#anMonZ").innerHTML = `<div class="empty">No 500 mb map for this month.</div>`;
    }

    $("#anAbout").innerHTML = `<p><b>What is matched.</b> The same inputs as the experimental outlook: the NAO, AO, PNA, EPO and AAM (for 6–10 and 8–14 days, the models' consensus forecast averaged over the period; for week 3–4, the observed 5-day mean), the MJO and GWO at issue time, ENSO (ONI) and the Bering Sea index 18 days before the period. Every day from ${A.model_period[0]}–${A.model_period[1]} in the same three-month season is scored by how far its values are from today's, after putting each index on the same scale. ENSO counts 1.5 times, each MJO and GWO component 0.75 (they are two numbers each), the rest once.</p>
      <p><b>Match %.</b> 100% = identical values; 0% = no closer than a typical day of the season. Very close matches on all nine signals at once are rare, so even the best analogs usually differ somewhere — check the green/amber cells.</p>
      <p><b>Composite and blend.</b> The ${A.analogs[st.period] ? A.analogs[st.period].k : 30} closest days (no more than three from one year, so one long-lived pattern cannot dominate) are averaged to give the composite. The third map on the Outlook tab blends this composite with the Bering-version outlook; the weight was set by testing every blend on past years, each year forecast from analogs in the other years.</p>
      <p><b>Month and 500 mb maps.</b> The calendar month containing the analog date (use ◀ ▶ to step through neighboring months). Temperatures are detrended like the composites, so a warm month in the 1980s and today are compared fairly. Data: CPC Global Unified temperature and precipitation, NCEP/NCAR Reanalysis-1 heights.</p>`;
    draw();
  }

  window.TeleAnalogs = { render };
})();
