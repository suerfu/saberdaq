// saberdaq web viewer: the page's logic.
//
// The server (saberview/webapp.py) does the analysis and sends each waveform as a Plotly
// figure with the info text. This script asks for the event and channel to show, draws the
// figure, keeps the display options (in the browser's localStorage), edits the analysis
// settings, and listens to /api/updates for news: new live events, changed settings, another
// file opened by somebody else.

"use strict";

const $ = (id) => document.getElementById(id);

const DISPLAY_DEFAULTS = { subtract: false, integral: true, us: true, log: false, legend: true };
const STORE = "saberview.display";

const state = {
  k: 0,                 // position of the event shown (live: in the recent events)
  key: null,            // [board, channel] shown
  n: 0,                 // number of events available
  live: false,
  dropped: 0,           // live: events pushed out of the server's history so far
  sourceName: null,
  sourceId: null,       // changes whenever a file or live connection is opened or closed
  settingsVersion: null,
  lastMessage: "",      // last message of the server shown in the status line
  display: loadDisplay(),
  modules: null,        // from /api/state
  module: null,         // module whose settings are shown
  loading: false,       // an event request is under way
  pending: false,       // another one was asked for meanwhile
  lastEvent: null,
};

// ---- small helpers ------------------------------------------------------------------------

function loadDisplay() {
  try {
    return Object.assign({}, DISPLAY_DEFAULTS, JSON.parse(localStorage.getItem(STORE) || "{}"));
  } catch (e) {
    return Object.assign({}, DISPLAY_DEFAULTS);
  }
}

function saveDisplay() {
  try { localStorage.setItem(STORE, JSON.stringify(state.display)); } catch (e) { /* ignore */ }
}

function status(text) {
  $("status").textContent = text || "";
}

function message(text) {
  const m = $("plot-message");
  m.textContent = text || "";
  m.hidden = !text;
}

async function getJSON(url) {
  const r = await fetch(url, { cache: "no-store" });
  const data = await r.json().catch(() => ({ error: `HTTP ${r.status}` }));
  if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
  return data;
}

async function postJSON(url, body) {
  const r = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  const data = await r.json().catch(() => ({ error: `HTTP ${r.status}` }));
  if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
  return data;
}

function eventQuery(k) {
  const q = new URLSearchParams({ k: String(k), dropped: String(state.dropped) });
  if (state.key) {
    q.set("board", state.key[0]);
    q.set("channel", state.key[1]);
  }
  for (const [name, on] of Object.entries(state.display)) q.set(name, on ? "1" : "0");
  return q.toString();
}

function el(tag, attrs, text) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v !== undefined && v !== null) e.setAttribute(k, v);
  }
  if (text !== undefined) e.textContent = text;
  return e;
}

// ---- the event ----------------------------------------------------------------------------

// Asks for event state.k (-1: the newest). Requests made while one is under way are merged
// into one that follows it, so that fast key repeats or live updates do not pile up.
async function loadEvent() {
  if (state.loading) {
    state.pending = true;
    return;
  }
  if (!state.sourceName) {
    clearPlot("open a file or connect to a running DAQ");
    return;
  }
  state.loading = true;
  const k = followOn() ? -1 : state.k;
  try {
    const ev = await getJSON("/api/event?" + eventQuery(k));
    showEvent(ev);
  } catch (e) {
    clearPlot(e.message === "no events yet" ? "waiting for events..." : e.message);
  } finally {
    state.loading = false;
    if (state.pending) {
      state.pending = false;
      loadEvent();
    }
  }
}

