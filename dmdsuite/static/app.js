/* DMDsuite dashboard logic. Talks to the engine only through its JSON
   door (D9): /api/dmd/tests, /api/dmd/run, /api/dmd/live, /api/dmd/last,
   /api/dmd/info and /api/dmd/scan. Nothing else is reachable from this UI.

   Runs are orchestrated here: "Run all" and "Run pillar" fire one JSON
   call per check (a few in flight at once), so results land in real
   time with loading bars instead of one long wait. The word audit (D18)
   is one POST and only ever reads the engine; the brief it returns is
   meant to be copied out to an EXTERNAL AI. */

const $ = (s) => document.querySelector(s);
const PILLAR_ORDER = ["CORE", "PLUGEN", "JSON API", "AGENT", "SGEN"];
const CONCURRENCY = 4;

let catalog = [];       // the Swagger-style test catalog
let info = null;        // /api/dmd/info payload
let view = "overview";  // "overview" | pillar id | "live" | "audit" | "about"
let audit = null;       // the last WORD AUDIT payload (server keeps it too)
let selectedId = null;  // check shown in the detail pane
let searchQuery = "";

const results = new Map(); // test id -> latest check result
const running = new Set(); // test ids currently in flight
let runSeq = 0;            // generation counter: a newer run supersedes stale replies
let activeRun = null;      // { total, done, startedAt } or null
let lastWallMs = null;     // wall time of the last orchestrated run
let elapsedTimer = null;

/* ---------------- helpers ---------------- */
function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
}

function fmtMs(v) {
  if (v == null) return "";
  return v < 1 ? "<1" : (v < 10 ? v.toFixed(1) : Math.round(v).toString());
}

async function getJson(url) {
  const resp = await fetch(url);
  if (!resp.ok) throw new Error(url + " -> " + resp.status);
  return resp.json();
}

async function postJson(url, body) {
  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {})
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(data.error || url + " -> " + resp.status);
  return data;
}

function testsOf(pillar) { return catalog.filter((t) => t.pillar === pillar); }

function countsFor(ids) {
  const c = { pass: 0, fail: 0, skip: 0, done: 0 };
  for (const id of ids) {
    const r = results.get(id);
    if (!r) continue;
    c[r.status] = (c[r.status] || 0) + 1;
    c.done += 1;
  }
  return c;
}

function overallCounts() { return countsFor(catalog.map((t) => t.id)); }

/* ---------------- right rail ---------------- */
function renderRail() {
  const wrap = $("#pillar-tabs");
  wrap.innerHTML = "";
  for (const p of PILLAR_ORDER) {
    const b = document.createElement("button");
    b.className = "tab";
    b.dataset.tab = p;
    b.innerHTML = `<span>${escapeHtml(p)}</span><span class="pdot" data-pdot="${escapeHtml(p)}"></span>`;
    wrap.appendChild(b);
  }
}

function updateRailDots() {
  for (const p of PILLAR_ORDER) {
    const dot = document.querySelector(`[data-pdot="${CSS.escape(p)}"]`);
    if (!dot) continue;
    const ids = testsOf(p).map((t) => t.id);
    const anyRunning = ids.some((id) => running.has(id));
    const c = countsFor(ids);
    dot.className = "pdot" + (anyRunning ? " run" : (c.fail > 0 ? " bad" : (c.done > 0 ? " ok" : "")));
  }
}

/* ---------------- view switching ---------------- */
function setView(v) {
  view = v;
  searchQuery = "";
  if (PILLAR_ORDER.includes(v)) selectedId = testsOf(v)[0] && testsOf(v)[0].id;
  document.querySelectorAll(".tab").forEach((t) =>
    t.classList.toggle("tab-active", t.dataset.tab === v));
  renderView();
}

function renderView() {
  const v = $("#view");
  if (view === "overview") renderOverview(v);
  else if (view === "audit") renderAudit(v);
  else if (view === "live") renderLive(v);
  else if (view === "about") renderAbout(v);
  else if (view === "library" && window.renderLibrary) window.renderLibrary(v);
  else renderPillar(v, view);
  refreshDynamic();
}

