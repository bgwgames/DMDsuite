# DISPATCH ENGINE - SPECIFICATION (Draft 3 - FULL SAAS)

Status: DRAFT v3. Working folder: C:\Users\Wcd20\Desktop\Dispatch Engine
Reference only, NEVER modified: First Call MDS

=====================================================================
1. WHAT THIS IS
=====================================================================
A dispatch software engine. Plugins are self-contained plugins that plug
into a shared core. You check plugins (and their sub-plugins), the
builder produces one product configuration, and a custom UI is built on
top for each customer. Promise: any combination works together flawlessly,
and removing any plugin breaks nothing - enforced by rules and automated
tests, not by care.

DEPLOYMENT MODEL: FULL SAAS (owner decision, Draft 3). We host everything.
Each business runs as its OWN isolated instance with its OWN database on
our servers. Customers use it through web apps over the internet. There is
no customer-side software to install, update or maintain, and no
on-premise/hub tier (explicitly dropped in Draft 3).

=====================================================================
2. DECISIONS (locked)
=====================================================================
D1. FULL SAAS. We host; every business = one instance + one database on
    our servers. Customers access by phone or computer over the internet.
    Customer data portability is guaranteed: any customer can download a
    verified file of their ENTIRE database at any time (section 8b) -
    leaving is always possible, which is what makes the guarantee honest.
D2. We are building the ENGINE, not a program. First Call is reference
material only (behavior patterns to learn from, never code to port);
it later becomes the first PROGRAM built on Dispatch Engine.
D3. APPS: four of them, all web apps (installable on phones as PWAs).
      a. Office App   - the business's day-to-day dispatch app.
      b. Driver App   - tablet/phone app for drivers in vehicles.
      c. Owner App    - YOUR console across ALL businesses: health,
         versions, plugin sets, usage, database access at the deepest
         level. Runs on our infrastructure; access is yours alone.
      d. Support App  - for your support team: per-customer diagnostics,
         guided troubleshooting, and built-in AI that has learned the
         software to its core and guides the specialist (section 9).
D5. SIGN-IN is a 2FA authenticator app (TOTP - the standard used by
Google Authenticator / Authy), NOT emailed codes. Pure stdlib.
Each user also gets one-time RECOVERY CODES at setup for lost
phones; each code works exactly once.
D4. Build order: CORE completely first; wish-list plugins later.
    Every plugin may carry SUB-FEATURES (optional extras, included
    or not per customer). The mechanic exists for all plugins even if
    not all use it (section 5).
D6. THE FEATURE ENGINE IS ITS OWN LAYER (owner decision, 2026-12-02, Phase 2
    adjustment). The core is GENERIC: it knows nothing about any plugin and can
    serve ANY plugin we ever add. The Plugin Engine (engine/plugins/) is the
    ONLY thing that talks to plugins. Modularity comes from a TOOL CABINET,
    not from a list of plugin "types": a plugin declares in its manifest which
    tools it wants (capabilities), and the Plugin Engine hands over exactly
    those - never the raw database or the raw event board. A new kind of plugin
    (records, reports to an outside accounting system, lookups, behaviour-
    only) is just a different mix of tools; a genuinely new tool is added
    ONCE in contract.py so every plugin on the engine can use it. "kind" is a
    label for reports only and never changes how a plugin is installed.
D7. A plugin that uses a tool it did not declare, writes core data, touches
    another plugin's data, or claims an undeclared table/route/permission
    REFUSES THE BUILD with a plain-English sentence naming the plugin and the
    rule - checked at build time AND blocked at install time (section 5b).
D8. PLUGEN IS THE OFFICIAL NAME OF THE FEATURE ENGINE (owner decision,
    2026-12-02). The Layer 2 Plugin Engine is named PLUGEN: it is the
    foundation that ALL plugins are built on and the ONLY path by
    which any plugin talks to CORE. Plugins may be as diverse as needed -
    almost a universal category - but they are all built on the SAME PLUGEN,
    so every plugin ALWAYS works with CORE without issues (rules 1+2 enforced
    mechanically, D7 build refusal). Phase 3 builds every wish-list plugin
    ON PLUGEN; each plugin ships with the standard PLUGEN guarantee tests proving
    it installs with CORE, talks to CORE only through its declared tools
    and core services, and removes cleanly.
D9. THREE PILLARS + LANGUAGE LOCK-IN (owner decision, 2026-12-02). The
    engine stands on three pillars: CORE (Layer 1), PLUGEN (Layer 2) and
    AGENT - THE UI + AI-DEVELOPMENT PILLAR (Layer 4). Languages are locked
    for the life of the software until a major engine update: CORE, PLUGEN
    and AGENT's own code are Python 3, standard library only (no third-party
    packages, ever); AGENT's UIs are built from the LANGUAGE PILE - HTML +
    CSS + JavaScript + TypeScript. TypeScript is compiled to JavaScript at
    build time; the client only ever runs HTML/CSS/JS. Every UI (Office,
    Driver, Owner, Support) is built on AGENT's design system and talks to
    CORE/PLUGEN ONLY through the JSON API - that is the single door; no other
    language enters the engine.
