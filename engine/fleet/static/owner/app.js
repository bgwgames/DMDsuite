/* Owner App (SGEN) logic. Talks to the platform only through JSON
   endpoints (D9): /api/fleet/*. Every action here is cross-tenant and
   gets logged by the gateway. */

const $ = (s) => document.querySelector(s);

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
}

async function getJson(url) {
  const resp = await fetch(url);
  return resp.json();
}

async function postJson(url, body) {
  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {})
  });
  return resp.json();
}

function healthBadge(t) {
  if (t.health === "ok") return `<span class="badge ok">healthy</span>`;
  if (t.health === "degraded") return `<span class="badge warn">degraded</span>`;
  if (t.running) return `<span class="badge down">starting / down</span>`;
  return `<span class="badge none">stopped</span>`;
}

function renderTenants(tenants) {
  const tb = $("#tenants tbody");
  tb.innerHTML = "";
  tenants.forEach((t, i) => {
    const tr = document.createElement("tr");
    tr.style.animationDelay = `${Math.min(i * 35, 300)}ms`;
    const verb = t.running ? "stop" : "start";
    tr.innerHTML =
      `<td><strong>${escapeHtml(t.name)}</strong><br>
         <span class="detail">${escapeHtml(t.id)}</span></td>` +
      `<td>${escapeHtml(t.product)}</td>` +
      `<td><span class="badge env">${escapeHtml(t.env)}</span></td>` +
      `<td>${escapeHtml(t.version)}</td>` +
      `<td class="num">${t.port}</td>` +
      `<td>${healthBadge(t)}</td>` +
      `<td class="num"><button class="row-btn" data-verb="${verb}"
          data-id="${escapeHtml(t.id)}">${verb}</button></td>`;
    tb.appendChild(tr);
  });
  if (!tenants.length) {
    tb.innerHTML = `<tr><td colspan="7" class="detail">
      No tenants registered yet.</td></tr>`;
  }
}

function renderBackups(backups) {
  const plugin = $("#backups");
  if (!backups.length) {
    plugin.innerHTML = `<p class="empty">No backups yet.</p>`;
    return;
  }
  plugin.innerHTML = "";
  for (const b of backups) {
    const when = new Date((b.created || 0) * 1000)
      .toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
    const row = document.createElement("div");
    row.className = "backup-row";
    row.innerHTML =
      `<span class="name">${escapeHtml(b.name)}</span>` +
      `<span>${escapeHtml(when)} &middot; ${b.tenants.length} tenant(s)</span>` +
      `<span style="margin-left:auto;display:flex;gap:8px">` +
      `<button class="row-btn" data-op="verify" data-name="${escapeHtml(b.name)}">verify</button>` +
      `<button class="row-btn" data-op="test-restore" data-name="${escapeHtml(b.name)}">tested restore</button>` +
      `</span>`;
    plugin.appendChild(row);
  }
}

function renderActions(actions) {
  const tb = $("#actions tbody");
  tb.innerHTML = "";
  if (!actions.length) {
    tb.innerHTML = `<tr><td colspan="4" class="detail">
      No cross-tenant actions logged yet.</td></tr>`;
    return;
  }
  for (const a of actions.slice(0, 25)) {
    const tr = document.createElement("tr");
    tr.innerHTML =
      `<td class="detail">${new Date(a.ts * 1000).toLocaleTimeString()}</td>` +
      `<td>${escapeHtml(a.action)}</td>` +
      `<td class="detail">${a.tenant ? escapeHtml(a.tenant) : "&mdash;"}</td>` +
      `<td class="detail">${escapeHtml(a.detail || "")}</td>`;
    tb.appendChild(tr);
  }
}

async function refresh() {
  try {
    const status = await getJson("/api/fleet/status");
    renderTenants(status.tenants);
    renderBackups(status.backups);
    const log = await getJson("/api/fleet/actions");
    renderActions(log.actions);
  } catch (e) {
    console.error(e);
  }
}

$("#refresh").addEventListener("click", refresh);
setInterval(refresh, 5000);

$("#tenants").addEventListener("click", async (ev) => {
  const btn = ev.target.closest("button[data-verb]");
  if (!btn) return;
  btn.disabled = true;
  await postJson(`/api/fleet/tenants/${btn.dataset.id}/${btn.dataset.verb}`, {});
  refresh();
});

$("#backups").addEventListener("click", async (ev) => {
  const btn = ev.target.closest("button[data-op]");
  if (!btn) return;
  btn.disabled = true;
  const out = await postJson(
    `/api/fleet/backups/${btn.dataset.name}/${btn.dataset.op}`, {});
  $("#backup-result").textContent = out.ok
    ? `${btn.dataset.name}: ${btn.dataset.op} ok.`
    : `${btn.dataset.name}: ${btn.dataset.op} - ${out.problems.join(", ")}`;
  refresh();
});

$("#do-backup").addEventListener("click", async () => {
  const btn = $("#do-backup");
  btn.disabled = true; btn.textContent = "Backing up...";
  try {
    const out = await postJson("/api/fleet/backups/run", {});
    $("#backup-result").textContent = out.restore_tested
      ? `Backup ${out.backup} written - restore tested ok.`
      : `Backup ${out.backup} written - PROBLEMS: ${out.problems.join(", ")}`;
  } finally {
    btn.disabled = false; btn.textContent = "Run platform backup";
    refresh();
  }
});

$("#do-rollout").addEventListener("click", async () => {
  const version = $("#rollout-version").value.trim();
  if (!version) {
    $("#rollout-result").textContent = "Enter a version first.";
    return;
  }
  const btn = $("#do-rollout");
  btn.disabled = true; btn.textContent = "Rolling out...";
  try {
    const report = await postJson("/api/fleet/rollout", { version });
    const lines = report.stages.map(s =>
      `${s.tenant}: ${s.ok ? "ok" : "FAILED"}`).join(", ");
    $("#rollout-result").textContent =
      `Rollout ${report.status === "complete" ? "complete" : report.status} - ${lines}`;
  } finally {
    btn.disabled = false; btn.textContent = "Run staged rollout";
    refresh();
  }
});

refresh();
