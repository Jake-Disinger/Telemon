/* Location picker: choose a County Warning Area (any NWS office ID, like the other pages)
   and then a town inside it. The town becomes the point read out on the composite and
   outlook maps (TELE_CONFIG.home) and the CWA is outlined on those maps.

   CWA boundaries come from the NWS reference map service (the same one the SPC
   mesoanalysis page uses); towns are the GeoNames / US Cities lists in geo/.
   Exposes window.TeleLocation = { mount, outline, hashPart, fromHash, current }. */
(function () {
  "use strict";
  const C = window.TELE_CONFIG;
  const REF = "https://mapservices.weather.noaa.gov/static/rest/services/nws_reference_maps/nws_reference_map/MapServer/1/query";
  const KEY = "tele-location";
  const BIG = 5000;                 // towns at or above this population are listed first

  // CONUS forecast offices (the composite and outlook maps cover the lower 48)
  const WFOS = ("ABQ ABR AKQ ALY AMA APX ARX BGM BIS BMX BOI BOU BOX BRO BTV BUF BYZ CAE CAR CHS CLE CRP CTP CYS " +
    "DDC DLH DMX DTX DVN EAX EKA EPZ EWX FFC FGF FGZ FSD FWD GGW GID GJT GLD GRB GRR GSP GYX HGX HNX HUN ICT ILM ILN " +
    "ILX IND IWX JAN JAX JKL KEY LBF LCH LIX LKN LMK LOT LOX LSX LUB LWX LZK MAF MEG MFL MFR MHX MKX MLB MOB MPX MQT " +
    "MRX MSO MTR OAX OHX OKX OTX OUN PAH PBZ PDT PHI PIH PQR PSR PUB RAH REV RIW RLX RNK SEW SGF SGX SHV SJT SLC STO " +
    "TAE TBW TFX TOP TSA TWC UNR VEF").split(" ");

  const dflt = C.home || { name: "Jackson, KY", lat: 37.59, lon: -83.32 };
  let cur = load();                  // { wfo, name, st, lat, lon }
  let rings = null;                  // outline of the current CWA, [[lon, lat], ...] rings
  let townsP = null;                 // promise of the combined town list
  const cwaCache = {};
  applyHome();

  function load() {
    try {
      const v = JSON.parse(localStorage.getItem(KEY) || "null");
      if (v && /^[A-Z]{3}$/.test(v.wfo) && isFinite(v.lat) && isFinite(v.lon)) return v;
    } catch (e) { /* storage off */ }
    const [name, st] = dflt.name.split(/,\s*/);
    return { wfo: (C.homeWfo || "JKL"), name, st: st || "", lat: dflt.lat, lon: dflt.lon };
  }
  function save() { try { localStorage.setItem(KEY, JSON.stringify(cur)); } catch (e) { /* storage off */ } }
  function label(t) { return t.st ? `${t.name}, ${t.st}` : t.name; }
  function applyHome() { C.home = { name: label(cur), lat: cur.lat, lon: cur.lon, wfo: cur.wfo }; }

  /* ---------- data ---------------------------------------------------------- */
  function towns() {
    if (!townsP) townsP = Promise.all([
      fetch("geo/places_us.json").then(r => r.ok ? r.json() : []).catch(() => []),
      fetch("geo/towns_us.json").then(r => r.ok ? r.json() : []).catch(() => [])
    ]).then(([a, b]) => {
      const seen = new Set(), out = [];
      for (const p of a) { seen.add(p[0] + "|" + p[1]); out.push({ name: p[0], st: p[1], lat: p[2], lon: p[3], pop: p[4] || 0 }); }
      for (const p of b) if (!seen.has(p[0] + "|" + p[1])) out.push({ name: p[0], st: p[1], lat: p[2], lon: p[3], pop: 0 });
      return out;
    });
    return townsP;
  }
  function cwa(wfo) {
    if (cwaCache[wfo]) return cwaCache[wfo];
    try {                                              // boundaries rarely change: keep them
      const v = JSON.parse(localStorage.getItem("tele-cwa-" + wfo) || "null");
      if (v && v.length) return (cwaCache[wfo] = Promise.resolve(v));
    } catch (e) { /* storage off */ }
    const q = new URLSearchParams({ where: `wfo='${wfo}'`, outFields: "wfo", returnGeometry: "true", outSR: "4326",
                                    maxAllowableOffset: "0.01", geometryPrecision: "3", f: "json" });
    cwaCache[wfo] = fetch(`${REF}?${q}`).then(r => { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); }).then(d => {
      const rs = [];
      (d.features || []).forEach(f => { if (f.geometry && f.geometry.rings) rs.push(...f.geometry.rings); });
      if (!rs.length) throw new Error(`no office called ${wfo}`);
      try { localStorage.setItem("tele-cwa-" + wfo, JSON.stringify(rs)); } catch (e) { /* full or off */ }
      return rs;
    }).catch(e => { delete cwaCache[wfo]; throw e; });
    return cwaCache[wfo];
  }
  function inside(lon, lat, rs) {                      // even-odd over all rings (holes too)
    let c = false;
    for (const r of rs) for (let i = 0, j = r.length - 1; i < r.length; j = i++) {
      const [xi, yi] = r[i], [xj, yj] = r[j];
      if ((yi > lat) !== (yj > lat) && lon < (xj - xi) * (lat - yi) / (yj - yi) + xi) c = !c;
    }
    return c;
  }
  function bbox(rs) {
    let a = Infinity, b = Infinity, c = -Infinity, d = -Infinity;
    rs.forEach(r => r.forEach(([x, y]) => { a = Math.min(a, x); c = Math.max(c, x); b = Math.min(b, y); d = Math.max(d, y); }));
    return { xmin: a, ymin: b, xmax: c, ymax: d };
  }
  const km = (a, b) => 6371 * Math.acos(Math.min(1, Math.sin(a.lat * Math.PI / 180) * Math.sin(b.lat * Math.PI / 180) +
    Math.cos(a.lat * Math.PI / 180) * Math.cos(b.lat * Math.PI / 180) * Math.cos((a.lon - b.lon) * Math.PI / 180)));

  async function townsIn(wfo) {
    const all = await towns();
    try {
      const rs = await cwa(wfo), e = bbox(rs);
      const list = all.filter(t => t.lon >= e.xmin && t.lon <= e.xmax && t.lat >= e.ymin && t.lat <= e.ymax && inside(t.lon, t.lat, rs));
      return { rs, list, note: "" };
    } catch (err) {                                    // boundary service down: fall back to a radius
      const list = all.filter(t => km(t, cur) <= 120);
      return { rs: null, list, note: `Couldn't load the ${wfo} boundary (${err.message}); listing towns within 120 km of ${label(cur)}.` };
    }
  }

  /* ---------- UI ------------------------------------------------------------- */
  let onChange = () => {}, bar = null;
  function mount(el, changed) {
    onChange = changed || onChange;
    if (bar === el && el.childElementCount) return refresh();
    bar = el;
    el.innerHTML = `<div class="ctl"><span class="lab">CWA</span>
        <input type="text" id="locWfo" class="loc-wfo" maxlength="3" list="locWfoList" value="${cur.wfo}"
               title="Any NWS office ID (e.g. JKL, LMK, OUN). Press Enter.">
        <datalist id="locWfoList">${WFOS.map(w => `<option value="${w}">`).join("")}</datalist></div>
      <div class="ctl"><span class="lab">Town</span><select id="locTown" class="loc-town"><option>Loading…</option></select></div>
      <span class="loc-note" id="locNote"></span>`;
    const w = el.querySelector("#locWfo");
    const go = () => {
      const v = w.value.trim().toUpperCase();
      if (!/^[A-Z]{3}$/.test(v)) { w.value = cur.wfo; return; }
      if (v !== cur.wfo) setWfo(v);
    };
    w.addEventListener("change", go);
    w.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); go(); w.blur(); } });
    el.querySelector("#locTown").addEventListener("change", e => {
      const t = list[+e.target.value];
      if (!t) return;
      cur = { wfo: cur.wfo, name: t.name, st: t.st, lat: t.lat, lon: t.lon };
      save(); applyHome(); onChange();
    });
    return refresh();
  }
  let list = [];
  async function setWfo(wfo) {
    const prev = cur.wfo;
    cur = Object.assign({}, cur, { wfo });
    const ok = await refresh(true);
    if (!ok) { cur.wfo = prev; const w = bar && bar.querySelector("#locWfo"); if (w) w.value = prev; return; }
    save(); applyHome(); onChange();
  }
  // Fill the town menu for cur.wfo. With pickNew, move to the biggest town if the current
  // one is outside the new CWA. Returns false if the office has no towns.
  async function refresh(pickNew) {
    if (!bar) return true;
    const sel = bar.querySelector("#locTown"), note = bar.querySelector("#locNote");
    sel.disabled = true; note.textContent = `Loading ${cur.wfo}…`;
    const r = await townsIn(cur.wfo);
    if (!r.list.length) { note.textContent = `No towns found for ${cur.wfo}.`; sel.disabled = false; return false; }
    rings = r.rs;
    const big = r.list.filter(t => t.pop >= BIG).sort((a, b) => b.pop - a.pop);
    const rest = r.list.slice().sort((a, b) => a.name.localeCompare(b.name) || a.st.localeCompare(b.st));
    list = big.concat(rest);
    let i = list.findIndex(t => t.name === cur.name && t.st === cur.st && Math.abs(t.lat - cur.lat) < 0.05 && Math.abs(t.lon - cur.lon) < 0.05);
    if (i < 0 && pickNew) {
      const top = r.list.slice().sort((a, b) => b.pop - a.pop)[0];
      i = list.indexOf(top);
      cur = { wfo: cur.wfo, name: top.name, st: top.st, lat: top.lat, lon: top.lon };
    }
    const opt = (t, k) => `<option value="${k}"${k === i ? " selected" : ""}>${esc(label(t))}${t.pop >= BIG ? ` (${t.pop.toLocaleString()})` : ""}</option>`;
    sel.innerHTML = (big.length ? `<optgroup label="Largest towns">${big.map((t, k) => opt(t, k)).join("")}</optgroup>` : "") +
      `<optgroup label="All towns, A–Z">${rest.map((t, k) => opt(t, k + big.length)).join("")}</optgroup>`;
    if (i < 0) sel.insertAdjacentHTML("afterbegin", `<option value="" selected>${esc(label(cur))}</option>`);
    sel.disabled = false;
    note.textContent = r.note || `${r.list.length} towns in the ${cur.wfo} CWA`;
    return true;
  }
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  /* ---------- hash ------------------------------------------------------------ */
  function hashPart() { return `&cwa=${cur.wfo}&town=${encodeURIComponent(cur.name + "|" + cur.st + "|" + cur.lat.toFixed(3) + "|" + cur.lon.toFixed(3))}`; }
  function fromHash(p) {
    const w = (p.get("cwa") || "").toUpperCase(), t = (p.get("town") || "").split("|");
    if (/^[A-Z]{3}$/.test(w) && t.length === 4 && isFinite(+t[2]) && isFinite(+t[3])) {
      if (w !== cur.wfo) { rings = null; cwa(w).then(rs => { if (cur.wfo === w) rings = rs; }).catch(() => {}); }
      cur = { wfo: w, name: t[0], st: t[1], lat: +t[2], lon: +t[3] };
      applyHome();
    }
  }

  // Outline for the maps, only once it belongs to the current office.
  function outline() { return rings; }
  if (!rings) cwa(cur.wfo).then(rs => { rings = rs; }).catch(() => {});

  window.TeleLocation = { mount, outline, hashPart, fromHash, current: () => Object.assign({}, cur) };
})();