/* ---------------- overview ---------------- */
function renderOverview(v) {
  const pillars = (info && info.pillars) || PILLAR_ORDER.map((id) => ({ id, what: "" }));
  v.innerHTML =
    `<section class="card sum-strip" aria-label="Suite summary">` +
      `<div class="sum-state" id="sum-state"><span class="sum-glyph">&#9679;</span><span>Run a suite to begin</span></div>` +
      `<div class="sum-stats" id="sum-stats"></div>` +
      `<div class="sum-progress hidden" id="sum-progress">` +
        `<div class="bar"><div class="bar-fill" id="sum-bar"></div></div>` +
        `<div class="sum-progress-label"><span id="sum-prog-text"></span><span id="sum-elapsed"></span></div>` +
      `</div>` +
    `</section>` +
    `<section class="pillar-grid" aria-label="Pillar health">` +
      pillars.map((p) => {
        const n = testsOf(p.id).length;
        return (
          `<article class="card pcard" data-open-pillar="${escapeHtml(p.id)}" data-pcard="${escapeHtml(p.id)}" tabindex="0">` +
            `<div class="pc-head"><span class="pc-id">${escapeHtml(p.id)}</span>` +
            `<span class="pc-count">${n} checks</span></div>` +
            `<div class="pc-body"><p class="pc-what">${escapeHtml(p.what || "")}</p>` +
            `<div class="pc-meter" data-pmeter="${escapeHtml(p.id)}"></div></div>` +
            `<div class="pc-foot"><span class="pc-status" data-pstat="${escapeHtml(p.id)}">not tested yet</span>` +
            `<button class="btn btn-sm btn-ghost" data-run-pillar="${escapeHtml(p.id)}">Run pillar</button></div>` +
          `</article>`);
      }).join("") +
    `</section>`;
}

function updateOverview() {
  const c = overallCounts();
  const total = catalog.length;
  const stats = $("#sum-stats");
  if (!stats) return;
  const any = c.done > 0;
  stats.innerHTML =
    stat("checks", total) +
    stat("passed", c.pass, "") +
    stat("failed", c.fail, (c.fail ? "s-fail" : "")) +
    stat("skipped", c.skip || 0, ((c.skip || 0) ? "s-skip" : "")) +
    stat("last run", any ? (lastWallMs != null ? (lastWallMs / 1000).toFixed(1) + " s" : "\u2014") : "\u2014");

  const state = $("#sum-state");
  if (!any) {
    state.className = "sum-state";
    state.innerHTML = `<span class="sum-glyph">&#9679;</span><span>Run a suite to begin</span>`;
  } else if (c.fail > 0) {
    state.className = "sum-state red";
    state.innerHTML = `<span class="sum-glyph">&#10007;</span><span>${c.fail} of ${c.done} checks failed - open a pillar to see why</span>`;
  } else {
    state.className = "sum-state green";
    state.innerHTML = `<span class="sum-glyph">&#10003;</span><span>${c.pass} passed, ${c.skip || 0} skipped - nothing refused</span>`;
  }

  for (const p of PILLAR_ORDER) updatePillarCard(p);
  updateOverallBar();
}

function stat(label, value, cls) {
  return `<div class="stat ${cls || ""}"><b>${value}</b><span>${escapeHtml(label)}</span></div>`;
}

function updatePillarCard(p) {
  const card = document.querySelector(`[data-pcard="${CSS.escape(p)}"]`);
  if (!card) return;
  const ids = testsOf(p).map((t) => t.id);
  const c = countsFor(ids);
  const anyRunning = ids.some((id) => running.has(id));
  card.classList.toggle("running", anyRunning);
  card.classList.remove("state-fail");

  const meter = card.querySelector("[data-pmeter]");
  const total = ids.length || 1;
  const pct = (n) => ((n / total) * 100).toFixed(2) + "%";
  let segs = "";
  if (anyRunning) segs += `<i class="seg-run" style="width:${pct(running.size ? ids.filter((id) => running.has(id)).length : 0)}"></i>`;
  segs += `<i class="seg-pass" style="width:${pct(c.pass)}"></i>` +
          `<i class="seg-fail" style="width:${pct(c.fail)}"></i>` +
          `<i class="seg-skip" style="width:${pct(c.skip || 0)}"></i>`;
  meter.innerHTML = segs;

  const foot = card.querySelector("[data-pstat]");
  if (anyRunning) foot.textContent = `running\u2026 ${c.done}/${ids.length} done`;
  else if (!c.done) foot.textContent = "not tested yet";
  else if (c.fail > 0) {
    card.classList.add("state-fail");
    foot.textContent = `${c.fail} failed, ${c.pass} passed` + ((c.skip || 0) ? `, ${c.skip} skipped` : "");
  } else if (!c.pass && (c.skip || 0)) foot.textContent = "awaiting build (honest skips)";
  else foot.textContent = `all ${c.pass} checks passed`;
}