function showEvent(ev) {
  state.lastEvent = ev;
  state.k = ev.k;
  state.n = ev.n;
  state.key = ev.key;
  state.dropped = ev.dropped;
  message("");

  // the zoom is kept while stepping through the events of a channel (uirevision)
  const d = state.display;
  const fig = ev.figure;
  const layout = Object.assign({}, fig.layout, {
    uirevision: [ev.key.join(":"), d.log, d.us, d.subtract].join("|"),
    margin: { l: 70, r: 80, t: 40, b: 50 },
    hovermode: "closest",
    font: { size: 12 },
  });
  Plotly.react("plot", fig.data, layout, {
    responsive: true, displaylogo: false,
    modeBarButtonsToRemove: ["lasso2d", "select2d"],
    toImageButtonOptions: { filename: `event${ev.index}_b${ev.key[0]}_ch${ev.key[1]}` },
  });

  let info = ev.info;
  if (fig.skipped && fig.skipped.length) {
    info += `\n\n(not shown in the browser: ${fig.skipped.join(", ")})`;
  }
  $("info").textContent = info;

  // navigation
  $("k").value = ev.k;
  $("k").max = Math.max(0, ev.n - 1);
  $("of").textContent = ev.live ? `of ${ev.n} recent  (event ${ev.index})` : `of ${ev.n - 1}`;
  fillChannels(ev.keys, ev.key);
  const errs = Object.entries(ev.errors || {}).map(([n, e]) => `${n}: ${e}`);
  if (errs.length) status("module errors: " + errs.join("; "));
}

function clearPlot(text) {
  Plotly.purge("plot");
  message(text);
  $("info").textContent = "";
  $("of").textContent = "";
  $("channel").innerHTML = "";
}

function fillChannels(keys, key) {
  const sel = $("channel");
  const want = keys.map((c) => `${c.board}:${c.channel}`).join(",");
  if (sel.dataset.keys !== want) {
    sel.innerHTML = "";
    for (const c of keys) {
      const label = `board ${c.board} ch ${c.channel}` + (c.label ? `  (${c.label})` : "");
      sel.appendChild(el("option", { value: `${c.board}:${c.channel}` }, label));
    }
    sel.dataset.keys = want;
  }
  sel.value = key.join(":");
}

function followOn() {
  return state.live && $("follow").checked;
}

function go(k) {
  if (!state.n) return;
  $("follow").checked = false;
  state.k = Math.max(0, Math.min(k, state.n - 1));
  loadEvent();
}

function stepChannel(step) {
  const sel = $("channel");
  if (!sel.options.length) return;
  const i = (sel.selectedIndex + step + sel.options.length) % sel.options.length;
  sel.selectedIndex = i;
  state.key = sel.value.split(":").map(Number);
  loadEvent();
}

// ---- the source and the server's news ------------------------------------------------------

async function loadState() {
  const s = await getJSON("/api/state");
  $("live-address").placeholder = s.live_default;
  fillFiles(s.files, s.open);
  showModules(s.modules);
  applyNews(s.news, true);
}

function fillFiles(files, open) {
  const sel = $("file-select");
  sel.innerHTML = "";
  sel.appendChild(el("option", { value: "" }, files.length ? "— choose a file —" :
    "— no data folders given —"));
  const groups = new Map();
  for (const f of files) {
    const g = f.folder || "files";
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push(f);
  }
  for (const [name, list] of groups) {
    const og = el("optgroup", { label: name });
    for (const f of list) {
      const mb = (f.size / 1e6).toFixed(1);
      og.appendChild(el("option", { value: f.path }, `${f.name}  (${mb} MB)`));
    }
    sel.appendChild(og);
  }
  sel.value = open || "";
}

// News from the server (/api/updates, or the answer to a change made here).
function applyNews(news, fromState) {
  const src = news.source;
  const name = src ? src.name : null;
  const sourceChanged = (src ? src.id : null) !== state.sourceId;
  const settingsChanged = state.settingsVersion !== null &&
    news.settings !== state.settingsVersion;
  state.settingsVersion = news.settings;
  if (news.message && news.message !== state.lastMessage) {   // show each message once
    state.lastMessage = news.message;
    status(news.message);
  }

  $("source-name").textContent = src ? src.describe : "";
  state.live = !!(src && src.live);
  $("follow-box").hidden = !state.live;
  $("k-label").textContent = state.live ? "recent" : "event";

  if (sourceChanged) {
    state.sourceName = name;
    state.sourceId = src ? src.id : null;
    state.k = 0;
    state.n = src ? src.n : 0;
    state.dropped = src ? src.dropped : 0;
    if (state.live) $("follow").checked = true;
    if (!fromState) loadState();        // the list of files marks the file open
    loadMetadata();
    loadEvent();
    return;
  }
  if (!src) return;

  if (settingsChanged && !fromState) {
    getJSON("/api/state").then((s) => showModules(s.modules)).catch(() => {});
  }
  if (state.live) {
    // the history moved: keep showing the same event when not following
    const moved = src.dropped - state.dropped;
    state.dropped = src.dropped;
    state.n = src.n;
    if (!followOn() && moved > 0) {
      state.k = Math.max(0, state.k - moved);
      $("k").value = state.k;
    }
    $("of").textContent = `of ${src.n} recent`;
    if (followOn() || settingsChanged) loadEvent();
  } else if (settingsChanged) {
    loadEvent();
  }
}

