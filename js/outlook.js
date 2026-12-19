/* Outlook (experimental) tab: teleconnection-based US temperature and precipitation
   outlooks for 6-10 days, 8-14 days and weeks 3-4, with and without the Bering Sea Rule.
   Reads data/outlook/latest.json (pipeline/make_outlook.py) and data/outlook/skill.json
   (pipeline/build_outlook_model.py). Exposes window.TeleOutlook = { render }. */
(function () {
  "use strict";
  const TC = window.TeleCharts, el = TC.el, text = TC.text;
  const PERIODS = [["d6_10", "6–10 day"], ["d8_14", "8–14 day"], ["wk34", "Week 3–4"]];
  const VERSIONS = [["tele", "Teleconnections"], ["bsr", "Teleconnections + Bering Sea Rule"], ["analog", "Teleconnections + Analogs"]];
  const DEFAULT_CATS = { d6_10: 3, d8_14: 3, wk34: 2 };
  const st = { period: "d6_10", v: "t", show: "prob", cats: {}, src: "consensus", region: "eky" };
  const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const fmtD = s => { const d = new Date(s + "T00:00:00Z"); return `${MON[d.getUTCMonth()]} ${d.getUTCDate()}`; };

  // CPC-style probability colors (lightest = weakest tilt; every tilt is shown)
  const PAL = {
    t: { above: ["#fdeee4", "#fdd0b1", "#fcab82", "#f9824f", "#ea5730", "#c92f1c", "#9b130f"],
         below: ["#e7f0fa", "#c9dcf0", "#a0c4e4", "#6fa6d6", "#4285c4", "#2465a8", "#0d4587"] },
    p: { above: ["#e9f5e5", "#cbe9c2", "#a4d89a", "#73c172", "#43a253", "#20823a", "#065c27"],
         below: ["#f8eedd", "#ecd4a8", "#ddb478", "#c9924b", "#ad702a", "#8c5217", "#653709"] },
    near: ["#ececec", "#cfcfcf", "#a9a9a9"]
  };
  const BINS3 = [33, 40, 50, 60, 70, 80, 90], BINS2 = [50, 55, 60, 70, 80, 90, 95];
  const binIdx = (p, bins) => { let i = 0; while (i + 1 < bins.length && p >= bins[i + 1]) i++; return i; };
  const hex = h => [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)];

  async function render(main, ctx) {
    const C = ctx.C, TI = window.TeleImpacts;
    main.innerHTML = `<div class="card"><div class="ol-head"></div><div class="ol-ctl"></div><div class="ol-flags"></div>
      <div class="ol-maps"><div class="chart" id="olMap0"></div><div class="chart" id="olMap1"></div><div class="chart" id="olMap2"></div></div>
      <div class="ol-sum"></div></div>
      <div class="card"><div class="ol-twocol"><div><table class="ol-tab" id="olTab"></table></div><div id="olInputs"></div></div>
      <details class="imp-about ol-about"><summary>How this experimental outlook works</summary><div id="olAbout"></div></details></div>`;
    let res = null, sk = null, us = null;
    try { [res, sk, us] = await Promise.all([ctx.getJSON("outlook/latest.json", true), ctx.getJSON("outlook/skill.json").catch(() => null), fetch("geo/us.json").then(r => r.json())]); } catch (e) { res = null; }
    if (!res || !res.maps || !Object.keys(res.maps).length) {
      main.innerHTML = `<div class="empty">The experimental outlook has not been made yet. It needs the trained model (built by the <b>Setup (run once)</b> workflow) and then appears after the next ingest.</div>`;
      return;
    }
    const G = TI.gridInfo({ grid: res.grid, cells: res.cells, regions: (sk && sk.regions) || [] });
    const home = Object.assign({ name: "Jackson, KY", lat: 37.59, lon: -83.32 }, C.home || {});
    const month = +res.issued.slice(5, 7);
    const $ = s => main.querySelector(s);

    function seg(box, opts, cur, pick, label) {
      const wrap = document.createElement("div"); wrap.className = "ctl";
      wrap.innerHTML = `<span class="lab">${label}</span><div class="seg"></div>`;
      const b = wrap.querySelector(".seg");
      opts.forEach(([v, l]) => { const x = document.createElement("button"); x.textContent = l; x.className = v === cur ? "on" : ""; x.onclick = () => pick(v); b.appendChild(x); });
      box.appendChild(wrap);
    }
    const cats = () => st.cats[st.period] || DEFAULT_CATS[st.period];
    function fields(version) {
      const m = res.maps[`${st.period}|${version}|${st.v}`];
      if (!m) return null;
      const src = st.src === "consensus" || !m.sources[st.src] ? m.consensus : m.sources[st.src];
      const dec = (b, sc, off) => b ? TI.unpack(b, sc, off) : null;
      return { mean: st.v === "t" ? dec(src.mean, 5, 0) : dec(src.mean, 0.5, 100), a2: dec(src.a2, 1, 0), b3: dec(src.b3, 1, 0),
               n3: dec(src.n3, 1, 0), a3: dec(src.a3, 1, 0), spread: m.spread };
    }
    function skillMap(version) {
      const m = sk && sk.maps[`${st.v}|${st.period}|${version}|${month}`];
      return m ? TI.unpack(cats() === 3 ? m.hss3 : m.hss2, 100, 0).map(v => v == null ? null : v * 100) : null;
    }
    const sampler = arr => TI.dilate(TI.toFull(G, arr, 1), G.meta.nrows, G.meta.ncols, 3);
    const lon360 = lon => lon < 0 ? lon + 360 : lon;

    function draw() {
      // header and controls
      const per = res.periods[st.period];
      $(".ol-head").innerHTML = `<div class="ol-title">Teleconnection Outlook <span class="ol-exp">EXPERIMENTAL</span></div>
        <div class="tc-muted">Issued ${fmtD(res.issued)} · ${PERIODS.find(p => p[0] === st.period)[1]} period: <b>${fmtD(per.start)} – ${fmtD(per.end)}</b> · trained on ${res.model_period[0]}–${res.model_period[1]}</div>`;
      const ctl = $(".ol-ctl"); ctl.innerHTML = "";
      seg(ctl, PERIODS, st.period, v => { st.period = v; if (v === "wk34" || st.src === "observed") st.src = "consensus"; draw(); }, "Period");
      seg(ctl, [["t", "Temperature"], ["p", "Precipitation"]], st.v, v => { st.v = v; draw(); }, "Variable");
      seg(ctl, [["prob", "Probability"], ["mean", st.v === "t" ? "°F anomaly" : "% of normal"], ["skill", "Past skill"]], st.show, v => { st.show = v; draw(); }, "Show");
      seg(ctl, [[2, "Above / below"], [3, "Above / near / below"]], cats(), v => { st.cats[st.period] = v; draw(); }, "Categories");
      const anyMap = res.maps[`${st.period}|tele|${st.v}`];
      const srcs = anyMap ? Object.keys(anyMap.sources) : [];
      if (st.period !== "wk34" && srcs.length > 1) {
        const w = document.createElement("div"); w.className = "ctl";
        w.innerHTML = `<span class="lab">Index forecasts from</span><select>${["consensus"].concat(srcs).map(s => `<option value="${s}">${s === "consensus" ? "All models (consensus)" : (C.models[s] ? C.models[s].label : s)}</option>`).join("")}</select>`;
        const sel = w.querySelector("select"); sel.value = srcs.includes(st.src) ? st.src : "consensus"; sel.onchange = e => { st.src = e.target.value; draw(); };
        ctl.appendChild(w);
      }
      $(".ol-flags").innerHTML = (res.flags || []).length ? `<b>Strong signals:</b> ${res.flags.map(TI.esc).join(" · ")}` : "";
      $(".ol-flags").style.display = (res.flags || []).length ? "" : "none";
      // maps
      const readouts = [];
      VERSIONS.forEach(([version, vlabel], i) => {
        const box = $("#olMap" + i), f = fields(version);
        if (!f) { box.innerHTML = `<div class="empty">No ${vlabel.toLowerCase()} map for this period.</div>`; readouts.push(null); return; }
        const sA2 = TC_sampler(G, sampler(f.a2)), sB3 = TC_sampler(G, sampler(f.b3)), sN3 = TC_sampler(G, sampler(f.n3)), sA3 = TC_sampler(G, sampler(f.a3));
        const sMean = TC_sampler(G, sampler(f.mean));
        const skm = skillMap(version), sSk = skm ? TC_sampler(G, sampler(skm)) : null;
        let sample, color, legend;
        if (st.show === "prob") {
          if (cats() === 3) {
            sample = (la, lo) => {
              const b = sB3(la, lo), n = sN3(la, lo), a = sA3(la, lo);
              if (b == null || n == null || a == null) return null;
              return a >= b && a >= n ? 2000 + a : b >= a && b >= n ? 1000 + b : 3000 + n;
            };
            color = v => { const c = Math.floor(v / 1000), p = v % 1000;
              if (c === 3) return hex(nearColor(p));
              return hex(PAL[st.v][c === 2 ? "above" : "below"][binIdx(p, BINS3)]); };
          } else {
            sample = (la, lo) => { const a = sA2(la, lo); return a == null ? null : a; };
            color = a => a >= 50 ? hex(PAL[st.v].above[binIdx(a, BINS2)]) : hex(PAL[st.v].below[binIdx(100 - a, BINS2)]);
          }
          legend = (svg, x, y, w) => probLegend(svg, x, y, w, cats(), st.v);
        } else if (st.show === "mean") {
          const F = TI.FIELDS[st.v === "t" ? "t" : "p"];
          sample = sMean; color = F.color; legend = null;
        } else {
          sample = sSk; color = skillColor;
          legend = (svg, x, y, w) => skillLegend(svg, x, y, w, cats());
        }
        const fieldForKey = st.show === "mean" ? TI.FIELDS[st.v === "t" ? "t" : "p"] : { color, short: "", ticks: [], tick: () => "", center: 0, lim: 1 };
        const title = st.show === "skill" ? `${vlabel} — past skill (${cats()}-category Heidke)` : vlabel;
        const bw = version === "analog" && res.skill[`${st.period}|analog|${st.v}`] ? res.skill[`${st.period}|analog|${st.v}`].blend_weight : null;
        const sub = `${st.v === "t" ? "Temperature" : "Precipitation"} · ${fmtD(per.start)}–${fmtD(per.end)}` +
          (st.show === "skill" ? ` · ${res.model_period[0]}–${res.model_period[1]} cross-validated` :
           version === "analog" ? ` · ${bw != null ? Math.round(100 * bw) + "% analogs, " + Math.round(100 - 100 * bw) + "% Bering-version outlook" : "blend"} · consensus inputs` :
           st.src !== "consensus" && st.period !== "wk34" ? ` · ${C.models[st.src] ? C.models[st.src].label : st.src} indices` : "");
        if (!sample) { box.innerHTML = `<div class="empty">No skill map available.</div>`; readouts.push(null); return; }
        TI.usMap(box, { title, sub, field: fieldForKey, us, home, sample, color, legend,
          hover: (lat, lon) => {
            const b = sB3(lat, lon), n = sN3(lat, lon), a = sA3(lat, lon), a2 = sA2(lat, lon), m = sMean(lat, lon), k = sSk ? sSk(lat, lon) : null;
            if (a2 == null) return null;
            const mtxt = st.v === "t" ? TI.FIELDS.t.fmt(m) : `${Math.round(m)}% of normal`;
            return `<b>${lat.toFixed(1)}N ${(360 - lon).toFixed(1)}W</b><div>3 categories: below ${Math.round(b)}% · near ${Math.round(n)}% · above ${Math.round(a)}%</div><div>2 categories: above ${Math.round(a2)}% · below ${100 - Math.round(a2)}%</div><div>Expected: ${mtxt}</div>${k != null ? `<div>Past skill (Heidke): ${Math.round(k)}</div>` : ""}`;
          } });
        readouts.push({ version, vlabel, sA2, sB3, sN3, sA3, sMean, sSk, f });
      });
      // summary of historical skill
      const ssum = VERSIONS.map(([v, l]) => { const s = res.skill[`${st.period}|${v}|${st.v}`]; if (!s) return "";
        const extra = v === "analog" ? `blend ${Math.round(100 * s.blend_weight)}% analogs; analogs alone: correlation ${s.analog_only.corr.toFixed(2)}` : `${s.interactions ? "with" : "without"} interaction terms`;
        return `${l}: correlation ${s.corr.toFixed(2)}, Heidke ${Math.round(100 * (cats() === 3 ? s.hss3 : s.hss2))} (US average, ${extra})`; }).filter(Boolean);
      $(".ol-sum").innerHTML = `<b>Past skill for this season and period</b> (each year forecast by a model trained on the other years): ${ssum.join(" · ")}. Heidke 0 = no better than chance, 100 = perfect.` +
        (anyMap && anyMap.spread > 0 ? ` Models disagree by about ${st.v === "t" ? anyMap.spread.toFixed(1) + "°F" : "some"} on average; that spread is folded into the probabilities.` : "");
      table(readouts);
      inputs();
    }

    function catText(r, la, lo) {
      if (cats() === 3) {
        const b = r.sB3(la, lo), n = r.sN3(la, lo), a = r.sA3(la, lo);
        if (b == null) return ["—", ""];
        const [lab, p, pal] = a >= b && a >= n ? ["Above", a, PAL[st.v].above] : b >= a && b >= n ? ["Below", b, PAL[st.v].below] : ["Near", n, PAL.near];
        const c = lab === "Near" ? nearColor(p) : pal[binIdx(p, BINS3)];
        return [`${lab} ${Math.round(p)}%`, c];
      }
      const a = r.sA2(la, lo); if (a == null) return ["—", ""];
      return a >= 50 ? [`Above ${Math.round(a)}%`, PAL[st.v].above[binIdx(a, BINS2)]] : [`Below ${Math.round(100 - a)}%`, PAL[st.v].below[binIdx(100 - a, BINS2)]];
    }
    function table(readouts) {
      const rows = [{ name: home.name, pts: [[home.lat, lon360(home.lon)]], pt: true }].concat(((sk && sk.regions) || []).map(r => {
        const pts = []; for (let la = r.lat[0]; la <= r.lat[1]; la += 1) for (let lo = r.lon[0]; lo <= r.lon[1]; lo += 1) pts.push([la, lo]);
        return { name: r.name, pts };
      }));
      const avgAt = (r, pts) => {                    // average the probabilities over the region, then classify
        const acc = { sA2: [], sB3: [], sN3: [], sA3: [], sMean: [] };
        for (const [la, lo] of pts) for (const k in acc) { const v = r[k](la, lo); if (v != null) acc[k].push(v); }
        const m = k => acc[k].length ? acc[k].reduce((a, b) => a + b, 0) / acc[k].length : null;
        const fake = { sA2: () => m("sA2"), sB3: () => m("sB3"), sN3: () => m("sN3"), sA3: () => m("sA3") };
        return [catText(fake, 0, 0), m("sMean")];
      };
      const head = `<tr><th></th>${readouts.map(r => r ? `<th>${r.vlabel.replace("Teleconnections + Bering Sea Rule", "+ Bering Sea Rule").replace("Teleconnections + Analogs", "+ Analogs")}</th>` : "").join("")}</tr>`;
      $("#olTab").innerHTML = head + rows.map(row => `<tr class="${row.pt ? "pt" : ""}"><td>${row.pt ? "◉ " : ""}${TI.esc(row.name)}</td>${readouts.map(r => {
        if (!r) return "";
        const [[t, c], m] = avgAt(r, row.pts);
        const mt = m == null ? "" : st.v === "t" ? ` <span>${TI.FIELDS.t.fmt(m)}</span>` : ` <span>${Math.round(m)}%</span>`;
        return `<td style="background:${c || "#fff"}">${t}${mt}</td>`;
      }).join("")}</tr>`).join("");
    }
    function berDates() {
      const per = res.periods[st.period], sh = d => { const x = new Date(d + "T00:00:00Z"); x.setUTCDate(x.getUTCDate() - 18); return x.toISOString().slice(0, 10); };
      return `${fmtD(sh(per.start))}–${fmtD(sh(per.end))}`;
    }
    function inputs() {
      const inp = res.inputs[st.period]; if (!inp) { $("#olInputs").innerHTML = ""; return; }
      const fmt = v => v == null ? "—" : (v > 0 ? "+" : "") + v.toFixed(1);
      const pre = inp.precursors;
      const amp = Math.hypot(pre.rmm1, pre.rmm2), ph = TC.LAYOUTS.mjo.phaseOf(pre.rmm1, pre.rmm2);
      const gamp = Math.hypot(pre.gwox, pre.gwoy), gph = TC.LAYOUTS.gwo.phaseOf(pre.gwox, pre.gwoy);
      const srcRows = Object.entries(inp.patterns).map(([s, v]) => `<tr><td>${s === "observed" ? "Observed (5-day mean)" : (C.models[s] ? C.models[s].label : s)} ${res.runs[s] ? `<span>${res.runs[s].slice(8, 10)}Z</span>` : ""}</td>${["nao", "ao", "pna", "epo", "aam"].map(k => `<td>${fmt(v[k])}</td>`).join("")}</tr>`).join("");
      $("#olInputs").innerHTML = `<table class="ol-tab ol-in"><tr><th>${st.period === "wk34" ? "Observed patterns" : "Forecast mean over the period"}</th><th>NAO</th><th>AO</th><th>PNA</th><th>EPO</th><th>AAM</th></tr>${srcRows}</table>
        <p class="ol-pre">At issue time: MJO ${amp >= 1 ? `phase ${ph}` : "weak"} (amplitude ${amp.toFixed(1)}) · GWO ${gamp >= 1 ? `phase ${gph}` : "weak"} (${gamp.toFixed(1)}) · ONI ${fmt(pre.oni)}${res.enso ? ` (${res.enso.season} ${res.enso.year})` : ""} · Bering Sea index ${fmt(inp.bering)}σ (mean over ${berDates()}, 18 days before the period)${(res.missing_inputs || []).length ? ` · <span class="warn">missing: ${res.missing_inputs.join(", ")} (treated as neutral)</span>` : ""}</p>`;
    }
    $("#olAbout").innerHTML = `<p><b>What it is.</b> A statistical outlook built from the teleconnections alone. For every US grid cell, season and period, a regression learned from ${res.model_period[0]}–${res.model_period[1]} how US temperature and precipitation relate to the NAO, AO, PNA, EPO and AAM during the period, the MJO and GWO state and ENSO at issue time, and (right-hand map) the Bering Sea index 18 days earlier. ENSO combinations with the MJO and GWO, and a few pattern pairs (AO×PNA, NAO×PNA, EPO×PNA), are included only where they improved past forecasts. The fit is regularized so overlapping indices are not double-counted.</p>
      <p><b>Where the inputs come from.</b> For 6–10 and 8–14 days each model's own index forecasts are plugged in, giving one outlook per model; the consensus averages them and widens the probabilities where they disagree. Week 3–4 is beyond the index forecasts, so it uses only what is known at issue time (recent patterns, MJO, GWO, ENSO, AAM, Bering index) and is usually weaker.</p>
      <p><b>Probabilities.</b> Shown like CPC's outlooks, in three categories (below, near, above normal; equal chances = 33% each) or two (above or below the median; equal chances = 50%). The probabilities come from the regression's past errors at each grid point plus the spread between models. Every tilt is colored; the palest shades are weak leans.</p>
      <p><b>Past skill.</b> Each year from ${res.model_period[0]}–${res.model_period[1]} was forecast by a model trained on the other years, using the observed indices (so real forecasts, which depend on how good the model index forecasts are, will score somewhat lower). Heidke skill: 0 = no better than chance, 100 = perfect. Temperature is detrended, so it does not include the warming trend.</p>
      <p><b>Analogs (third map).</b> The same inputs (the consensus of the models) are compared with every day from ${res.model_period[0]}–${res.model_period[1]} in the same season. The closest past days (at most three from any one year) are averaged — what actually happened after them — and blended with the Bering-version outlook. How much weight the analogs get was chosen by testing each blend on past years; a blend of 0% means the analogs did not add anything for that season and period. The ranked analogs and their maps are on the <b>Analogs</b> tab.</p>
      <p><b>Calibration (next step).</b> Each outlook is archived; once observations for its period are in, it will be scored and the probabilities adjusted if they prove too sharp or too timid.</p>`;
    draw();
  }

  function nearColor(p) { return p < 40 ? "#f6f6f6" : PAL.near[Math.min(2, Math.floor((p - 40) / 10))]; }
  function TC_sampler(G, full) { return window.TeleMaps.gridSampler(G.meta, full); }
  function skillColor(v) {
    if (v == null) return [255, 255, 255];
    if (v <= 0) { const t = Math.min(1, -v / 30); return [255 - 70 * t, 255 - 70 * t, 255 - 40 * t]; }
    const t = Math.min(1, v / 40); return [255 - 200 * t, 255 - 90 * t, 255 - 180 * t];
  }
  function probLegend(svg, x, y, w, cats, v) {
    const sw = 30, h = 11;
    let cx = x + 8;
    const block = (label, pal, bins, rev) => {
      text(svg, cx, y + 9, label, { "font-size": 11.5, fill: "#333", "font-weight": 700 });
      cx += label.length * 6.5 + 6;
      const cols = rev ? pal.slice().reverse() : pal, labs = rev ? bins.slice().reverse() : bins;
      cols.forEach((c, i) => {
        el("rect", { x: cx + i * sw, y, width: sw, height: h, fill: c, stroke: "#999", "stroke-width": 0.4 }, svg);
        text(svg, cx + i * sw + (rev ? sw : 0), y + h + 12, String(labs[i]), { "font-size": 10, "text-anchor": "middle", fill: "#444" });
      });
      cx += cols.length * sw + 14;
    };
    const bins = cats === 3 ? BINS3 : BINS2;
    block(v === "t" ? "Below" : "Drier", PAL[v].below, bins, true);
    if (cats === 3) block("Near", PAL.near, [40, 50, 60], false);
    block(v === "t" ? "Above" : "Wetter", PAL[v].above, bins, false);
    text(svg, cx - 4, y + 9, "% chance", { "font-size": 11, fill: "#555" });
  }
  function skillLegend(svg, x, y, w, cats) {
    const vals = [-30, -15, 0, 10, 20, 30, 40], sw = 46;
    text(svg, x + 8, y + 9, `Heidke skill (${cats} categories)`, { "font-size": 11.5, fill: "#333", "font-weight": 700 });
    vals.forEach((v, i) => {
      const c = skillColor(v);
      el("rect", { x: x + 200 + i * sw, y, width: sw, height: 11, fill: `rgb(${c.map(Math.round).join(",")})`, stroke: "#999", "stroke-width": 0.4 }, svg);
      text(svg, x + 200 + i * sw + sw / 2, y + 23, String(v), { "font-size": 10, "text-anchor": "middle", fill: "#444" });
    });
    text(svg, x + 200 + vals.length * sw + 8, y + 9, "0 = chance · 100 = perfect", { "font-size": 11, fill: "#555" });
  }

  window.TeleOutlook = { render };
})();