D10. THE JSON API IS A PERFORMANCE CONTRACT (owner decision, 2026-12-02):
    it must be fast and efficient, because passing information takes time.
    Rules: endpoints return only what is asked (lean payloads); list
    endpoints paginate; related data the UI needs together is batched into
    one call; stable data (panels, own profile) is cached by the client
    instead of re-fetched; SQLite runs in WAL mode for cheap reads; each
    business has its own process so tenants cannot slow each other down.
    Speed is measured (diagnostics + load test before release), not
    assumed.
D11. FOURTH PILLAR: SGEN - THE SERVER/PLATFORM ENGINE (owner decision,
    2026-12-02). The engine stands on four pillars: CORE, PLUGEN, AGENT and
    SGEN (engine/fleet/). SGEN hosts and protects the other three: the
    fleet runner (one isolated process + database per business,
    subdomain routing), staged updates (practice first, then all
    tenants), nightly cross-location platform backups, and the home of
    the Owner App and Support App on our side (built on AGENT; every
    cross-tenant action logged). SGEN is Python 3 stdlib only and is
    built last (Phase 5) - it is the stage the other pillars run on.
D12. UI QUALITY BAR (owner decision, 2026-12-02): every Dispatch Engine
    UI must be professional-grade - fluid, detailed, current, never cheap
    or dated. Mechanism: AGENT ships a DESIGN SYSTEM before any customer
    screen - design tokens (color, type, spacing), a reusable component
    library, motion standards (hardware-accelerated, 60fps transitions),
    responsive layouts for phone/tablet/desktop and accessibility rules;
    every panel must meet the standard before release (a polish pass with
    the same culture as tests). The D9 lock-in covers the DOOR, not the
    paint: frameworks, libraries and client plugins inside
    HTML/CSS/JS/TS may evolve freely; a genuinely new web platform
    capability is a "major engine update" per D9.
D13. DMDsuite - THE MAINTENANCE DASHBOARD (owner decision, 2026-12-02):
    a UI + test engine that verifies Dispatch Engine at its deepest.
    Runs pillar suites on a throw-away SYNTHETIC instance proving CORE,
    PLUGEN and the JSON API door communicate correctly end to end (SGEN
    checks joined the registry when engine/fleet landed on 2026-12-03), using
    FAKE DATA ONLY - accounts tagged "dmd_*", jobs tagged "[DMD-TEST]", emails
    on .invalid; tests
    NEVER use real information. It also attaches to a RUNNING
    practice/staging instance over its JSON API to verify live responses,
    permissions and speed (D10) while the software is running. Rule: live
    mode is never pointed at production. Built in dmdsuite/ (Python 3
    stdlib engine + Language Pile UI per D9); SGEN hosts it when SGEN
    ships. Its first run caught a real CORE bug (JSON API body reads
    deadlocked on a live server) - the dashboard proves its own worth.
    The dashboard UI is AGENT's FIRST APP: it is built from AGENT design
    tokens (dmdsuite/tokens.py -> static/tokens.json: color, type,
    spacing, radii, motion, layout, accessibility), the first artifact of
    the D12 design system; its own suite verifies the token contract and
    that the UI reaches the engine only through JSON endpoints. Naming:
    the pillar card for the API is labeled "JSON API" (never "AGENT door")
    so no reader has to guess what the door means. Its checks form a
    Swagger-style registry (dmdsuite/suites.py, 2026-12-03): every check is
    an independent entry - id, pillar, category, description, the API
    contract it proves - runnable on its own or by pillar through
    /api/dmd/run; GET /api/dmd/tests lists the whole catalog and
    GET /api/dmd/info reports the engine, its languages + versions and the
    AGENT pillar. The AGENT pillar is the guardrail that holds an EXTERNAL
    AI to the D rules: locked prompts, the seven-agent order, the PLUGEN
    guarantee over anyone's say-so, a forbidden-pattern security scan,
    product-scope enforcement, knowledge retrieval and the stdlib import
    scan.