function listen() {
  const es = new EventSource("/api/updates");
  es.onopen = () => { $("connection").className = "dot ok"; };
  es.onmessage = (m) => {
    try { applyNews(JSON.parse(m.data), false); } catch (e) { console.error(e); }
  };
  es.onerror = () => {
    $("connection").className = "dot bad";
    status("lost the connection to the viewer server; retrying...");
  };
}

async function loadMetadata() {
  const box = $("metadata");
  box.innerHTML = "";
  if (!state.sourceName) return;
  try {
    const sections = await getJSON("/api/metadata");
    for (const s of sections) {
      box.appendChild(el("h4", {}, s.section));
      const table = el("table");
      for (const [k, v] of s.items) {
        const tr = el("tr");
        tr.appendChild(el("td", {}, k));
        tr.appendChild(el("td", {}, v));
        table.appendChild(tr);
      }
      box.appendChild(table);
    }
  } catch (e) {
    box.textContent = e.message;
  }
}

// ---- analysis settings ----------------------------------------------------------------------

function showModules(m) {
  state.modules = m;

  const finder = $("finder");
  finder.innerHTML = "";
  for (const n of m.finders) finder.appendChild(el("option", { value: n }, n));
  finder.value = m.finder;

  const box = $("overlays");
  box.innerHTML = "";
  for (const o of m.overlays) {
    const label = el("label");
    const cb = el("input", { type: "checkbox" });
    cb.checked = o.enabled;
    cb.addEventListener("change", () => changeModule({ action: "overlay", name: o.name,
                                                        on: cb.checked }));
    label.appendChild(cb);
    label.appendChild(document.createTextNode(" " + o.name));
    box.appendChild(label);
  }

  const sel = $("module");
  sel.innerHTML = "";
  for (const [kind, names] of [["finders", m.finders],
                               ["overlays", m.overlays.map((o) => o.name)]]) {
    const og = el("optgroup", { label: kind });
    for (const n of names) og.appendChild(el("option", { value: n }, n));
    sel.appendChild(og);
  }
  if (!state.module || !(state.module in m.modules)) state.module = m.finder;
  sel.value = state.module;
  showParams();

  $("module-errors").textContent = (m.errors || []).join("\n");
}

function showParams() {
  const mod = state.modules && state.modules.modules[state.module];
  const form = $("params");
  form.innerHTML = "";
  $("param-error").textContent = "";
  if (!mod) return;
  $("module-description").textContent = mod.description +
    (mod.source && mod.source !== "built-in" ? `  [${mod.source}]` : "");

  for (const p of mod.params) {
    const id = "param-" + p.name;
    const label = el("label", { for: id, title: p.help }, p.name);
    if (JSON.stringify(p.value) !== JSON.stringify(p.default)) label.className = "changed";
    let input;
    if (p.type === "bool") {
      input = el("input", { type: "checkbox", id });
      input.checked = !!p.value;
      input.addEventListener("change", () => setParam(p, input.checked, input));
    } else if (p.choices) {
      input = el("select", { id });
      for (const c of p.choices) input.appendChild(el("option", { value: String(c) }, String(c)));
      input.value = String(p.value);
      input.addEventListener("change", () => setParam(p, input.value, input));
    } else {
      input = el("input", { type: "text", id, value: String(p.value), title: p.help });
      input.addEventListener("change", () => setParam(p, input.value, input));
      input.addEventListener("keydown", (e) => { if (e.key === "Enter") e.preventDefault(); });
    }
    form.appendChild(label);
    form.appendChild(input);
  }
}

async function setParam(p, value, input) {
  input.classList.remove("bad");
  const ok = await changeModule({ action: "param", name: state.module, param: p.name, value });
  if (!ok) input.classList.add("bad");
}

async function changeModule(req) {
  $("param-error").textContent = "";
  try {
    const m = await postJSON("/api/module", req);
    showModules(m);
    loadEvent();
    return true;
  } catch (e) {
    $("param-error").textContent = e.message;
    return false;
  }
}