function updateOverallBar() {
  const wrap = $("#sum-progress");
  if (!wrap) return;
  if (!activeRun) { wrap.classList.add("hidden"); return; }
  wrap.classList.remove("hidden");
  const pct = (activeRun.done / activeRun.total) * 100;
  const bar = $("#sum-bar");
  bar.style.width = pct + "%";
  bar.classList.toggle("settled", activeRun.done >= activeRun.total);
  $("#sum-prog-text").textContent = `${activeRun.done} of ${activeRun.total} checks complete`
    + estimateText(activeRun.done, activeRun.total, activeRun.startedAt);
  updateElapsed();
}

/* A completion estimate is allowed to exist only when it names the rate it
   was measured from (D25). Nothing here guesses a duration. */
function estimateText(done, total, startedAt) {
  const elapsed = (Date.now() - startedAt) / 1000;
  if (!done || elapsed <= 0) return " \u00b3 measuring\u2023";
  const rate = done / elapsed;
  const left = Math.max(0, total - done) / rate;
  return ` \u00b3 ${rate.toFixed(2)} done/s \u00b3 estimate ${left.toFixed(1)} s left`;
}

function updateElapsed() {
  const el = $("#sum-elapsed");
  if (el && activeRun) el.textContent = ((Date.now() - activeRun.startedAt) / 1000).toFixed(1) + " s elapsed";
}

/* ---------------- pillar view ---------------- */
function renderPillar(v, p) {
  const meta = (info && info.pillars || []).find((x) => x.id === p);
  const tests = testsOf(p);
  v.innerHTML =
    `<div class="pv-head">` +
      `<div class="pv-title-row"><h2>${escapeHtml(p)}</h2>` +
      `<span class="chip">${tests.length} independent checks</span></div>` +
      `<p class="pv-what">${escapeHtml(meta ? meta.what : "")}</p>` +
      `<div class="pv-actions">` +
        `<button class="btn btn-primary" data-run-pillar="${escapeHtml(p)}">Run pillar</button>` +
        `<input class="input search" id="pv-search" type="search" placeholder="Filter this pillar\u2019s checks\u2026">` +
      `</div>` +
      `<div class="pv-progress hidden" id="pv-progress">` +
        `<div class="bar"><div class="bar-fill" id="pv-bar"></div></div>` +
        `<div class="pv-progress-label" id="pv-prog-text"></div>` +
      `</div>` +
    `</div>` +
    `<div class="pv-body">` +
      `<div class="tlist">` +
        `<div class="tlist-head"><span></span><span>Check</span><span>Endpoint contract</span><span style="text-align:right">Time</span><span></span></div>` +
        tests.map(rowHtml).join("") +
      `</div>` +
      `<aside class="card detail" id="detail-pane" aria-label="Check details"></aside>` +
    `</div>`;
  renderDetail();
}

function rowHtml(t) {
  const api = t.api
    ? `<span class="api-chip"><span class="m">${escapeHtml(t.api.method)}</span> ${escapeHtml(t.api.path)}</span>`
    : `<span class="chip">engine internals</span>`;
  return (
    `<div class="trow" data-id="${escapeHtml(t.id)}" tabindex="0">` +
      `<span class="dot"></span>` +
      `<div><p class="tname">${escapeHtml(t.name)}</p>` +
      `<p class="tid">${escapeHtml(t.id)} &middot; ${escapeHtml(t.category || "")}</p></div>` +
      api +
      `<span class="ms-cell"></span>` +
      `<button class="btn btn-sm btn-ghost" data-single="${escapeHtml(t.id)}">Run</button>` +
      `<div class="rowbar"><i></i></div>` +
    `</div>`);
}

function updateRows() {
  document.querySelectorAll(".trow").forEach((row) => {
    const id = row.dataset.id;
    const r = results.get(id);
    row.classList.remove("running", "pass", "fail", "skip");
    if (running.has(id)) row.classList.add("running");
    else if (r) row.classList.add(r.status);
    row.classList.toggle("selected", id === selectedId);
    const ms = row.querySelector(".ms-cell");
    ms.textContent = r ? fmtMs(r.ms) + " ms" : "";
  });
}