D14. THE ENGINE DEVELOPS SOFTWARE, NOT JUST OPERATES IT (owner decision,
    2026-12-02; wording restated by D17 on 2026-12-03). Dispatch Engine is a
    dispatch software development platform: the same engine produces many
    products - First Call (mortuary), towing, medical transportation, courier,
    trucking, taxi, field service, equipment rental - each inheriting shared
    CORE/PLUGEN functionality while keeping its own branding, UI, plugin
    set and business rules. AGENT builds user interfaces to the D12 bar and
    builds plugins from plain-English customer requests, talking to
    PLUGEN and following the locked D rules. Every request is worked by seven
    agents in fixed order: Architect (plans + dependencies), Designer
    (UIs), Developer (implementation), QA (tests + regressions), Security
    (vulnerabilities + permissions), Reviewer (independent code review),
    Documentation (engine knowledge). AGENT is a PERMANENT part of the
    engine and is the standard an EXTERNAL AI follows: it hands over the
    knowledge slice, the seven locked prompts and the guarantee, and it
    runs no model of its own (D17). Built plugins carry a scope: GLOBAL
    (plugins/ - any product may switch them on) or PRODUCT (products/<name>/
    plugins/ - that product only; same PLUGEN contract, only visibility
    differs). Anything built for the engine is held to the SAME bar as
    hand-written code: it passes AGENT's guarantee (box structure, forbidden
    patterns, scope placement, then the PLUGEN guarantee tests - contract
    check, install on a throw-away instance, clean removal) or it is refused
    in plain English and deleted - nothing half-built ever reaches a product
    (D7 culture).
D15. THE ENGINE KNOWLEDGE SYSTEM (owner decision, 2026-12-02). The engine
    keeps a permanent, automatically maintained index of itself: every
    plugin and its purpose, every UI component and design token,
    every API endpoint, the database schema with relationships, dependency
    graph between plugins, design/coding standards, locked decisions,
    tests, and file locations with one-line purposes. It is rebuilt from
    source (engine/knowledge/) - never hand-edited - so it can never drift
    from the truth. AGENT hands an EXTERNAL AI ONLY the entries relevant to
    its task instead of the whole codebase: lower token use, faster
    development, and the memory it reads is always the engine's own truth
    (D17 keeps this pillar as AGENT's memory, separate from AGENT's code).
D16. RETIRED 2026-12-03 (was: owner decision, 2026-12-02; resolved Q3).
    This decision made QWEN the LOCAL AI RUNTIME: UGEN AI ran on Qwen hosted
    ON OUR SERVERS behind an Ollama-compatible HTTP API, driven with the
    standard library only (urllib), model name/size in a config file, and a
    deterministic mock adapter so tests stayed green with no model installed.
    Superseded by D17: the model runtime was deleted from the software, so the
    decision no longer describes anything the engine does. It is kept here as
    a record; the parts that mattered survive as fact - the D9 language lock-
    in was never broken by it, and a green test suite needs no model installed.
D17. AGENT IS ONE PILLAR; THE AI IS EXTERNAL (owner decision, 2026-12-03).
    UGEN (the UI engine) and UGEN AI (the built-in developer) MERGED INTO
    AGENT (engine/agent/) - one pillar holding the design system and quality
    bar (D12), the seven-agent standard with locked prompts (D14) and the
    mechanical guarantee; the Engine Knowledge System (engine/knowledge/, D15)
    stays a separate layer as AGENT's MEMORY. The Qwen adapter, the model
    adapters, the model-calling pipeline, engine/ui/, engine/ai/ and the AI
    Development Studio are DELETED: no model, no adapter and no inference
    loop exist anywhere in the software (the ai_config.json setting goes with
    them). AGENT is instead a self-contained HAND-OFF: agent_brief assembles
    the retrieved knowledge slice + the seven locked prompts + the guarantee,
    so an EXTERNAL AI of the owner's choice can build a UI or a plugin
    and stay inside the D RULES - and guarantee.verify_box is the bar its
    output must pass: flat plugin (only .json/.py), manifest id = folder name,
    forbidden-pattern scan, scope placement, then the PLUGEN contract check, an
    install on a throw-away instance and a clean removal; on any failure the
    plugin is deleted and the request is refused in plain English (D7 culture).
    The language lock-in is untouched: AGENT's own code is Python 3 stdlib
    only, AGENT-built UIs are HTML/CSS/JS/TS and reach the engine only through
    the JSON API door. Pillar naming for humans: CORE, PLUGEN, JSON API, AGENT,
    SGEN - five cards, UGEN and UGEN AI never appear again.
