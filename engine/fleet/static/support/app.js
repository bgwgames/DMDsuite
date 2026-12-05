/* Support App (SGEN) logic. Talks to the platform only through JSON
   endpoints (D9): /api/fleet/*. Diagnostics are read-only; every
   cross-tenant read is logged by the gateway. */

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

async function loadTenants() {
  try {
    const status = await getJson("/api/fleet/status");
    const sel = $("#tenant-select");
    sel.innerHTML = "";
    if (!status.tenants.length) {
      sel.innerHTML = '<option value="">(no tenants)</option>';
      return;
    }
    for (const t of status.tenants) {
      const opt = document.createElement("option");
      opt.value = t.id;
      opt.textContent = `${t.name} (${t.id}) - ${t.env}, v${t.version}`;
      sel.appendChild(opt);
    }
  } catch (e) {
    $("#tenant-select").innerHTML = '<option value="">(offline)</option>';
  }
}

async function loadKnowledge() {
  try {
    const out = await getJson("/api/fleet/knowledge");
    const labels = {
      plugins: "plugins", endpoints: "API endpoints",
      decisions: "locked decisions", tests: "test files",
      files: "indexed files", schema: "schema sections"
    };
    const plugin = $("#knowledge");
    plugin.innerHTML = "";
    for (const [key, label] of Object.entries(labels)) {
      const card = document.createElement("div");
      card.className = "kb-card";
      card.innerHTML = `<div class="n">${out.bundle[key] ?? 0}</div>
                        <div class="l">${label}</div>`;
      plugin.appendChild(card);
    }
  } catch (e) {
    $("#knowledge").innerHTML = '<p class="side-note">Knowledge bundle unavailable.</p>';
  }
}

$("#run-diag").addEventListener("click", async () => {
  const tid = $("#tenant-select").value;
  const out = $("#diag-out");
  if (!tid) { out.textContent = "Pick a tenant first."; return; }
  out.textContent = "Running diagnostics...";
  try {
    const resp = await fetch(`/api/fleet/tenants/${tid}/diagnostics`);
    const body = await resp.json();
    out.textContent = JSON.stringify(body, null, 2);
  } catch (e) {
    out.textContent = `Could not reach the tenant: ${e}`;
  }
});

loadTenants();
loadKnowledge();
setInterval(loadTenants, 10000);