function updatePillarBar() {
  const wrap = $("#pv-progress");
  if (!wrap || !PILLAR_ORDER.includes(view)) return;
  const ids = testsOf(view).map((t) => t.id);
  const anyRunning = ids.some((id) => running.has(id));
  if (!anyRunning && !activeRun) { wrap.classList.add("hidden"); return; }
  wrap.classList.remove("hidden");
  const c = countsFor(ids);
  const pct = (c.done / (ids.length || 1)) * 100;
  const bar = $("#pv-bar");
  bar.style.width = pct + "%";
  bar.classList.toggle("settled", !anyRunning);
  $("#pv-prog-text").textContent = anyRunning
    ? `running\u2026 ${c.done} of ${ids.length} checks done`
    : `${c.done} of ${ids.length} checks done`;
}

/* detail pane - always in front of you, no scrolling */
function renderDetail() {
  const pane = $("#detail-pane");
  if (!pane) return;
  const t = catalog.find((x) => x.id === selectedId);
  if (!t) { pane.innerHTML = `<p class="empty-note">Select a check to see its details.</p>`; return; }
  const r = results.get(t.id);
  const isRunning = running.has(t.id);
  let resultBox;
  if (isRunning) {
    resultBox = `<div class="d-result r-idle"><span class="badge badge-run">running</span>&nbsp; Check is in flight - the bar below its row shows it working.</div>`;
  } else if (!r) {
    resultBox = `<div class="d-result r-idle">Not run yet - press <b>Run</b> to execute it alone.</div>`;
  } else {
    const cls = r.status === "pass" ? "r-pass" : (r.status === "fail" ? "r-fail" : "r-skip");
    const label = r.status === "pass" ? "Why it passed" : (r.status === "fail" ? "Why it failed" : "Skipped");
    resultBox = `<div class="d-result ${cls}"><span class="badge badge-${r.status}">${r.status}</span>&nbsp; ` +
      `<b>${label}${r.ms != null ? " in " + fmtMs(r.ms) + " ms" : ""}:</b> ${escapeHtml(r.detail || "")}</div>`;
  }
  pane.innerHTML =
    `<h3>${escapeHtml(t.name)}</h3>` +
    `<div class="d-chips"><span class="chip">${escapeHtml(t.id)}</span>` +
    `<span class="chip chip-navy">${escapeHtml(t.pillar)}</span>` +
    (t.category ? `<span class="chip">${escapeHtml(t.category)}</span>` : "") + `</div>` +
    `<span class="d-label">What it proves</span>` +
    `<p class="d-text">${escapeHtml(t.description || "")}</p>` +
    (t.api ? `<span class="d-label">Endpoint contract</span>` +
      `<p class="d-text mono">${escapeHtml(t.api.method)} ${escapeHtml(t.api.path)}</p>` : "") +
    `<span class="d-label">Latest result</span>` + resultBox;
}

/* ---------------- live view ---------------- */
/* ---------------- word audit (D18) ----------------
   The owner types up to five plain words. The audit reads every text file
   in the engine and writes NOTHING; what comes back is a per-word map
   plus ONE plain-English brief meant to be pasted into an EXTERNAL AI.
   The Copy button puts that brief on the clipboard. */
function parseAuditWords(text) {
  return String(text || "").split(/[,;\s]+/).filter(Boolean);
}