D18. THE WORD AUDIT IS THE OWNER'S CLEAN-UP TOOL (owner decision, 2026-12-03).
    Cleaning up a word, a retired name or a whole plugin is done by the OWNER
    typing UP TO FIVE plain words into the dashboard - the "Word audit" rail
    tab, POST /api/dmd/scan - instead of guessing where things live.
    dmdsuite/word_audit.py reads EVERY text file in the repository: the five
    pillars' code, the DMDsuite UI, every test, every plugin, the product
    definitions, the build tooling and BOTH design documents. Per word it
    reports hits, WHICH AREAS they sit in, and each hit's REMOVAL CLASS
    (protected-history | engine-code | ui-code | plugin | test-or-suite
    | code-comment | docs-prose). A line of a design document that names a
    locked decision comes back PROTECTED HISTORY: history is not debt and
    may never be erased to make a grep go quiet. Guardrails: data/, build
    output, caches and binary files are NEVER OPENED (D13 - a maintenance tool
    may not touch a business); the audit WRITES NOTHING, verified byte-for-
    byte; words are capped at five and must be plain (letters, digits and
    . _ -) so no command can hide in the plugin. The deliverable is ONE plain-
    English BRIEF - the exact text to paste into the EXTERNAL AI of D17 -
    stating the rules (NOTHING MAY BREAK, one pass, protected history is not
    debt, live data off limits, the reference copy is read-only, the pillar
    rules D9-D12, update BOTH design documents, report in plain English),
    what each REMOVAL CLASS may be cleaned up and how, and the commands that
    must all be green before the AI calls its work done: python -m unittest
    discover -s tests, the DMDsuite suite (all_green), the SAME audit showing
    the word gone, the product build --check, and the PLUGEN plugin-off plus the
    segregation proof that removing a plugin breaks nothing. If those cannot be
    green the AI must NOT half-delete: it reports what still references the
    word. The audit itself only READS - the removal is the AI's job. Two AGENT
    checks keep it honest: agent.audit.words (the sweep reaches code, UI,
    tests, plugins and documents; the brief carries its instructions) and
    agent.audit.guardrails (five-word cap, plain words only, read-only, closed
    areas never opened, protected history marked).
D21. DMDSUITE IS THE INTERNAL MAIN DASHBOARD (owner decision, 2026-12-04).
     One internal home on :8100 holds everything internal: the five pillar
     check tabs on throw-away synthetic instances (57 checks), the Plugin
     library (plugin_library.py - each office is a product.json check-box
     file: create offices, switch plugins on/off, dependency rules
     enforced), PER-OFFICE CHECKS (office_checks.py - each office's own
     product is built on a throw-away engine and smoke-tested through the
     real JSON door: install, health, panels, signin, jobs, me), live
     checks against a running practice instance, the product website
     preview (site_host.py - one lazy instance, one door, D9) and the Word
     audit (D18). FAKE DATA ONLY - it never touches a business (D13).
     The customer-facing dashboard is OFFICEdash (D22): built on the SaaS
     frontend in saas/ and managed from here through the Plugin library.
D22. THE CUSTOMER DASHBOARD IS OFFICEdash, IT LIVES IN saas/
     (owner decision, 2026-12-04). The customer's dashboard is officially
     called OFFICEdash. It is one repeatable shell built from the AGENT
     design tokens into saas/: fast and fluid (static HTML/CSS/JS, no
     frameworks, no build step), plugin-friendly (the nav and every page
     come from the JSON API: install a plugin and its door appears in
     OFFICEdash with no change to the shell), talking to CORE/PLUGEN only
     through the JSON door (D9). One shell renders EVERY office: the office
     name, brand and plugin set are data, not code, so a new office is a
     product.json + a launch, never a new UI. It supersedes the old
     ui/office_app.html prototype (a reference, not a base).
     STATUS 2026-12-04: shell built in saas/officedash/.

=====================================================================
3. LAYERS
=====================================================================
Layer 1 - CORE (always present in every instance)
    database + schema versioning | accounts, roles, permissions manager
    sign-in: password + 2FA app (TOTP), one-time recovery codes,
    lockout, sessions
    jobs: creation, assignment, status flow, notes
    vehicles + tablet pairing | drivers | schedules/shifts
    office-driver chat | email sending (practice outbox mode)
    automatic backups (bounded, per section 8) | web server + JSON API
    registration desk: any plugin's own /api/<id>/* routes and UI panels are
      served by the core WITHOUT the core knowing what the plugin does
    event bus (the message board - rule 1)
    health/diagnostics + knowledge bundle (section 9)
    data export package (section 8b)

