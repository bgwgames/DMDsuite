/* library.js - the Plugin library + Offices shelf.
   DMDsuite is the internal control panel: offices are customer dashboards
   built from products, and this is where you create one, add or remove
   plugins on it, and run its checks. Everything here reaches the engine
   only through the /api/dmd/* door (D9). */
(function () {
  let lib = null;      // {offices, shelf, plugins, ...}
  let busy = null;     // office id currently being checked

  function h(s) { return escapeHtml(String(s == null ? "" : s)); }

  function pluginById(id) {
    return (lib.plugins || []).find((p) => p.id === id) || { name: id };
  }

  async function refresh() {
    lib = await getJson("/api/dmd/library");
    render();
  }

  window.renderLibrary = function (view) {
    const v = document.getElementById("view");
    v.innerHTML =
      '<div id="library-root">' +
      '<h2 class="view-title">Plugin library &amp; offices</h2>' +
      '<p class="view-note">Offices are customer dashboards. Pick a plugin on the ' +
      'shelf to toggle it on or off for the selected office, or run a full office ' +
      'check to prove it still works.</p>' +
      '<div id="lib-body">Loading library\u2026</div></div>';
    refresh().catch((e) => {
      document.getElementById("lib-body").innerHTML =
        '<div class="banner bad">Could not load the library: ' + h(e.message) + '</div>';
    });
  };

  window.updateLibrary = render;

  function render() {
    const box = document.getElementById("lib-body");
    if (!box || !lib) return;
    const offices = lib.offices || [];
    const sel = lib.selected || (offices[0] && offices[0].id) || "";
    const office = offices.find((o) => o.id === sel) || null;

    box.innerHTML =
      officeSection(office, offices) +
      shelfSection(office) +
      createSection();
    wire(office);
  }

  /* ------------------------------------------------------------ offices */
  function officeSection(office, offices) {
    let html = '<div class="card"><h3>Offices</h3>';
    if (!offices.length) {
      html += '<p class="view-note">No offices yet - create the first one below.</p>';
    } else {
      html += '<div class="lib-office-list">';
      for (const o of offices) {
        const on = office && o.id === office.id ? " on" : "";
        html += '<button class="lib-office' + on + '" data-office="' + h(o.id) + '">' +
          '<strong>' + h(o.name) + '</strong>' +
          '<span>' + h(o.company) + ' \u00b7 v' + h(o.version) + '</span>' +
          '<span class="lib-office-plugins">' +
          (o.plugins_on || []).map((p) => '<em>' + h(pluginById(p).name) + '</em>').join("") +
          '</span></button>';
      }
      html += '</div>';
    }
    html += '</div>';
    if (office) {
      html += '<div class="card"><h3>Office check \u2014 ' + h(office.name) + '</h3>' +
        '<p class="view-note">Installs the office on a throw-away engine and runs: ' +
        'install \u2192 health \u2192 panels \u2192 sign-in (password + TOTP) \u2192 ' +
        'jobs round-trip \u2192 whoami.</p>' +
        '<button class="btn" id="lib-check" ' + (busy === office.id ? "disabled" : "") + '>' +
        (busy === office.id ? "Checking\u2026" : "Run office check") + '</button>' +
        '<div id="lib-check-result"></div></div>';
    }
    return html;
  }

  /* -------------------------------------------------------------- shelf */
  function shelfSection(office) {
    if (!office) return "";
    const shelf = (lib.shelf || lib.plugins || []);
    let html = '<div class="card"><h3>Plugin shelf \u2014 ' + h(office.name) + '</h3>';
    html += '<table class="lib-shelf"><thead><tr><th>Plugin</th><th>Kind</th>' +
      '<th>Needs</th><th>State</th></tr></thead><tbody>';
    for (const p of shelf) {
      const isOn = (office.plugins_on || []).includes(p.id);
      const priv = (office.private || []).includes(p.id);
      html += '<tr><td><strong>' + h(p.name) + '</strong> <span class="lib-pid">' +
        h(p.id) + '</span></td>' +
        '<td>' + h((p.kind || "").slice(0, 90)) + '</td>' +
        '<td>' + ((p.requires || []).length
          ? (p.requires || []).map(h).join(", ") : "\u2014") + '</td>' +
        '<td><label class="lib-switch"><input type="checkbox" data-plugin="' +
        h(p.id) + '" ' + (isOn ? "checked" : "") + (priv ? " disabled" : "") + '>' +
        (priv ? "private" : isOn ? "on" : "off") + '</label></td></tr>';
    }
    html += '</tbody></table></div>';
    return html;
  }

  /* ------------------------------------------------------------- create */
  function createSection() {
    return '<div class="card"><h3>New office</h3>' +
      '<p class="view-note">A new office gets its own database and its own product ' +
      'built from the plugins you tick.</p>' +
      '<div class="lib-create">' +
      '<input id="lib-new-name" placeholder="Office name (e.g. Acme Plumbing)">' +
      '<input id="lib-new-company" placeholder="Company (optional)">' +
      '</div>' +
      '<div class="lib-create-plugins">' +
      (lib.plugins || []).map((p) =>
        '<label><input type="checkbox" data-new-plugin="' + h(p.id) + '"' +
        (p.scope === "global" || p.template ? " disabled" : "") + '> ' +
        h(p.name) + (p.template ? ' <em>(template)</em>' : '') + '</label>').join("") +
      '</div>' +
      '<button class="btn" id="lib-create">Create office</button>' +
      '<div id="lib-create-result"></div></div>';
  }

  /* --------------------------------------------------------------- wire */
  function wire(office) {
    document.querySelectorAll(".lib-office").forEach((b) =>
      b.addEventListener("click", () => {
        lib.selected = b.dataset.office;
        render();
      }));

    document.querySelectorAll(".lib-switch input[data-plugin]").forEach((cb) =>
      cb.addEventListener("change", async () => {
        if (!office) return;
        cb.disabled = true;
        try {
          await postJson("/api/dmd/library/switch", {
            office: office.id, plugin: cb.dataset.plugin, on: cb.checked,
          });
          await refresh();
        } catch (e) {
          cb.disabled = false;
          note("lib-check-result", "bad", "Toggle failed: " + e.message);
        }
      }));

    const checkBtn = document.getElementById("lib-check");
    if (checkBtn) checkBtn.addEventListener("click", async () => {
      busy = office.id;
      render();
      try {
        const r = await postJson("/api/dmd/offices/check", { office: office.id });
        lastCheck = r;
        renderCheck(office.id, r);
      } catch (e) {
        lastCheck = { office: office.id, error: e.message };
      } finally {
        busy = null;
        render();
        renderCheck(office.id, lastCheck);
      }
    });

    const createBtn = document.getElementById("lib-create");
    if (createBtn) createBtn.addEventListener("click", async () => {
      const name = document.getElementById("lib-new-name").value.trim();
      if (!name) { note("lib-create-result", "bad", "Give the office a name first."); return; }
      const company = document.getElementById("lib-new-company").value.trim();
      const plugins = Array.from(
        document.querySelectorAll("input[data-new-plugin]:checked"))
        .map((c) => c.dataset.newPlugin);
      createBtn.disabled = true;
      try {
        const r = await postJson("/api/dmd/library/office",
          { company: name, name, plugins });
        lib.selected = (r && r.office && r.office.id) || name.toLowerCase().replace(/\W+/g, "_");
        await refresh();
        note("lib-create-result", "good", "Office created: " + name);
      } catch (e) {
        createBtn.disabled = false;
        note("lib-create-result", "bad", "Create failed: " + e.message);
      }
    });
  }

  let lastCheck = null;
  function renderCheck(officeId, r) {
    if (!r || r.office !== officeId) return;
    if (r.error) { note("lib-check-result", "bad", "Check failed: " + r.error); return; }
    const rows = (r.checks || []).map((c) => {
      const ok = c.status === "pass";
      return '<li class="' + (ok ? "good" : "bad") + '">' +
        (ok ? "\u2713" : "\u2717") + ' <strong>' + h(c.check) + '</strong>' +
        (c.detail ? ' \u2014 ' + h(c.detail) : '') + '</li>';
    }).join("");
    note("lib-check-result", r.passed ? "good" : "bad",
      r.passed ? "All checks passed for " + h(r.name || r.office) + "."
               : "Some checks failed for " + h(r.name || r.office) + ".");
    const el = document.getElementById("lib-check-result");
    if (el && rows) el.innerHTML += '<ul class="lib-checks">' + rows + '</ul>';
  }

  function note(id, cls, text) {
    const el = document.getElementById(id);
    if (el) el.innerHTML = '<div class="banner ' + cls + '">' + h(text) + '</div>';
  }
})();