function renderAudit(v) {
  v.innerHTML =
    `<div class="audit-wrap">` +
      `<section class="card audit-card" aria-label="Word audit">` +
        `<h2>Word audit</h2>` +
        `<p class="live-note">Type up to five plain words, separated by spaces ` +
        `or commas. The audit reads every text file in the engine - the pillar ` +
        `code, this UI, the tests, every plugin, the products and both ` +
        `design documents - and changes NOTHING. It groups what it finds by ` +
        `AREA and REMOVAL CLASS, then hands you one brief to give your AI.</p>` +
        `<label class="field-label" for="audit-words">Words (up to 5)</label>` +
        `<input id="audit-words" class="input" aria-label="Words to look for" ` +
        `placeholder="up to 5 words, spaces or commas">` +
        `<p class="audit-note" id="audit-note">Type your words, then press ` +
        `Run the audit.</p>` +
        `<div class="audit-actions">` +
          `<button id="run-audit" class="btn btn-primary">Run the audit</button>` +
          `<button id="copy-audit" class="btn btn-ghost">Copy the brief for your AI</button>` +
        `</div>` +
      `</section>` +
      `<section id="audit-results" class="audit-results" aria-label="What each word touches"></section>` +
      `<section class="card audit-brief-card" aria-label="The brief for your AI">` +
        `<h3>The exact text to paste into your AI</h3>` +
        `<pre id="audit-brief" class="audit-brief">press Run the audit first</pre>` +
      `</section>` +
    `</div>`;
  if (audit) {
    const inp = $("#audit-words"), pre = $("#audit-brief");
    if (inp && !inp.value) inp.value = audit.words.join(", ");
    if (pre) pre.textContent = audit.brief_markdown;
    renderAuditResults();
  }
  updateAuditButtons();
}

function updateAuditButtons() {
  const run = $("#run-audit"), copy = $("#copy-audit"), note = $("#audit-note");
  if (!run) return;   // not on the audit view - nothing to say
  const inp = $("#audit-words");
  const words = parseAuditWords(inp ? inp.value : "");
  if (!note) return;
  if (audit) {
    note.textContent = `${audit.words.length} word(s): ${audit.totals.hits} ` +
      `hit(s) in ${audit.totals.files} file(s). The audit only reads - nothing ` +
      `was changed.`;
  } else if (words.length > 5) {
    note.textContent = `That is ${words.length} words - the audit takes at most 5.`;
  } else if (words.length) {
    note.textContent = "Ready - press Run the audit.";
  } else {
    note.textContent = "Type your words, then press Run the audit.";
  }
}

function setAuditNote(text) {
  const note = $("#audit-note");
  if (note) note.textContent = text;
}

async function runAudit() {
  const words = parseAuditWords(($("#audit-words") || {}).value);
  if (!words.length) {
    setAuditNote("Type at least one word in the field first, then press again.");
    showAuditProblem("Nothing to audit yet",
      "The word field is empty. Type up to 5 plain words (spaces or commas), "
      + "then press Run the audit.");
    return;
  }
  if (words.length > 5) {
    setAuditNote(`That is ${words.length} words - the audit takes at most 5.`);
    showAuditProblem("Too many words",
      "Keep the list to 5 words. The first five are: " + words.slice(0, 5).join(", "));
    return;
  }
  setAuditNote("Reading every text file in the engine\u2026");
  try {
    audit = await postJson("/api/dmd/scan", { words });
    const pre = $("#audit-brief");
    if (pre) pre.textContent = audit.brief_markdown;
    renderAuditResults();
  } catch (e) {
    audit = null;
    const stale = /\b404\b/.test(e.message);
    setAuditNote(stale
      ? "This dashboard server predates the WORD AUDIT - restart it."
      : "The audit refused: " + e.message);
    showAuditProblem(stale ? "The server is older than this page"
                           : "The audit refused the request",
      stale ? "Restart the dashboard so the server loads the new code: " +
            "python -m dmdsuite.dashboard" : e.message);
  }
  updateAuditButtons();
}

function showAuditProblem(title, body) {
  const plugin = $("#audit-results");
  if (!plugin) return;
  plugin.innerHTML = `<article class="card audit-word">` +
    `<div class="aw-head"><span class="aw-word">${escapeHtml(title)}</span>` +
    `<span class="badge badge-fail">needs you</span></div>` +
    `<p class="aw-verdict">${escapeHtml(body)}</p></article>`;
}