Core mechanic - TRUSTED DEVICE PAIRING (owner decision, 2026-12-02):
    A device (tablet, laptop, phone) is hardware-paired ONCE to exactly
    one target: a VEHICLE (van tablet -> scoped /api/t/* routes for that
    van) or a USER ACCOUNT (the device acts as that person with exactly
    their permissions). After pairing the device authenticates by its
    device id alone - no password is ever typed on the device, so there
    is nothing to phish and nothing to leak. Pairing codes are one-time
    and expire in 15 minutes. The business owner can issue codes for any
    staff member (POST /api/users/<id>/pairing-code) and can UNPAIR any
    device remotely at any time (POST /api/devices/<id>/unpair, both
    users.manage); access dies the moment unpair returns. Re-pairing a
    device moves its binding to the new target; the old target loses it
    immediately. This lives in engine/core/devices.py and is part of the
    core for every product on this engine.

Layer 2 - PLUGEN, THE FEATURE ENGINE (engine/plugins/) - the foundation all
    plugins are built on and the ONLY thing that talks to them (decisions
    D6+D8). Four parts, one contract for every plugin:
      contract.py   the tool cabinet + manifest validation (see 5)
      guard.py      the guarded toolkit a plugin receives (see 5b)
      registry.py   the registration desk: plugin routes + UI panels
      engine.py     discover / check / install / uninstall / knowledge
    It builds the table-ownership map from ALL selected manifests BEFORE any
    plugin runs, so an early plugin is also refused if it reaches into a later
    plugin's data. It installs plugins in dependency order, records each one with
    the tools it declared (installed_features.capabilities), and can REMOVE a
    live plugin, taking away exactly what that plugin created.
    What the core added so it can serve ANY plugin: a registration desk the web
    layer consults for /api/<plugin>/* routes and /api/panels, an event-board
    unsubscribe (removal), a core-table registry the guards use for rule 2,
    and core services exposed to plugins pre-bound to the instance (a plugin can
    act on core data only through core services, never with its own SQL).

Layer 2b - FEATURES (the checkboxes). First release inventory:
    fuel, payroll, quickbooks, crs, valuables, locations (contracted
    sites; funeral homes in Product #1), facility_lookup.
    Future candidates: customer_booking, owner_dashboard, invoicing,
    gps_tracking, photos_at_pickup, multi_site.

Layer 3 - BUILDER
    Reads a product definition file (checked plugins + sub-plugins),
    validates the combination, runs the full test pass, and produces the
    instance configuration. A build that fails anything is NOT deployed
    (rule 3). In SaaS, "deploy" = the fleet runner starts/updates that
    customer's instance (section 8).

Layer 4 - AGENT, THE UI + AI-DEVELOPMENT PILLAR (engine/agent/) - the
    third pillar (D9, restated by D17). The standard every UI in Dispatch
    Engine is built to: the app shell (sign-in with 2FA, device pairing,
    session), the panel loader (reads /api/panels and renders ONLY panels
    for plugins present in this build), the API client layer (the single JSON
    door to CORE/PLUGEN - token handling, errors, batching and caching per
    D10), the branding/theme system, the DESIGN SYSTEM that enforces the D12
    quality bar (tokens, components, motion, responsiveness, accessibility),
    and PWA scaffolding so apps install on phones. That standard is written
    down in engine/agent/README.md; AGENT's own code is Python 3 stdlib only
    and the UIs it governs are built from the LANGUAGE PILE: HTML + CSS +
    JavaScript + TypeScript (TS compiles to JS at build time). Per-customer
    UI = AGENT's design system + branding + which panels shown + labels. The
    Owner and Support apps are built to the same standard; they run on our
    side (Phase 5) rather than in the customer's instance. AGENT also holds
    the seven-agent standard and the guarantee (see the hand-off block
    below) - one pillar, no second AI pillar.

THE DEVELOPMENT HAND-OFF (decisions D14, D15, D17) - sits ABOVE the
four pillars and uses all of them; it is how new software is made ON this
engine:
  engine/agent/       AGENT (D14 + D17): agents.py holds the seven-agent
                      standard (Architect, Designer, Developer, QA, Security,
                      Reviewer, Documentation - fixed order) and each
                      agent's LOCKED PROMPT, every one carrying the D rules;
                      agent_brief is ONE self-contained hand-off - knowledge
                      slice + prompts + guarantee; guarantee.py is the
                      mechanical bar (verify_box) anything built for a
                      product must pass (structure, forbidden patterns,
                      scope, then PLUGEN contract check / install / clean
                      removal) before it may reach a product. AGENT runs
                      NO model, NO adapter and NO pipeline.
  engine/knowledge/   THE ENGINE KNOWLEDGE SYSTEM (D15): rebuilds the
                      index from source (plugins + purpose, schema +
                      relationships, endpoints, design tokens, dependency
                      graph, locked decisions, tests, file map) and serves
                      retrieval - only the slice a task needs. Kept as a
                      separate layer so it is AGENT's MEMORY, not code
                      inside the pillar.
  The EXTERNAL AI      the builder the owner chooses (any AI, any tool):
                      it reads AGENT's brief, writes a plugin or a UI
                      to the D12 bar, and hands the plugin to
                      guarantee.verify_box / the PLUGEN builder, which accepts
                      it or refuses and deletes it. No in-engine console,
                      no Studio: the brief IS the interface.

=====================================================================
4. THE FOUR RULES (what makes it "flawless")
=====================================================================
RULE 1 - Plugins never touch each other's code. They use CORE services
    and EVENTS only. Remove a listener and its event simply goes to
    nobody. Nothing breaks. ENFORCED: a plugin receives an event board that
    refuses any listener or publish it did not declare, and it never sees
    another plugin's tables.
RULE 2 - Each plugin owns its own data, declared in its manifest. Core
    and other plugins never read/write it directly. Removing a plugin
    cleanly removes exactly its data. ENFORCED: the plugin's database handle is
    guarded - writes go only to its declared tables, reads of core tables
    need the 'reference' tool, and reads/writes of another plugin's tables are
    refused by name, with the owning plugin named in the message.
RULE 3 - Every build is tested before deployment: full test suite on the
    exact combination checked, PLUS a segregation pass with each pluggable
    plugin off one at a time, smoke-tested end to end. ENFORCED: the builder
    runs the Plugin Engine's contract check BEFORE packaging (unknown plugins,
    undeclared dependencies, unknown tools, two plugins claiming one table,
    permission namespaces), so a rule-breaking plugin fails the build.
RULE 4 - Dependencies are declared, never assumed. Invalid combinations
    are refused with plain-English messages ("crs needs valuables").
    ENFORCED: the Plugin Engine also installs plugins in dependency order and
    refuses to REMOVE a plugin that a switched-on plugin still needs.

TENANT RULE (SaaS) - Customer isolation is absolute: each business runs
as its own process with its own database file; no code path ever opens
two tenants' data. The Owner App crosses tenants only through core
services that log every access.

=====================================================================
5. FEATURE MANIFEST (the contract each plugin carries)
=====================================================================
plugins/<name>/manifest.json:
    id, name, version
    capabilities:    THE TOOLS this plugin asks the Plugin Engine for (D6).
                     Required. From the cabinet in engine/plugins/
                     contract.py: data, events, permissions, endpoints,
                     panels, settings, reference, services, mail.
                     (A plugin may use ONLY these; anything else is refused.)
    kind:            optional free-text LABEL for reports/the knowledge
                     bundle. NEVER used to decide behaviour - there is no
                     list of plugin types anywhere in the engine.
    requires:        other plugins this one needs (rule 4)
    options:         SUB-FEATURES - optional extras, each with a default
                     [{id, name, default}]   (decision D4)
    tables:          data this plugin owns (rule 2); must not be a core table
                     and may not be shared with another plugin
    permissions:     added to the role manager; must be namespaced
                     "<plugin id>.<name>"
    events:          {publishes: [...], subscribes: [...]} - published
                     events must be namespaced "<plugin id>.<name>"
    ui:              office_panels / driver_panels it provides
A plugin's code implements install(plugin) - it receives the Plugin Engine's
toolkit, never the raw connection or raw event board:
    plugin.table/run/rows   own data only        plugin.on/emit  declared events
    plugin.allow            declared permissions  plugin.route  /api/<id>/* only
    plugin.panel            declared panels       plugin.setting <id>.<key>
    plugin.service("jobs")  a CORE service, pre-bound to this instance
    plugin.mailer / plugin.options (this customer's sub-plugins)
The old 3-argument install(con, bus, cfg) still works; con/bus there ARE the
guarded versions, so an older plugin is held to the same rules. The builder,
UI shell, permissions manager and tests all read the manifest - a plugin
cannot silently do anything undeclared.

=====================================================================
5b. ENFORCEMENT AND CLEAN REMOVAL (what makes the promise mechanical)
=====================================================================
ENFORCEMENT (D7): a plugin that uses an undeclared tool, writes core data,
reads or writes another plugin's data, uses an undeclared table, listens to an
undeclared event, registers an undeclared route/panel/permission, or claims
a core table, gets a plain-English refusal naming itself and the rule
("The plugin 'fuel' tried to write the core table 'jobs'. Only the core writes
core data"). Checked twice: the builder validates every manifest BEFORE
anything runs, and the guarded toolkit blocks the act at install time.
A refused install is rolled back and reported as a BUILD failure, never as
a runtime surprise; and because the builder's segregation pass installs every
plugin, such a plugin can never be packaged to a customer.

CLEAN REMOVAL: PluginEngine.uninstall(id) removes EXACTLY what that plugin
registered - its tables, permission rows and role grants, its routes, its
panels, its namespaced settings, its listeners, its installed_features row.
Nothing else changes: the core is untouched, other plugins never notice, and
the events it listened to simply go to nobody (rule 1). Removal is refused,
in plain English, while another switched-on plugin requires it. Turning a plugin
off in a customer's product.json is therefore a safe operation on a live
instance, not a rebuild gamble.

=====================================================================
6. EVENTS (the message board)
=====================================================================
Core publishes: job.created, job.assigned, job.status_changed,
job.completed, shift.started, vehicle.paired, driver.added,
device.paired, device.unpaired, backup.created.
Plugins publish their own (fuel.logged, crs.sent, ...). Any plugin may
subscribe to any event it declares in its manifest. Events carry plain
data only - never live connections into another plugin.

=====================================================================
7. PRODUCT DEFINITION (your checkbox file)
=====================================================================
products/<name>/product.json:
    name, version
    plugins: { "<id>": {"on": true, "options": {"<sub-plugin>": true}} }
    apps: [office, driver, owner, support]
    branding: company name, logo, colors
Each CUSTOMER gets an instance of a product: their own product.json
(their plugins), their own database, their own address (subdomain or
account routing).

=====================================================================
8. HOSTING, UPDATES AND DISK BUDGET (full SaaS)
=====================================================================
FLEET: our server(s) run one isolated process per business (own DB file,
own port/subdomain). At our expected scale this is simple, cheap and the
strongest possible isolation; a modest VPS hosts many small instances.
UPDATES: we deploy once; every instance runs the new version (staged:
practice/staging first, then all tenants). Customers never install or
update anything - a page refresh is the whole upgrade experience.
DISK BUDGET (per instance): SQLite WAL with bounded journal; backups
bounded to the last 10, oldest auto-deleted; logs rotate with size caps;
VACUUM after schema changes so databases never accumulate dead space.
PLATFORM BACKUPS: nightly copy of ALL tenant databases to a second
location; restores are TESTED (a restore that has never been tried is not
a backup).
SECURITY (non-negotiable from the FIRST customer - we handle funeral-
home records: deceased, families, valuables): encryption at rest for all
tenant data, TLS everywhere, 2FA-app sign-in (TOTP) + lockout + one-time recovery codes,
access logging on every Owner App cross-tenant action, and the export
package (8b) so no customer is ever trapped.

=====================================================================
8b. DATA EXPORT / PORTABILITY (the exit guarantee)
=====================================================================
Any customer can download ONE verified file containing their entire
database + product definition, with a hash of every piece inside (the
verified-package format already built and tested in Phase 1). Same
format is used for our own restores and for moving a tenant between
servers. "You can always leave with your data" is what makes the SaaS
relationship honest - and it doubles as our disaster-recovery unit.

=====================================================================
8c. MOBILE ACCESS
=====================================================================
Full SaaS removes every old obstacle: the apps are installable web apps
(PWA) talking HTTPS to our servers. "Add to home screen" on a phone gives
an app-like Driver/Office app with no store, no install, no tunnel. When
a phone has no connection it shows its last-synced view, clearly marked
offline, read-only - and catches up automatically when signal returns.
No customer-side infrastructure of any kind exists anymore.

=====================================================================
9. OWNER APP AND SUPPORT APP (with the AI knowledge layer)
=====================================================================
OWNER APP: your console across all businesses - fleet health dashboard,
per-tenant versions/plugins/usage, database access at the deepest level,
backup manager, deploy control. Every cross-tenant action is logged.
SUPPORT APP: for your support team - per-customer diagnostics, guided
troubleshooting, and an AI support channel. The engine generates a "knowledge
bundle": machine-readable documentation of itself (every manifest, the
schema with field descriptions, the full event catalog, health checks,
docstrings). An AI given that bundle knows the software down to its core
and how it is supposed to work, and can guide the specialist step by
step ("this table should have N rows", "this event must fire when X",
"run this diagnostic"). The engine also exposes a diagnostics API so the
AI sees what IS happening, not just what SHOULD happen.
SUPERSEDED by D17 (2026-12-03): the engine runs NO model at all -
the bundle is handed to an EXTERNAL AI the owner chooses (the same
hand-off AGENT uses), so no customer data ever leaves our infrastructure
through the engine, and there is no in-engine runtime to host.

=====================================================================
10. TESTING STRATEGY
=====================================================================
    * Core tests: accounts, job flow, events, backup bounds...
    * Each plugin has its own tests (its tables, events, panels).
    * Combination smoke test per build: sign in each role, create job,
      assign, complete end to end.
    * Segregation pass: each pluggable plugin off one at a time; the
      smoke test must still pass.
    * Tenant isolation test: two instances, data never crosses.
    * Plugin Engine tests: every rule is proven with a deliberately BAD plugin -
      a plugin that writes core data, reads another plugin's table, uses an
      undeclared table/tool/event, or claims a core table must be REFUSED,
      in plain English, with nothing left marked as installed.
    * Removal test: uninstall a live plugin - its tables, permissions, routes,
      panels and settings disappear; the core and every other plugin keep
      working; removal is refused while another switched-on plugin needs it.
    * Universality test: plugins of different shapes (owns data / owns nothing /
      registers its own routes+panels+settings) install on ONE engine with
      one contract - no plugin "type" anywhere in the code.
    * Migration guard: Product #1 behavior tests written BEFORE the
      migration so "the engine version does everything the old one did"
      is verified, not assumed.

=====================================================================
11. BUILD PLAN
=====================================================================
Phase 0 - Spec approved.                                    [done]
Phase 1 - Engine skeleton: core layout, manifest format +
          sub-plugins, event bus, builder, test harness, sample
          plugin proving the pipeline, verified export package.   [done]
Phase 2 - Build the engine's CORE fundamentals natively (First Call is a
          behavior reference only, NOT code to port): accounts + 2FA-app
          (TOTP) sign-in + one-time recovery codes + lockout + sessions,
          roles & permissions, jobs, trusted device pairing, vehicles,
          drivers, schedule, chat, mail, bounded backups, health/diagnostics
          - AND THE FEATURE ENGINE (decision D6) as its own layer: tool
          cabinet + manifest contract, the guarded toolkit plugins receive,
          the route/panel registration desk the core consults, clean
          removal, and the machine-readable knowledge bundle. The core
          stays generic: it can serve any plugin we ever add. Cross-platform:
          it runs on our Linux servers; Windows is only our dev plugin. [done]
Phase 3 - Build ALL wish-list plugins ON PLUGEN (decision D8) as plugin
          folders with manifests: fuel, payroll, quickbooks, crs,
          valuables, locations, facility_lookup - every plugin built on the
          SAME PLUGEN foundation, each declaring its TOOLS from the cabinet
          (no plugin "type" to choose), shipped with its own tests PLUS
          the standard PLUGEN guarantee tests (installs with CORE; talks to
          CORE only through declared tools + core services; removal breaks
          nothing); PLUGEN's enforcement + removal tests are the acceptance
          bar for every plugin.
Phase 4 - Build Product #1 (First Call) from checkboxes; full test +
          segregation pass; verify against the original's HOW TO USE
          walkthrough.
Phase 5 - SGEN (the server/platform pillar, D11): fleet runner (one
          process per tenant + subdomains), platform backups, Owner App,
          Support App + knowledge bundle; AGENT's UIs (app shell,
          panel loader, JSON API client, design system per D12, branding,
          PWA install); "how to add a new customer business" document.
          STATUS 2026-12-03: the SGEN core (engine/fleet - fleet runner,
          gateway, tenant, registry, platform backups) is BUILT and covered
          by its own suites; the Owner and Support app UIs remain.
Phase 6 - THE DEVELOPMENT PLATFORM was BUILT 2026-12-02 (engine/
          knowledge/ + engine/ai/ + the AI Development Studio), then MERGED
          AND SHRUNK ON 2026-12-03 (D17): AGENT (engine/agent/: seven agents
          + locked prompts + agent_brief hand-off + guarantee) replaces
          UGEN and UGEN AI as ONE pillar; the Qwen adapter, the model
          adapters, the development pipeline, engine/ui/, engine/ai/,
          dmdsuite/studio.py and static/studio are DELETED, and the Studio's
          two suite checks fold into AGENT's own guarantee checks. The Engine
          Knowledge System REMAINS (D15) as AGENT's memory. product-scoped
          plugins (global vs one product, D14) stay in PLUGEN/builder/
          run.py, now guarded by agent.guarantee.scope.product. Remaining:
          evaluate EXTERNAL models against Dispatch Engine until they build
          to the D12 bar unaided, holding them to AGENT's brief - the engine
          itself never installs or calls a model again.

=====================================================================
12. OPEN QUESTIONS (do not block Phase 2)
=====================================================================
Q1. Hosting: which cloud provider for the fleet (e.g. a VPS on Hetzner /
    DigitalOcean / AWS)? And the domain name customers will use?
Q2. Billing shape: monthly per business, tiered by plugins?
    (Decide before first sale, not before Phase 2.)
Q3. RESOLVED by D16 on 2026-12-02, then SUPERSEDED by D17 on 2026-12-
    03: the engine runs no model at all, so no customer data can leave our
    infrastructure through it. Which external AI the owner uses (and where
    it runs) is the owner's choice and never engine code - AGENT only sets
    the rules that AI's work must pass.


DMDsuite - the internal main dashboard (rebuilt 2026-12-04)
-----------------------------------------------------------
DMDsuite (:8100) is the ONE internal home (D21): the five pillar check tabs
on throw-away synthetic instances (57 checks, 0 fail, 0 skip), the Plugin
library (offices as product.json check-box files with dependency rules),
per-office checks (each office's own product built on a throw-away engine
and smoke-tested through the real JSON door), live checks against a running
practice instance (never production, D13), the product website preview
behind /api/dmd/website/* (one lazy instance, one door, D9) and the Word
audit (D18). DMDsuite contains nothing else: no outside software, no outside
data, no outside door. The customer-facing dashboard - OFFICEdash - is built
from the design tokens into saas/ (D22).