// ---- controls -------------------------------------------------------------------------------

function setDisplay(name, on) {
  state.display[name] = on;
  saveDisplay();
  for (const cb of document.querySelectorAll("[data-display]")) {
    cb.checked = !!state.display[cb.dataset.display];
  }
  loadEvent();
}

function savePNG() {
  if (!state.sourceName || !state.lastEvent) return;
  const a = el("a", { href: "/api/report.png?" + eventQuery(state.k),
                      download: `event${state.lastEvent.index}.png` });
  document.body.appendChild(a);
  a.click();
  a.remove();
}

function setup() {
  // display options
  for (const cb of document.querySelectorAll("[data-display]")) {
    cb.checked = !!state.display[cb.dataset.display];
    cb.addEventListener("change", () => setDisplay(cb.dataset.display, cb.checked));
  }

  // navigation
  $("first").addEventListener("click", () => go(0));
  $("prev").addEventListener("click", () => go(state.k - 1));
  $("next").addEventListener("click", () => go(state.k + 1));
  $("last").addEventListener("click", () => go(state.n - 1));
  $("k").addEventListener("change", () => go(parseInt($("k").value, 10) || 0));
  $("follow").addEventListener("change", () => loadEvent());
  $("channel").addEventListener("change", () => {
    state.key = $("channel").value.split(":").map(Number);
    loadEvent();
  });
  $("save-png").addEventListener("click", (e) => { e.preventDefault(); savePNG(); });

  // source
  $("file-select").addEventListener("change", async () => {
    const path = $("file-select").value;
    if (!path) return;
    try { applyNews(await postJSON("/api/open", { path }), false); }
    catch (e) { status(e.message); }
  });
  $("live-connect").addEventListener("click", async () => {
    try { applyNews(await postJSON("/api/live", { address: $("live-address").value.trim() }),
                    false); }
    catch (e) { status(e.message); }
  });
  $("close-source").addEventListener("click", async () => {
    try { applyNews(await postJSON("/api/close", {}), false); }
    catch (e) { status(e.message); }
  });

  // analysis
  $("finder").addEventListener("change", () => {
    state.module = $("finder").value;
    changeModule({ action: "finder", name: $("finder").value });
  });
  $("module").addEventListener("change", () => {
    state.module = $("module").value;
    showParams();
  });
  $("reset-module").addEventListener("click", () => {
    if (state.module) changeModule({ action: "reset", name: state.module });
  });
  $("params").addEventListener("submit", (e) => e.preventDefault());

  // tabs
  for (const b of document.querySelectorAll(".tabs button")) {
    b.addEventListener("click", () => {
      for (const x of document.querySelectorAll(".tabs button")) x.classList.remove("active");
      for (const x of document.querySelectorAll(".tab")) x.classList.remove("active");
      b.classList.add("active");
      $("tab-" + b.dataset.tab).classList.add("active");
      if (b.dataset.tab === "file") loadMetadata();
    });
  }

  document.addEventListener("keydown", onKey);
}

function onKey(e) {
  const t = e.target;
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (t && (t.tagName === "INPUT" || t.tagName === "SELECT" || t.tagName === "TEXTAREA")) return;
  const keys = {
    ArrowRight: () => go(state.k + 1), n: () => go(state.k + 1),
    ArrowLeft: () => go(state.k - 1), p: () => go(state.k - 1),
    ArrowDown: () => stepChannel(1), ArrowUp: () => stepChannel(-1),
    Home: () => go(0), End: () => go(state.n - 1),
    g: () => { $("k").focus(); $("k").select(); },
    f: () => { if (state.live) { $("follow").checked = !$("follow").checked; loadEvent(); } },
    b: () => setDisplay("subtract", !state.display.subtract),
    i: () => setDisplay("integral", !state.display.integral),
    t: () => setDisplay("us", !state.display.us),
    l: () => setDisplay("log", !state.display.log),
    s: () => savePNG(),
  };
  const fn = keys[e.key];
  if (fn) {
    e.preventDefault();
    fn();
  }
}

setup();
loadState().then(listen).catch((e) => {
  status("cannot reach the viewer server: " + e.message);
  $("connection").className = "dot bad";
});