function renderAuditResults() {
  const plugin = $("#audit-results");
  if (!plugin || !audit) return;
  plugin.innerHTML = audit.per_word.map((w) => {
    const tone = w.verdict_id === "not-present" ? "badge-idle"
      : w.verdict_id === "live-code" ? "badge-fail" : "badge-run";
    return `<article class="card audit-word">` +
      `<div class="aw-head"><span class="aw-word">${escapeHtml(w.word)}</span>` +
      `<span class="badge ${tone}">${escapeHtml(w.verdict_id.replace(/-/g, " "))}</span>` +
      `<span class="aw-count">${w.hits} hit(s) in ${w.files} file(s)</span></div>` +
      `<p class="aw-verdict">${escapeHtml(w.verdict)}</p>` +
      (w.areas.length
        ? `<div class="aw-areas">${w.areas.map((a) =>
            `<span class="chip">${escapeHtml(a[0])} <b>${a[1].hits}</b></span>`
          ).join("")}</div>` : "") +
      (w.classes.length
        ? `<div class="aw-classes">${w.classes.map((c) =>
            `<div class="aw-class"><b>${escapeHtml(c.class)} (${c.hits})</b>` +
            `<span>${escapeHtml(c.what)}</span></div>`
          ).join("")}</div>` : "") +
      (w.file_list.length
        ? `<div class="aw-files">${w.file_list.map((f) =>
            `<div class="aw-file"><span>${escapeHtml(f.file)}</span>` +
            `<span class="aw-area">${escapeHtml(f.area)}</span>` +
            `<span class="aw-hits">${f.hits}</span></div>`
          ).join("")}</div>` +
          (w.truncated_files
            ? `<p class="aw-more">${w.truncated_files} more file(s) are in the ` +
              `brief, which is complete.</p>` : "") : "") +
    `</article>`;
  }).join("");
}

function copyAuditBrief() {
  const brief = audit && audit.brief_markdown;
  if (!brief) {
    setAuditNote("Nothing to copy yet - press Run the audit first.");
    return;
  }
  try {
    navigator.clipboard.writeText(brief);
    setAuditNote("The brief is on your clipboard - paste it into your AI.");
  } catch (_) {
    // no clipboard permission: select it so Ctrl+C works
    const pre = $("#audit-brief");
    if (pre) {
      const sel = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(pre);
      sel.removeAllRanges();
      sel.addRange(range);
    }
    setAuditNote("The brief is selected - press Ctrl+C to copy it.");
  }
}

function renderLive(v) {
  v.innerHTML =
    `<div class="live-wrap">` +
      `<section class="card live-card">` +
        `<h2>Live checks</h2>` +
        `<p class="live-note">Attaches to a running instance through its JSON API. ` +
        `Practice or staging only - never production.</p>` +
        `<label class="field-label" for="live-url">Instance URL</label>` +
        `<input id="live-url" class="input" type="url" placeholder="http://127.0.0.1:8000">` +
        `<label class="field-label" for="live-token">Bearer token</label>` +
        `<input id="live-token" class="input" type="password" placeholder="sign in once, paste the token here">` +
        `<label class="chk"><input id="live-roundtrip" type="checkbox"> Include fake job round-trip</label>` +
        `<div style="margin-top:16px"><button id="run-live" class="btn btn-primary">Run live checks</button></div>` +
      `</section>` +
      `<section class="live-results" id="live-results" aria-label="Live results"></section>` +
    `</div>`;
  $("#run-live").addEventListener("click", runLive);
}

async function runLive() {
  const url = $("#live-url").value.trim();
  const token = $("#live-token").value.trim();
  if (!url || !token) { alert("Enter the instance URL and a bearer token first."); return; }
  const btn = $("#run-live");
  btn.disabled = true;
  btn.textContent = "Running live checks\u2026";
  try {
    const result = await postJson("/api/dmd/live", {
      url, token, roundtrip: $("#live-roundtrip").checked
    });
    const wrap = $("#live-results");
    wrap.innerHTML = `<span class="chip chip-orange">${escapeHtml(result.mode)} &middot; ${escapeHtml(result.url || "")}</span>` +
      result.checks.map((c) =>
        `<div class="card live-row"><span class="badge badge-${c.status}">${c.status}</span>` +
        `<div class="lr-main"><b style="font-size:13px">${escapeHtml(c.name)}</b>` +
        `<p>${escapeHtml(c.detail || "")}</p></div></div>`).join("");
  } catch (e) {
    $("#live-results").innerHTML =
      `<div class="card live-row"><span class="badge badge-fail">error</span>` +
      `<div class="lr-main"><p>${escapeHtml(e.message)}</p></div></div>`;
  } finally {
    btn.disabled = false;
    btn.textContent = "Run live checks";
  }
}

