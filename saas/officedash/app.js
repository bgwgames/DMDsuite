/**
 * OFFICEdash - the customer dashboard (decision D22).
 *
 * ONE shell renders EVERY office. It knows nothing about any particular
 * business: the office name, the installed plugins and every page come
 * from the engine's JSON door (D9). Install a plugin and its page appears
 * here with no change to this file - that is what "takes plugins well"
 * means, and it is proven by the door contract check in the suite.
 *
 * Rules this client keeps:
 *   - it talks to the engine ONLY through the JSON door (/api/*);
 *   - the session token lives in sessionStorage and rides the Authorization
 *     header - it is never written into a URL and never persisted to disk;
 *   - every page renders from live data; if a door refuses, the page shows
 *     the refusal in plain words. Nothing is faked here.
 */
"use strict";

const $ = (sel) => document.querySelector(sel);

/* ---------------- the JSON door ---------------- */
let TOKEN = sessionStorage.getItem("officedash.token") || "";

async function door(method, path, body) {
  const headers = { "Content-Type": "application/json" };
  if (TOKEN) headers["Authorization"] = "Bearer " + TOKEN;
  const res = await fetch(path, {
    method, headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let data = null;
  try { data = await res.json(); } catch (_e) { /* non-JSON answer */ }
  if (!res.ok) {
    const msg = (data && (data.error || data.message)) || ("HTTP " + res.status);
    throw new Error(msg);
  }
  return data;
}
const get = (p) => door("GET", p);
const post = (p, b) => door("POST", p, b);

/* ---------------- sign-in ---------------- */
async function signIn(ev) {
  ev.preventDefault();
  $("#signinError").textContent = "";
  try {
    const out = await post("/api/auth/signin", {
      username: $("#inUser").value.trim(),
      password: $("#inPass").value,
      code: $("#inCode").value.trim(),
    });
    TOKEN = out.token;
    sessionStorage.setItem("officedash.token", TOKEN);
    await boot();
  } catch (err) {
    $("#signinError").textContent = "Sign-in failed: " + err.message;
  }
}

function signOut() {
  TOKEN = "";
  sessionStorage.removeItem("officedash.token");
  location.reload();
}

/* ---------------- shell ---------------- */
const CORE_PAGES = [
  { id: "overview", label: "Overview" },
  { id: "jobs",     label: "Jobs" },
  { id: "drivers",  label: "Drivers" },
  { id: "vehicles", label: "Vehicles" },
  { id: "shifts",   label: "Shifts" },
];

let STATE = { me: null, health: null, panels: { office: [] }, endpoints: [] };

async function boot() {
  try {
    STATE.me = await get("/api/me");
  } catch (err) {
    if (String(err.message).match(/sign|auth|token|401/i)) { showSignin(); return; }
    throw err;
  }
  $("#signin").hidden = true;
  $("#app").hidden = false;
  const name = (STATE.me && (STATE.me.office || STATE.me.business || STATE.me.name)) || "Your office";
  $("#officeName").textContent = name;
  $("#whoami").textContent = (STATE.me && (STATE.me.username || STATE.me.name)) || "you";
  STATE.health = await get("/api/health").catch(() => null);
  const panels = await get("/api/panels").catch(() => null);
  if (panels) {
    STATE.panels = panels;
    STATE.endpoints = (panels.endpoints || []).filter((e) =>
      (STATE.panels.office || []).some((p) => p.plugin === e.plugin));
  }
  buildNav();
  go("overview");
}

function pluginPanels() { return STATE.panels.office || []; }

function buildNav() {
  const nav = $("#sideNav");
  nav.textContent = "";
  const label = (text) => {
    const d = document.createElement("div");
    d.className = "side-label"; d.textContent = text; nav.appendChild(d);
  };
  const item = (pageId, text) => {
    const b = document.createElement("button");
    b.className = "side-item"; b.dataset.page = pageId; b.textContent = text;
    b.addEventListener("click", () => go(pageId));
    nav.appendChild(b);
  };
  label("Office");
  for (const p of CORE_PAGES) item(p.id, p.label);
  const feats = pluginPanels();
  label("Plugins (" + feats.length + ")");
  if (!feats.length) {
    const d = document.createElement("div");
    d.className = "empty"; d.style.color = "#9fb4dd";
    d.textContent = "No plugins installed."; nav.appendChild(d);
  }
  for (const f of feats) item("feat:" + f.id + ":" + f.id, shortLabel(f.label));
}

function shortLabel(l) { return String(l).split(" - ")[0].split(" \u2014 ")[0]; }

function go(pageId) {
  for (const b of document.querySelectorAll(".side-item"))
    b.setAttribute("aria-current", b.dataset.page === pageId ? "true" : "false");
  const content = $("#content");
  content.textContent = "";
  $("#pageTitle").textContent =
    (CORE_PAGES.find((p) => p.id === pageId) || {}).label ||
    (pageId.startsWith("feat:") ? "Plugin" : "Dashboard");
  const pages = { overview: pageOverview, jobs: () => pageList("/api/jobs"),
                  drivers: () => pageList("/api/drivers"),
                  vehicles: () => pageList("/api/vehicles"),
                  shifts: () => pageList("/api/shifts") };
  const render = pageId.startsWith("feat:")
    ? () => pagePlugin(pageId.split(":")[1])
    : pages[pageId];
  (render ? render() : pageOverview)().then((node) => node && content.appendChild(node));
}

/* ---------------- pages ---------------- */
function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}

async function pageOverview() {
  const wrap = el("div", "cards");
  const plugins = (STATE.health && STATE.health.plugins) || [];
  const cards = [
    ["Signed in", (STATE.me && (STATE.me.username || STATE.me.name)) || "-", "your account"],
    ["Plugins", String(plugins.length), plugins.join(", ") || "none installed"],
    ["Engine", (STATE.health && STATE.health.status) || "unknown",
     "schema " + ((STATE.health && STATE.health.schema_version) || "?")],
    ["Office pages", String(CORE_PAGES.length + pluginPanels().length),
     "core + plugin doors"],
  ];
  for (const [h, big, note] of cards) {
    const c = el("div", "card");
    c.appendChild(el("h3", null, h));
    c.appendChild(el("div", "big", big));
    c.appendChild(el("div", "note", note));
    wrap.appendChild(c);
  }
  return wrap;
}

async function pageList(path) {
  let rows;
  try { rows = await get(path); } catch (err) { return errorNode(err); }
  if (!Array.isArray(rows)) {
    rows = (rows && (rows.items || rows.rows || rows.data)) || [];
  }
  if (!rows.length) return el("div", "empty", "Nothing here yet.");
  const table = el("table", "data");
  const keys = Array.from(new Set(rows.flatMap((r) =>
    Object.keys(r && typeof r === "object" ? r : {})))).slice(0, 8);
  const thead = table.createTHead().insertRow();
  for (const k of keys) {
    const th = document.createElement("th");
    th.textContent = k;
    thead.appendChild(th);
  }
  const tbody = table.createTBody();
  for (const r of rows.slice(0, 200)) {
    const tr = tbody.insertRow();
    for (const k of keys) tr.insertCell().textContent = fmt(r && r[k]);
  }
  return table;
}

function fmt(v) {
  if (v === null || v === undefined) return "";
  return typeof v === "object" ? JSON.stringify(v) : String(v);
}

function pagePlugin(pluginId) {
  const feat = pluginPanels().find((p) => p.plugin === pluginId || p.id === pluginId);
  const wrap = el("div", "panel");
  wrap.appendChild(el("h3", null, (feat && feat.label) || pluginId));
  const doors = STATE.endpoints.filter((e) => e.plugin === pluginId);
  if (!doors.length) {
    wrap.appendChild(el("div", "empty",
      "This plugin registers no doors yet. Its pages will appear here as it adds them."));
    return wrap;
  }
  wrap.appendChild(el("div", "note", "The plugin's own doors (served by the engine, D9):"));
  const list = el("div", "door-list");
  for (const d of doors.slice(0, 40)) {
    const row = el("div");
    const code = el("code", "path", d.method + " " + d.path);
    row.appendChild(code);
    if (d.permission) row.appendChild(document.createTextNode("  (" + d.permission + ")"));
    list.appendChild(row);
  }
  wrap.appendChild(list);
  return wrap;
}

function errorNode(err) {
  return el("div", "error", "The door refused: " + err.message);
}

/* ---------------- boot ---------------- */
function showSignin() {
  $("#app").hidden = true;
  $("#signin").hidden = false;
}

document.addEventListener("DOMContentLoaded", () => {
  $("#signinForm").addEventListener("submit", signIn);
  $("#signOutLink").addEventListener("click", (e) => { e.preventDefault(); signOut(); });
  boot().catch((err) => showSignin());
});