/* ---------------- about view ---------------- */
function renderAbout(v) {
  if (!info) { v.innerHTML = `<p class="empty-note">Loading engine info&hellip;</p>`; return; }
  const ag = info.agent;
  v.innerHTML =
    `<div class="about-head"><h2>About the engine</h2>` +
    `<span class="chip chip-navy">${escapeHtml(info.engine.name)} ${escapeHtml(info.engine.version)}</span>` +
    `<span class="chip">${escapeHtml(info.engine.phase)}</span>` +
    `<span class="chip chip-orange">first program: ${escapeHtml(info.engine.first_program)}</span></div>` +

    `<section class="about-section"><h3>Languages &amp; versions</h3>` +
      `<div class="lang-grid">` + info.languages.map((l) =>
        `<div class="card lang-card"><h4>${escapeHtml(l.name)} <span class="chip chip-orange">${escapeHtml(l.version)}</span></h4>` +
        `<p>${escapeHtml(l.detail)}</p></div>`).join("") + `</div></section>` +

    `<section class="about-section"><h3>AGENT - the standard an external AI builds to</h3>` +
      `<div class="ai-hero">` +
        `<div class="card ai-fact"><b>Runs a model?</b><span>${ag.runs_a_model ? "yes" : "no - the engine runs no model (D17)"}</span></div>` +
        `<div class="card ai-fact"><b>Who builds</b><span>${escapeHtml(ag.who_builds)}</span></div>` +
        `<div class="card ai-fact"><b>Verified by</b><span>${escapeHtml(ag.guarantee.verify)}</span></div>` +
      `</div>` +
      `<ol class="agent-list">` + ag.agents.map((a, i) =>
        `<li><span class="agent-num">${i + 1}/7</span><span class="agent-role">${escapeHtml(a.title)}</span>` +
        `<span class="agent-resp">${escapeHtml(a.responsibility)}</span></li>`).join("") + `</ol>` +
      `<h4 style="margin:0 0 8px;font-size:15px;color:var(--navy)">The guarantee - what any built plugin must pass</h4>` +
      `<ul class="guardrail-list">` + ag.guarantee.checks.map((c) =>
        `<li>${escapeHtml(c)}</li>`).join("") + `</ul>` +
      `<h4 style="margin:0 0 8px;font-size:15px;color:var(--navy)">Guardrails the suite enforces</h4>` +
      `<ul class="guardrail-list">` + ag.guardrails.map((g) =>
        `<li>${escapeHtml(g)}</li>`).join("") + `</ul></section>` +

    `<section class="about-section"><h3>Locked decisions</h3>` +
      `<ul class="decision-grid" style="margin:0;padding:0">` + info.locked_decisions.map((d) =>
        `<li><span class="d-id">${escapeHtml(d.id)}</span>${escapeHtml(d.text)}</li>`).join("") + `</ul></section>`;
}

/* ---------------- the real-time runner ---------------- */
async function runChecks(ids, label) {
  if (!ids.length || activeRun) return;
  const gen = ++runSeq;
  activeRun = { total: ids.length, done: 0, startedAt: Date.now(), label };
  ids.forEach((id) => running.add(id));
  refreshDynamic();
  startElapsed();
  setRunButtons(true);

  const queue = ids.slice();
  await Promise.all(Array.from({ length: Math.min(CONCURRENCY, ids.length) }, async () => {
    while (queue.length) {
      const id = queue.shift();
      try {
        const r = await postJson("/api/dmd/run", { test: id });
        if (gen !== runSeq) return;
        const c = r.checks && r.checks[0];
        if (c) results.set(id, c);
      } catch (e) {
        if (gen !== runSeq) return;
        const t = catalog.find((x) => x.id === id);
        results.set(id, { id, name: t ? t.name : id, pillar: t ? t.pillar : "",
                          status: "fail", detail: "request failed: " + e.message, ms: null });
      } finally {
        running.delete(id);
        activeRun.done += 1;
        if (gen === runSeq) refreshDynamic();
      }
    }
  }));

  if (gen !== runSeq) return; // superseded by a newer run
  lastWallMs = Date.now() - activeRun.startedAt;
  activeRun = null;
  stopElapsed();
  setRunButtons(false);
  refreshDynamic();
}

function setRunButtons(busy) {
  const all = $("#run-all");
  if (all) {
    all.disabled = busy;
    all.innerHTML = busy ? "Running\u2026" : "Run all suites";
  }
  document.querySelectorAll("[data-run-pillar]").forEach((b) => { b.disabled = busy; });
}

function startElapsed() {
  stopElapsed();
  elapsedTimer = setInterval(() => {
    if (!activeRun) return;
    updateElapsed();
    const t = $("#pv-prog-text"); // keep the pillar bar label ticking too
    if (t && PILLAR_ORDER.includes(view)) updatePillarBar();
  }, 250);
}

function stopElapsed() { if (elapsedTimer) { clearInterval(elapsedTimer); elapsedTimer = null; } }

/* one refresh pass for whatever is on screen */
function refreshDynamic() {
  updateRailDots();
  if (view === "overview") updateOverview();
  else if (PILLAR_ORDER.includes(view)) {
    updateRows(); updatePillarBar(); renderDetail();
}

/* ---------------- boot ---------------- */
async function boot() {
  renderRail();
  const testsP = getJson("/api/dmd/tests");
  const infoP = getJson("/api/dmd/info");
  let okTests = false, okInfo = false;
  try { catalog = (await testsP).tests; okTests = true; } catch (e) {}
  try { info = await infoP; okInfo = true; } catch (e) {}

  const chip = $("#engine-chip");
  if (okTests && okInfo) chip.textContent = `${info.engine.name} ${info.engine.version}`;
  else if (!okTests && !okInfo) chip.textContent = "engine unreachable";
  else chip.textContent = "server outdated - restart needed";

  setView("overview");

  // restore whatever the server remembers from its last run
  try {
    const last = await getJson("/api/dmd/last");
    if (last && Array.isArray(last.checks)) {
      for (const c of last.checks) results.set(c.id, c);
      refreshDynamic();
    }
  } catch (_) { /* first visit - nothing stored yet */ }

  // the server also remembers the last WORD AUDIT, so a returning owner
  // sees the same brief and can copy it straight away
  try {
    const lastScan = await getJson("/api/dmd/scan/last");
    if (lastScan && Array.isArray(lastScan.per_word)) {
      audit = lastScan;
      if (view === "audit") renderAuditResults();
    }
  } catch (_) { /* no audit run yet */ }

  $("#run-all").addEventListener("click", () => runChecks(catalog.map((t) => t.id), "all"));

  // word audit buttons live inside the audit view, so they are wired by id
  document.addEventListener("click", (e) => {
    if (!e.target.closest) return;
    if (e.target.closest("#run-audit")) { runAudit(); return; }
    if (e.target.closest("#copy-audit")) { copyAuditBrief(); return; }
  });

  document.addEventListener("click", (e) => {
    const single = e.target.closest("[data-single]");
    if (single) { e.stopPropagation(); runChecks([single.dataset.single], "one"); return; }
    const pillarBtn = e.target.closest("[data-run-pillar]");
    if (pillarBtn) { e.stopPropagation(); runChecks(testsOf(pillarBtn.dataset.runPillar).map((t) => t.id), "pillar"); return; }
    const open = e.target.closest("[data-open-pillar]");
    if (open) { setView(open.dataset.openPillar); return; }
    const row = e.target.closest(".trow");
    if (row) { selectedId = row.dataset.id; updateRows(); renderDetail(); }
  });

  // rail tabs
  document.querySelectorAll(".tab").forEach((t) =>
    t.addEventListener("click", () => setView(t.dataset.tab)));

  // pillar search - filter rows in place so the input keeps focus
  $("#view").addEventListener("input", (e) => {
    if (e.target.id === "audit-words") { updateAuditButtons(); return; }
    if (e.target.id !== "pv-search") return;
    searchQuery = e.target.value.trim().toLowerCase();
    document.querySelectorAll(".trow").forEach((row) => {
      const t = catalog.find((x) => x.id === row.dataset.id);
      if (!t) return;
      const hay = [t.id, t.name, t.pillar, t.category,
                   t.api ? `${t.api.method} ${t.api.path}` : ""].join(" ").toLowerCase();
      row.style.display = (!searchQuery || hay.includes(searchQuery)) ? "" : "none";
    });
  });

  // keyboard: Enter opens a focused pillar card / row
  $("#view").addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    if (e.target.id === "audit-words") { runAudit(); return; }
    const open = e.target.closest("[data-open-pillar]");
    if (open && e.target === open) setView(open.dataset.openPillar);
    const row = e.target.closest(".trow");
    if (row && e.target === row) { selectedId = row.dataset.id; updateRows(); renderDetail(); }
  });
}

boot();
