# HANDOFF - Read this first
Last updated: 2026-12-03. If this file and ENGINE-SPEC.md disagree, the spec wins;
update BOTH when decisions change.

=====================================================================
WHO WE ARE / WHAT WE ARE BUILDING
=====================================================================
The owner is NOT a coder. They make product decisions; the AI writes all
code. Plain-language explanations are required in chat replies.

We are building **Dispatch Engine**: a dispatch software ENGINE, not a
program. Plugins are self-contained plug-in plugins (checkboxes with
optional sub-plugins) that attach to a shared core. The owner checks
plugins for a customer business, the builder validates + tests + packages
the product, and a custom UI is built on top.

THE ENGINE STANDS ON FOUR PILLARS (decisions D9+D11): CORE (the always-on
heart), PLUGEN (the plugin engine - the foundation every plugin is
built on), AGENT (the UI + AI-development pillar - the foundation every
UI is built on AND the standard any EXTERNAL AI builds to) and SGEN (the
server/platform engine - hosts and protects the other three). Languages
are locked until a major engine update: CORE + PLUGEN + SGEN + AGENT's own
code = Python 3 stdlib only; the screens AGENT builds use the LANGUAGE
PILE (HTML, CSS, JavaScript, TypeScript) and talk to CORE/PLUGEN ONLY
through the JSON API. Every UI must be professional-grade per the D12
quality bar (AGENT ships the design system before any customer screen).

Pillar naming since 2026-12-03 (decision D17): five cards - CORE, PLUGEN,
JSON API, AGENT, SGEN. UGEN and UGEN AI never appear again in live code
or UI; AGENT runs NO model (D16 retired) - an EXTERNAL AI reads AGENT.

The promise: any combination of plugins works together flawlessly, and
removing any plugin breaks nothing - enforced by rules + automated
tests (see ENGINE-SPEC.md sections 4-5).

DEPLOYMENT: FULL SAAS (owner decision, spec Draft 3). We host everything;
each business = one isolated process + one SQLite database on our servers.
No customer-side software, no on-prem/hub tier (explicitly dropped).
Customers get web apps (Office, Driver) that install on phones as PWAs.

FIRST PROGRAM: First Call (a funeral-removal dispatch app) will later be
the first program built ON this engine. It is a behavior REFERENCE ONLY -
never code to port. Its source lives at
"C:\Users\Wcd20\Desktop\First Call MDS - Copy" and must NEVER be
modified by the AI.

THE ENGINE DEVELOPS SOFTWARE, NOT JUST OPERATES IT (decision D14, restated
by D17): Dispatch Engine is an AI-powered dispatch software development
platform. The same engine produces many products (First Call mortuary,
towing, medical transportation, courier, trucking, taxi, field service,
equipment rental) - each inheriting shared CORE/PLUGEN functionality while
keeping its own branding, UI, plugin set and business rules. AGENT is
a PERMANENT part of the engine and is SELF-CONTAINED: IT RUNS NO MODEL.
What AGENT holds is the standard a developer must meet: the UI foundation
+ DESIGN SYSTEM (D12), the seven agents in fixed order (Architect, Designer,
Developer, QA, Security, Reviewer, Documentation) with each role's
responsibility and prompt LOCKED to the D rules, the hand-off package an
EXTERNAL AI reads (engine.agent.agent_brief) and the mechanical bar its
work must pass - the PLUGEN guarantee tests (contract check -> install on
a throw-away instance -> clean removal), the forbidden-pattern security
scan and product-scope placement - or the plugin is deleted and the request
refused in plain English. The EXTERNAL AI (any model, OUTSIDE the engine)
reads AGENT + the Engine Knowledge System (D15) and stays inside the D
rules whether it agrees or not. The old in-engine Qwen runtime, model
adapters, development pipeline and AI Studio are GONE (D17).

=====================================================================
FOLDER MAP (this folder: C:\Users\Wcd20\Desktop\Dispatch Engine)
=====================================================================
ENGINE-SPEC.md      the full design; owner approves changes
HANDOFF.md          this file
engine/core/        the always-on core (see status below)
  db.py             SQLite + schema (WAL mode, disk-budget rules)
  events.py         EventBus - the message board (rule 1 of the spec)
  jobs.py           job lifecycle: open->assigned->in_progress->completed/cancelled
  totp.py           RFC 6238 TOTP in pure stdlib (2FA apps)
  accounts.py       users, pbkdf2 password hashing, 2FA enrollment +
                    one-time recovery codes (stored hashed)
  auth.py           sign-in = password + TOTP or recovery code; lockout
                    (5 fails/15min -> locked 15min); bearer sessions 12h
  perms.py          roles & permissions; owner role seeded with all of
                    CORE_PERMISSIONS; new roles start empty
  mail.py           OutboxMailer (practice, writes data/outbox.txt) +
                    SmtpMailer (production); mode in settings key "mail"
  devices.py        TRUSTED DEVICE PAIRING (core mechanic): pair a
                    device to a user OR a vehicle; one-time codes (15min);
                    owner remote-unpair kills access instantly
  vehicles.py       vehicles + vehicle-scoped pairing wrappers
  drivers.py        drivers with optional home vehicle
  schedule.py       shifts: add, validate, lookup who is on shift
  chat.py           office-driver chat, 24h window
  backups.py        bounded backups: online snapshot, keep last 10,
                    oldest auto-deleted; maybe_backup() for the nightly loop
  health.py         diagnostics report (read-only): integrity, schema,
                    plugins, owner check, disk budget, counts - the
                    foundation of the Owner + Support apps
  web.py            JSON API: /api/health, /api/auth/signin, /api/me,
                    open /api/pair (device redeems code), scoped /api/t/*
                    van routes, permission-gated jobs/drivers/vehicles/
                    shifts/chat/devices routes, PLUS the plugin desk:
                    any plugin's own /api/<id>/* routes and /api/panels are
                    served WITHOUT the core knowing what the plugin does
  migrate.py        verified export/import package (hash of every file;
                    import verifies ALL hashes before writing anything)
engine/plugins/    PLUGEN - THE FEATURE ENGINE (Layer 2, decisions D6+D8):
                    the foundation ALL plugins are built on and the
                    ONLY thing that talks to plugins; the core stays generic
engine/agent/       AGENT - THE UI + AI-DEVELOPMENT PILLAR (Layer 4,
                    decisions D9+D17): one pillar holding the UI standard
                    (app shell, panel loader, JSON API client, DESIGN
                    SYSTEM per D12, branding, PWA - LANGUAGE PILE, in
                    README.md), the seven agents + locked prompts
                    (agents.py) and the mechanical bar an EXTERNAL AI's
                    work must pass (guarantee.py: verify_box). AGENT's
                    own code is Python 3 stdlib only and it runs NO model.
                    BUILT 2026-12-03 (was engine/ui/ + engine/ai/).
engine/fleet/       SGEN - THE SERVER/PLATFORM ENGINE (decision D11): fleet
                    runner (one process + DB per business), subdomain
                    routing + gateway, staged updates (practice first),
                    platform backups, home of the Owner + Support apps.
                    Python 3 stdlib only. BUILT 2026-12-03 (registry/runner
                    /tenant/gateway/backups) and covered by two REAL SGEN
                    suite checks - no more skips.
engine/knowledge/   THE ENGINE KNOWLEDGE SYSTEM (decision D15): AGENT's
                    permanent memory of itself, rebuilt from source - every
                    plugin + purpose, schema + relationships, endpoints,
                    design tokens, dependency graph, locked decisions, tests
                    and the file map. Retrieval hands an EXTERNAL AI only the
                    slice a task needs - never the whole index.
  index.py          build_index(root) + the per-section builders
  retrieve.py       retrieve() / context_pack() - relevant entries only
products/<name>/plugins/  OPTIONAL per-product plugin folder (D14): plugins
                    here are visible to THAT product only; same PLUGEN
                    contract. run.py + tools/build.py pass it as an extra
                    root to the Plugin Engine.
dmdsuite/           DMDsuite - THE MAINTENANCE DASHBOARD (decision D13):
                    verifies Dispatch Engine at its deepest, FAKE DATA
                    ONLY, synthetic + live modes; AGENT's FIRST APP, built
                    from design tokens (tokens.py -> static/tokens.json)
  suites.py         pillar suites on a throw-away synthetic instance:
                    CORE checks, PLUGEN<->CORE channel proofs (a synthetic
                    "dmd_ping" plugin), JSON API door checks incl. D10 speed
                    baseline + UI/token contract checks, the AGENT pillar
                    (order, locked prompts, brief, guarantee approved/refused
                    + security scan + scope, knowledge, stdlib lock-in) and
                    two REAL SGEN checks. 57 checks (incl. the two WORD AUDIT
                    checks, D18, and the plugen.library office-library check),
                    all green, none skipped.
  office_checks.py  PER-OFFICE CHECKS (D21): builds a throw-away engine from
                    each office's own product.json (plugins, switches, private
                    plugins), signs a fake owner in through the real JSON door
                    and runs the smoke set (install, health, panels, signin,
                    jobs, me) - on a temporary database, deleted after
  plugin_library.py THE OFFICE LIBRARY (D21): offices live as product.json
                    check-box files; create an office, switch its plugins on
                    and off, dependency rules enforced, never touches live data
  site_host.py      ONE lazy live instance of the website plugin (its own DB
                    under %LOCALAPPDATA%\DMDsuite\site) mounted under
                    /api/dmd/website/* - the product website preview, D9 one door
  live_client.py    attaches to a RUNNING practice/staging instance over
                    its JSON API (health, panels, signed-out refusal,
                    optional tagged fake job round-trip); never production
  dashboard.py      local web app: python -m dmdsuite.dashboard [port]
                    (default :8100) - THE INTERNAL MAIN DASHBOARD (D21);
                    endpoints /api/dmd/run, /live, /last, /tests, /info,
                    /scan (D18), /library + /library/office + /library/switch
                    and /offices/check (D21), /website/* preview
  static/           the UI itself (Language Pile): index.html, style.css
                    (built from tokens), app.js, library.js, site.html,
                    tokens.json, logo.png (brand logo + favicon)
   word_audit.py     THE OWNER'S CLEAN-UP TOOL (D18): up to 5 plain words in;
                     a READ-ONLY sweep of EVERY text file (the five pillars,
                     this UI, the tests, every plugin, the products, BOTH design
                     docs), hits grouped by AREA + REMOVAL CLASS, and ONE
                     plain-English BRIEF an EXTERNAL AI can act on - rules
                     first, protected history marked DO NOT ERASE, then the
                     commands that must all stay green before the work is
                     accepted
plugins/           one folder per plugin + manifest.json contract
  sample/           pipeline-proof plugin (subscribes job.completed,
                    sub-plugin "notes" toggles the listener)
  _template/        copy this folder to create a new plugin; it shows every
                    tool (data, events, permissions, endpoints, panels)
products/first_call/product.json   the checkbox file for Product #1
tools/build.py      python tools\build.py first_call [--check]
                    validate -> run ALL tests -> package dist\*.zip
run.py              python run.py [product] - local dev server :8000
tests/              unittest; MUST stay green; a red suite blocks builds

=====================================================================
STATUS: WHAT IS BUILT AND PROVEN (as of 2026-12-04)
=====================================================================
ALL GREEN: 138/138 tests pass (python -m unittest discover -s tests) -
re-verified 2026-12-04 after the DMDsuite rebuild (D19-D21). DMDsuite:
57 registered checks - CORE 18, PLUGEN 14, JSON API 8, AGENT 15 (incl. the 2 WORD AUDIT checks), SGEN 2 -
0 fail, 0 skip. Builder packages dist\first_call-0.1.0.zip after the
full test run.

THIS SESSION (2026-12-04, latest) - OFFICEdash + THE GREAT CLEAN-UP
(owner decisions D21-D22):
  [x] D21 RECORDED: DMDsuite is the INTERNAL MAIN DASHBOARD on :8100 -
        Overview, the five pillar tabs, Plugin library (offices + check
        boxes), Office checks, Live checks, Word audit, About, plus the
        product website preview behind /api/dmd/website/*. office_checks.py
        smoke-tests each office's own product on a throw-away engine.
  [x] D22 RECORDED + BUILT: the customer dashboard is officially named
        OFFICEdash; one repeatable shell in saas/officedash/ - static
        HTML/CSS/JS from the design tokens, no frameworks; nav and pages
        come from the JSON API so a plugin installs and its door appears
        with no change to the shell; one shell renders every office
        (office name/brand/plugins are data, not code).
  [x] CLEAN-UP (owner order): DMDsuite now shows no trace of anything that
        is not DMDsuite - verified with a word scan of every DMDsuite file
        (code, UI, tests): zero hits. Dead CSS blocks deleted; the design
        documents carry no history of removed projects - the decisions
        register holds only live decisions (D21, D22).
  [x] VERIFIED: python -m unittest discover -s tests -> all OK; DMDsuite
        suite -> 57/57 pass, 0 fail, 0 skip (re-run 2026-12-04 via
        suites.run_all(): {"pass": 57, "fail": 0, "skip": 0}).
  [x] PHYSICAL CLEAN-UP (2026-12-04): 544 test-debris folders in
        unsloth-tmp/ deleted; 25 junk files (tmp*.txt, _*.txt scratch,
        old logs, the superseded ui/office_app.html prototype) moved to
        _archive/junk_sweep_2026-12-04/. Root now holds only live code,
        docs, launchers, data, and the backup zip (kept until owner says
        delete).
  [ ] NEXT: the real model runner. The dmdagent plugin is ready - it
        defaults to http://127.0.0.1:11434/v1 (loopback only, guard in
        plugin.py), settings can point it at any OpenAI-compatible local
        endpoint. This machine has NO ollama and NO winget yet, so the
        runner install is the one open step before "a running model with
        access to everything" is live.

THIS SESSION (2026-12-03) - THE WORD AUDIT (owner request: "lets
  build a test into DMDsuite that allows you to type a word in and the test
  looks for through every single piece of code, the user interface, tests,
  plugins etc ... it needs to take up to 5 separate words ... we get a
  summary back and I can feed it to AI and this test will also have
  information in the summary to tell AI these things need to be removed and
  cleaned up and it cant break anything in the process"):
  [x] D18 RECORDED in ENGINE-SPEC.md (mirrored here): the WORD AUDIT is the
        OWNER's clean-up tool. The AUDIT only READS; the removal is the
        EXTERNAL AI's job; the BRIEF is what keeps that AI inside the D RULES.
  [x] dmdsuite/word_audit.py: up to 5 PLAIN words (letters, digits and
        . _ - only, so no command can hide in the plugin; deduped
        case-insensitively; whole-word match so engine-chip counts but
        engine_chip does not). The sweep skips __pycache__, data/, dist/,
        logs, venvs, node_modules, backups and binary files; text files up
        to 400 KB. Hits are grouped by AREA (CORE, PLUGEN, AGENT, SGEN,
        ENGINE KNOWLEDGE, ENGINE, DMDsuite UI, DMDsuite, TESTS, FEATURE
        BOXES, PRODUCTS, BUILD TOOLING, DESIGN DOCS) and labelled with a
        REMOVAL CLASS (protected-history, engine-code, ui-code, plugin,
        test-or-suite, code-comment, docs-prose) - each class carries the
        one action the AI may take.
  [x] build_brief(): the copy-paste block for the external AI - mission line,
        THE RULES YOU MUST FOLLOW (NOTHING MAY BREAK, ONE PASS, PROTECTED
        HISTORY IS NOT DEBT, LIVE DATA IS OFF LIMITS, the reference copy is
        read-only, the pillar rules D9-D12, UPDATE THE SHARED MEMORY, REPORT
        IN PLAIN ENGLISH), the per-class permission, the whole file list,
        per-word examples, HIT COUNT BY CLASS, and the VERIFY list that must
        ALL be green before the AI may call its work done. If it cannot be
        green: no half-deletion - it reports what still references the word.
  [x] Python hits are told apart with tokenize: a docstring or comment line
        is docs-prose / code-comment, a real statement is engine-code; a
        file that will not tokenize is treated as live code (conservative).
        Design documents that name a locked decision (a line containing
        "D<n>") come back PROTECTED HISTORY, never cleanup work.
  [x] Dashboard door (D9): POST /api/dmd/scan {"words": [...]} and GET
        /api/dmd/scan/last; a bad word list returns 400 with the plain-English
        refusal, never a stack trace. New rail tab "Word audit": the word
        plugin, per-word verdict / areas / classes / file table, the BRIEF in
        its own plugin, and a Copy button (clipboard, falling back to select-
        then-Ctrl+C). Fix on the way: app.js PILLAR_ORDER still listed
        UGEN + UGEN AI (dead rail tabs, against D17) - now the five real
        pillars, and the rail group label reads "The five pillars".
  [x] TWO AGENT checks registered: agent.audit.words (the sweep reaches
        engine code, UI, tests, plugins and documents; an absent word reports
        NOT PRESENT; the brief carries its instructions) and agent.audit
        .guardrails (6 words / 1 character / spaces / punctuation / none
        all refused; only core.py + ENGINE-SPEC.md opened - data/business.db
        and __pycache__ never; the locked-decision line marked PROTECTED
        HISTORY; the tree left byte-for-byte unchanged). 56 checks, all
        green, none skipped.
  [x] tests/test_dmdsuite.py: class WordAudit (8 tests) - the scan door
        and its remembered result, POST-only + the 400 refusal, the whole-
        engine sweep reaches every area, word cleaning + dedupe + the 5-word
        cap, closed areas never opened, the read-only proof on a throw-away
        tree, the brief carries its instructions, the CLI refuses in plain
        English. 116/116 green. The audit's own probe words are BUILT AT
        RUNTIME: written whole in the source, the audit would honestly find
        them there.
  NEXT: (1) after an AI clean-up pass, diff two audits (before/after) into a
        "gone report" - the word left, and nothing new appeared; (2) the
        audit map could feed Engine Knowledge (engine/knowledge/, D15) so a
        later agent reads the same truth.

THIS SESSION (2026-12-03, earlier) - THE AGENT MERGE (owner decisions:
  "rename UGEN and UGEN AI to AGENT ... merge all of these together";
  "remove the AI out of the software and I want AGENT to be the pillar
  of the UI ... an external AI help build a UI and still stay within the
  D RULES"; plus three confirmed calls: (1) the model runtime is REMOVED
  outright - AGENT runs no model, it is the package an EXTERNAL AI reads;
  (2) engine/agent/ is the pillar folder, engine/knowledge/ stays separate
  as AGENT's memory; (3) the seven agents + order + locked prompts survive
  as the standard an EXTERNAL AI must follow):
  [x] D17 RECORDED in ENGINE-SPEC.md: AGENT replaces UGEN + UGEN AI.
       D16 RETIRED 2026-12-03 - removed from the live decision list (dmdsuite/info.py
       LOCKED) but kept as a record line in the spec, so the knowledge index
       still shows it; the index now reports 17 locked decisions.
  [x] engine/agent/ is the pillar: README.md (UI standard + one-door rule
       + D10/D12 bars, folded in from engine/ui/README.md because the UI
       pillar lives here now), agents.py (AGENTS / ORDER / STAGES / RULES /
       agent_prompt + each role's responsibility), guarantee.py (FORBIDDEN
       patterns, target_root, structure check, verify_box = PLUGEN guarantee
       -> security scan -> scope placement, refusal deletes the plugin and
       explains in plain English), __init__.py agent_brief(root, task) =
       the FIRST-CALL package an EXTERNAL AI reads (rules, context pack,
       seven locked prompts, the verify command + what it checks).
  [x] AGENT's memory stays in engine/knowledge/ (index.py / retrieve.py, D15):
       an EXTERNAL AI gets ONLY the slice its task needs, never the whole
       index - proved by a suite check + a test (pack < half the full dump).
  [x] DELETED for good: engine/ai/ (agents.py, model.py, pipeline.py), dmdsuite/studio.py,
       dmdsuite/static/studio/, tests/test_ai.py, the /studio dashboard branch
       + link. Greps for UGEN / studio / Qwen / adapter / pipeline across
       live Python + the static UI return 0 hits; only historical decision
       records (D16, D17, journal entries) keep the old names.
  [x] DMDsuite: FIVE pillar cards - CORE 18, PLUGEN 13, JSON API 8, AGENT 13,
       SGEN 2. The AGENT checks prove team order, hand-off brief, prompts
       locked to the D rules, a good plugin APPROVED (installed on a throw-away
       instance, removed cleanly), a bad plugin REFUSED + deleted, core-table
       claims blocked, the security scan, product-scope placement, knowledge
       retrieval and the stdlib import scan across engine/ + dmdsuite/.
  [x] THE TWO SGEN SKIPS BECAME REAL CHECKS (engine/fleet was built but
       had ZERO coverage): sgen.fleet.runner starts two synthetic tenants
       (practice + production) as separate processes on separate databases,
       stops one and proves the other stays healthy, then runs a staged
       rollout and requires practice-first + both healthy on 0.0.2.
       sgen.platform.backups copies both tenant DBs to a second location,
       verifies hashes, proves the restore, then tampers one byte and requires
       the suite to name the tampered tenant and refuse the restore.
  [x] UI: dashboard About now reads AGENT ("Runs a model? NO - the engine
       runs no model (D17)", who builds, verified-by, the six guarantee
       checks + guardrails); live_client says AGENT door; tokens docstring
       says the AGENT design tokens. No /studio route anywhere.
  NEXT: Owner App + Support App screens (Phase 5 UI work), then wire the
       gateway to serve DMDsuite; the EXTERNAL-AI workflow is documented
       but not yet exercised end to end by a real outside model.


THIS SESSION (2026-12-03, continued) - DMDsuite v0.4: THE BRAND UI REBUILD
(owner decisions: three-color scheme navy blue + orange on a white
background; fluid, easy to read, never messy; tabs on the RIGHT; click a
pillar -> all its tests; details in front of you without scrolling;
run-all shows results in real time with loading bars; DMDsuite must
represent the rest of Dispatch Engine):
  [x] Design tokens rebuilt as the three-color system (dmdsuite/tokens.py
      is the source of truth; static/tokens.json regenerated): white
      background, navy ink for all text and structure, orange for action
      + loading. Pass = solid navy, fail = deep orange, skip = muted
      outline - no green/red anywhere. WCAG AA contrast checked per text
      pairing. The AI Studio was repainted from the same tokens (its
      token-purity check fails the suite on any off-token color).
  [x] New layout (static/index.html + style.css + app.js, Language Pile):
      navy top bar carrying the DMDsuite logo on a white chip (+ favicon),
      D13 safety strip, and a RIGHT-side tab rail - Overview, the six
      pillars (live status dot each), Live checks, About the engine.
      Overview = summary stats + overall progress bar + six clickable
      pillar cards (what it is, check count, pass/fail meter). Clicking a
      pillar (card or tab) opens its full test list beside a FIXED details
      pane: what the check proves, its endpoint contract, and WHY it
      passed/failed - no scrolling to find out. Live checks + About
      (languages & versions, seven-agent UGEN AI team + guardrails,
      locked decisions) keep DMDsuite representing the whole engine.
  [x] Real-time runs: "Run all" / "Run pillar" / per-row Run now fire ONE
      JSON call per check through POST /api/dmd/run {"test": id} with four
      in flight at once (the old single-call run still works for other
      consumers). Results land as they finish: animated loading bar per
      running row, live pillar meters, overall progress + elapsed timer,
      rail status dots. Full 56-check run ~5 s on the owner's machine.
  [x] DMDsuite logo (owner-supplied PNG): dmdsuite/static/logo.png -
      transparent background, 3:1 lockup; its dark-navy wordmark sits on a
      white chip in the navy top bar and is the favicon. dashboard.py now
      serves it as image/png.
  [x] Verified: full DMDsuite suite green through the live server (54
      pass / 0 fail / 2 honest SGEN skips - including the checks that scan
      the dashboard + Studio for off-token colors and confirm both UIs
      only reach /api/dmd/* and /api/studio*); engine unittest suite re-run
      green after the token change. Server restarted on :8100.

THIS SESSION (2026-12-03) - DMDsuite v0.3: THE DEEP TEST REBUILD (owner
decision: every check independent + Swagger-style, UGEN back in the list,
Qwen held to a heavy test bar, and the UI raised to a selling point):
  [x] The suite is now a REGISTRY of 56 independent checks (dmdsuite/
      suites.py), each one an endpoint-like entry: id, name, pillar,
      category, plain-English description, the API contract it proves
      (method + path where one exists) and why it matters. Every check
      can be run on its own (run_one / POST /api/dmd/run {"test": id}),
      grouped by pillar (run_pillar / {"pillar": name}) or all at once -
      proven by a test that runs all 56 standalone.
  [x] Pillars now: CORE 18, PLUGEN 13, JSON API 8, UGEN 5, UGEN AI 10,
      SGEN 2 (honest skips until Phase 5). UGEN is back in the list with
      real checks: token contract valid + in sync (D12), dashboard and
      Studio painted ONLY from design tokens, both UIs reach the engine
      only through their own JSON door (D9) with the D13 banner.
  [x] UGEN AI pillar - keeping Qwen on the right path: team order locked
      (D14), every working agent's prompt locked to the D rules (the QA
      prompt was found missing its role name by this very check and fixed
      at the source, D7 culture), Qwen adapter proven against a fake local
      Ollama server, full happy path (request in -> tested plugin out),
      refusal leaves NOTHING behind (D7), mechanical QA beats the model's
      opinion, security scan names forbidden patterns, product scope is
      filesystem-enforced, knowledge retrieval returns only the slice a
      task needs (D15), and a mechanical import scan proves the whole
      engine + DMDsuite is stdlib-only Python (D9).
  [x] New JSON endpoints: GET /api/dmd/tests (the Swagger-style catalog),
      GET /api/dmd/info (engine, languages WITH versions - CPython 3.13.18
      stdlib-only, SQLite 3.53.1, HTML/CSS/JS web-native, JSON RFC
      8259 - the six pillars explained, the UGEN AI team read live from
      the real agent registry with model + guardrails, and the locked D
      decisions), POST /api/dmd/run now takes {} | {"test": id} |
      {"pillar": name} with a 404 on unknown ids.
  [x] UI OVERHAUL (the first app must be a selling point): topbar with
      engine chip, D13 safety banner, sidebar with live per-pillar pass/
      fail counts + live-checks card, summary strip (checks/ok/failed/
      skipped/total time), six pillar cards with progress meters and
      run-this-pillar buttons, a filterable + searchable test table where
      every row expands to show the Swagger-style endpoint contract,
      category and WHY it passed or failed in plain English, per-row Run
      buttons, and an Understand section (languages & versions, UGEN AI
      team with responsibilities, locked decisions). All painted from the
      D12 tokens; off-token colors still fail the suite.
  [x] Bugs found by the new tests and fixed at the source: _mini_engine
      pointed PluginEngine at the wrong folder (two PLUGEN checks could
      never see their plugins); the unknown-route check expected a 404 for
      a signed-out probe, but the auth gate correctly answers 401 before
      routing (the test now proves the stronger contract); three
      pre-existing tests leaked file-backed SQLite connections on Windows
      (locked file in tearDown) - closed properly.
  [x] 4 new tests (tests/test_dmdsuite.py RegistryEndpoints): every
      registered check runs standalone, the catalog lists every check,
      single-test + pillar runs through the endpoint incl. 404s, and the
      info endpoint reports languages with versions + the 7-agent team.
  NOTE: the dashboard server must be RESTARTED after code changes - it
      loads the Python modules at start (static files are read fresh).
      If the UI says "server outdated - restart needed", that is why.

THIS SESSION (2026-12-02, continued) - THE AI DEVELOPMENT STUDIO UI
(owner decision: follow D12; full transparency requested and given):
  [x] The Studio is UGEN's FIFTH app (D14): plain-English request in,
      watch the team work stage by stage (context -> Architect ->
      Developer -> QA -> Security -> Reviewer -> Documentation), verdict
      in plain English - approved (tested plugin written) or refused
      (nothing left behind). Runs on our side, like Owner + Support.
  [x] dmdsuite/studio.py: the Studio's JSON API - /api/studio/status
      (model + online state + team + products), /api/studio/request,
      /api/studio/runs, /api/studio/runs/<id>. Runs happen in a worker
      thread; the UI polls for live progress. Model config (D16):
      data/ai_config.json {"host","port","model"} or {"mock": true};
      no config file = mock mode, so the Studio always works and says
      plainly which model it is using.
  [x] engine/ai/pipeline.py: request() gained an optional on_stage
      callback (stage, ok, detail) after every stage - backward
      compatible, all previous tests unchanged; a broken callback can
      never break a build.
  [x] dmdsuite/static/studio/: the UI itself (Language Pile), built
      strictly from the D12 design tokens: request form with global/
      product scope, live stage timeline with per-stage detail, verdict
      card, run history, JSON export, responsive + reduced-motion.
  [x] Served by the DMDsuite dashboard at /studio/ (same local server,
      python -m dmdsuite.dashboard). SGEN hosts it properly in Phase 5.
  [x] DMDsuite now PROVES the Studio the same way it proves everything
      else: two new suite checks - "Studio painted only from UGEN design
      tokens (D12)" (any color in the studio UI that is not a token
      fails the suite) and "Studio reaches the engine only via its JSON
      API (D9)" (any endpoint outside /api/studio/* fails the suite).
  [x] 6 new tests (tests/test_dmdsuite.py StudioApp): UI served, status
      reports team/model/products, a full approved run watched stage by
      stage end to end, a refused run leaves NO files behind, plain-
      English input validation, unknown run = 404. All on throw-away
      roots with the mock adapter - tests never touch real plugins/.
  NEXT: Qwen installed on our server + data/ai_config.json, then
      training/evaluating the agents against Dispatch Engine itself.

THIS SESSION (2026-12-02, continued) - THE AI DEVELOPMENT PLATFORM CORE
(owner decisions D14+D15+D16 recorded in both documents):
  [x] D14: the engine develops software, not just operates it. UGEN AI is
      a permanent part of the engine; seven agents in fixed order (Architect,
      Designer, Developer, QA, Security, Reviewer, Documentation); AI-built
      plugins scoped GLOBAL or PRODUCT; the AI passes the PLUGEN guarantee
      tests or is refused + deleted (D7 culture).
  [x] D15: Engine Knowledge System built in engine/knowledge/ - index of
      every plugin + purpose, schema + relationships, endpoints, design
      tokens, dependency graph, locked decisions (parsed from the spec),
      tests, file map; rebuilt from source so it never drifts; retrieval
      returns only what a task needs (lower tokens, smaller models work).
  [x] D16: Qwen is the local AI runtime on OUR servers (Ollama-compatible
      HTTP). engine/ai/model.py talks to it with stdlib urllib only - the
      D9 lock-in is untouched; no customer data leaves our infrastructure.
      Model name/size is a config file. Tests use MockAdapter, so the suite
      stays green on any machine. Old Q3 (AI runtime) is RESOLVED.
  [x] Development pipeline (engine/ai/pipeline.py): context -> Architect ->
      Developer -> QA (mechanical PLUGEN guarantee tests: contract check,
      install on a throw-away instance, clean removal) -> Security
      (mechanical forbidden-pattern scan + agent review) -> Reviewer ->
      Documentation (decision record in data/dev_log.json + index rebuilt).
  [x] Product-scoped plugins (D14): PluginEngine takes extra_roots;
      products/<name>/plugins/ is visible to that product only; run.py and
      tools/build.py wire it up; same id in two folders is refused.
  [x] 22 new tests (test_knowledge, test_ai, test_product_plugins) - all
      green. One of them proves the engine refuses a plugin claiming a core
      table and deletes it: the AI gets no free passes.
  NEXT: (Studio UI now built - see entry above) Qwen installed on our
      server + data/ai_config.json, then training/evaluating the agents
      against Dispatch Engine itself.

THIS SESSION (2026-12-02, continued): DMDsuite v0.2 - the maintenance
dashboard got a professional rebuild as UGEN's FIRST APP:
  [x] pillar card renamed "UGEN door" -> "JSON API" with plain-English
      descriptions on every card (no guessing what anything means)
  [x] UGEN design tokens shipped: dmdsuite/tokens.py generates
      static/tokens.json (color, type, spacing, radii, motion, layout,
      accessibility); style.css is built strictly from those values -
      this is the first artifact of the D12 design system
  [x] two new suite checks: UI is built from valid, in-sync design tokens
      (D12) and the UI reaches the engine only through JSON endpoints
      with the D13 safety banner present (D9)
  [x] dashboard UI rebuilt: sidebar layout, pillar cards with status
      glow + running pulse, progress bar, staggered results table,
      JSON export, responsive breakpoints, reduced-motion support
  [x] CORE bug fixed that DMDsuite's live mode caught: web.py body_in()
      read request bodies without Content-Length and deadlocked on a real
      HTTP server (in-memory test streams hide it); now reads exactly the
      declared length with a fallback for test harnesses

DONE in the engine core:
  [x] database + schema versioning, disk-budget rules (WAL, bounded)
  [x] event bus (+ unsubscribe, so a removed plugin's listeners go away)
  [x] plugin system: manifests, SUB-FEATURES (options), requires,
      segregation tests (each plugin off one at a time must pass)
  [x] builder (checkbox file -> validated + tested + packaged)
  [x] verified export package (data portability / exit guarantee)
  [x] jobs + status flow with events
  [x] identity: accounts, 2FA TOTP, one-time recovery codes, lockout,
      sessions, roles & permissions, permission-gated API
  [x] mail (outbox practice mode; SMTP production ready)

DONE in the engine core (continued - operations block, 2026-12-02):
  [x] TRUSTED DEVICE PAIRING (core mechanic per owner decision): a
      device pairs ONCE to a user OR a vehicle; after that the device id
      alone is the credential (no password ever typed on the device);
      one-time codes expire in 15 min; owner can issue codes for staff
      and remotely unpair ANY device at any time - access dies instantly.
      Tests prove: paired-to-user acts as that user with exactly their
      permissions; unpaired/unknown devices get nothing; re-pairing moves
      the binding; user codes cannot pair a van tablet.
  [x] vehicles + vehicle-scoped tablet pairing (/api/t/* van routes)
  [x] drivers (with optional home vehicle)
  [x] schedules / shifts (validated, lookup who is on shift)
  [x] office-driver chat (24h window)

DONE in the engine core (continued - safety block, 2026-12-02):
  [x] bounded backups: online snapshot of the live DB (no downtime),
      keep last 10 with oldest auto-deleted; run.py takes one automatically
      per day in a background thread. Tests prove snapshots open standalone
      with identical data and that the bound is enforced.
  [x] health/diagnostics API: GET /api/diagnostics (settings.manage) -
      database integrity, schema version, installed plugins, owner-account
      check, disk budget, backup freshness, table counts; status ok/degraded.
      This is the machine-readable foundation for the Owner + Support apps.

DONE in PLUGEN - THE FEATURE ENGINE (Layer 2; decisions D6+D8, 2026-12-02):
the core is GENERIC (it knows nothing about any plugin) and PLUGEN is the ONLY
thing that talks to plugins. Per owner decision D8 it is officially named
PLUGEN: the foundation every plugin is built on, so diverse as plugins get,
they are ALL built on the same PLUGEN and ALWAYS work with CORE without
issues.
  [x] UNIVERSAL contract, no plugin "types": every plugin declares which
      TOOLS it wants from the cabinet in engine/plugins/contract.py
      (data, events, permissions, endpoints, panels, settings, reference,
      services, mail). "kind" is a label for reports only. A new kind of
      plugin is a new mix of tools; a new tool is added ONCE in the cabinet.
  [x] RULES 1+2 are now MECHANICAL: a plugin receives a guarded database +
      guarded event board, never the raw ones. It can write only its
      declared tables, read core tables only with 'reference', and can
      NEVER touch another plugin's data - refused by name with a plain-English
      sentence naming the plugin and the rule. The ownership map is built from
      ALL selected manifests BEFORE any plugin runs.
  [x] A plugin can bring its OWN API routes (served by the core under
      /api/<id>/* only, permission-gated by what it declared), its OWN UI
      panels + settings rows, and its OWN listeners, all served from the
      desk (engine/plugins/registry.py) so the core stays generic.
      Removal (uninstall) drops its tables,
      permission rows + role grants, routes, panels, settings, listeners
      and its installed_features row - the core and every other plugin keep
      working; removal is refused while another switched-on plugin needs it.
  [x] BUILD refusal (D7): the builder runs the manifest contract check
      (unknown plugins/tools, undeclared dependencies, two plugins claiming
      one table, permission + event namespaces) BEFORE packaging; a plugin
      that breaks a rule at install time rolls back and is reported as a
      build failure, never as a runtime surprise.
  [x] knowledge(): machine-readable description of the build (tools, plugins,
      their tables/permissions/events, live endpoints + panels, event
      catalog) - the seed of the Support App's AI knowledge bundle.
  Tests prove: a records plugin and a behaviour-only plugin install on ONE engine;
      bad plugins (core write, other plugin's table, undeclared table/event/tool,
      shared table claim, non-namespaced permission) are refused; a plugin's
      route is served by the core and disappears on removal; sample plugin
      installs and reverses cleanly. 22 new tests, all green.

THIS SESSION (2026-12-02) - PLUGEN NAMING + PHASE 3 REFRAME (owner decision):
  [x] The plugin engine is officially named PLUGEN (decision D8) - the one
       foundation every plugin is built on, so any mix of plugins works with
       CORE without issues; renamed in ENGINE-SPEC.md + this file.
  [x] PHASE 3 REFRAMED: the wish-list plugins are all plugins ON PLUGEN - copy
       plugins/_template, declare ONLY the tools used, and ship the plugin's
       own tests + the standard PLUGEN guarantee tests + the engine's
       enforcement tests.
       (This entry is RECONSTRUCTED 2026-12-03: the AGENT merge rewrite
       overwrote part of its wording. The facts are kept; wording is not
       verbatim - check ENGINE-SPEC.md D8 for the authority.)

THIS SESSION (2026-12-02, continued) - THREE PILLARS + LANGUAGE LOCK-IN:
  [x] D9 recorded: three pillars - CORE, PLUGEN and UGEN (the UI engine,
       the foundation every UI is built on). Languages are locked until a
      major engine update: CORE + PLUGEN = Python 3 stdlib only; UGEN = the
      LANGUAGE PILE (HTML, CSS, JavaScript, TypeScript - TS compiles to
       JS at build time). Every UI is built on UGEN and talks to CORE/PLUGEN
       ONLY through the JSON API - the single door.
  [x] D10 recorded: the JSON API carries a performance contract - lean
      payloads, pagination, batching, client caching of stable data, WAL
      SQLite, one process per business; speed measured before release.
  [x] engine/ui/ created with a README describing UGEN (no code yet -
      UGEN is built in Phase 5).

THIS SESSION (2026-12-02, continued again) - SGEN + UI QUALITY BAR:
  [x] D11 recorded (owner confirmed): a FOURTH pillar, SGEN - THE
      SERVER/PLATFORM ENGINE (engine/fleet/) - fleet runner, per-business
      hosting + subdomains, staged updates, platform backups, home of the
      Owner + Support apps. Python 3 stdlib only; built last (Phase 5).
  [x] D12 recorded: UI QUALITY BAR - every UI must be professional-grade
      (fluid, detailed, current, never cheap or dated). UGEN ships a
      design system BEFORE any customer screen (tokens, components,
      motion, responsiveness, accessibility); no panel ships until it
      meets the bar. The D9 lock-in covers the door, not the paint:
      frameworks/client plugins inside HTML/CSS/JS/TS evolve freely.

NOT YET BUILT (platform-level, Phase 5) - UPDATED 2026-12-03:
  [x] nightly cross-location copy of ALL tenant DBs (spec section 8): engine
       /fleet/backups.py platform_backup() does it, and the DMDsuite check
       sgen.platform.backups proves hash + restore + tamper refusal.
  [x] SGEN itself (engine/fleet/) and AGENT (engine/agent/, D17) are BUILT;
       what remains at platform level is the Owner App + Support App UIs.
    dev-only.
=====================================================================
FUTURE PLAN (spec section 11; do not reorder without the owner)
=====================================================================
Phase 2 - CORE FUNDAMENTALS + THE FEATURE ENGINE COMPLETE (2026-12-02):
  identity + 2FA, jobs, trusted-device pairing, vehicles, drivers, schedule,
  chat, mail, bounded backups, health/diagnostics; and Layer 2 = the Plugin
  Engine (tool cabinet, guarded toolkit, route/panel desk, clean removal,
  build refusal). 66/66 tests green.
Phase 3 - build ALL wish-list plugins ON PLUGEN (decision D8): fuel,
  payroll, quickbooks, crs, valuables, locations, facility_lookup (learn
  behavior patterns from First Call, write new code). Every plugin is built on
  the SAME PLUGEN foundation: copy plugins/_template, declare ONLY the tools
  it uses - no plugin type to choose - and ship with its own tests + the
  standard PLUGEN guarantee tests (talks to CORE only via declared tools/core
  services; removal breaks nothing) + the engine's enforcement tests. This
  makes "any diverse plugin always works with CORE" a tested guarantee,
  not a hope.
Phase 4 - build Product #1 (First Call) FROM THE ENGINE using its checkbox
  file; full test + segregation pass; verify behavior against the
  original's HOW TO USE.txt walkthrough step by step.
Phase 5 - SGEN, the server/platform pillar (D11): the SGEN core (engine/fleet
  - fleet runner, registry, tenant, gateway/subdomains, staged updates,
  platform backups) is BUILT 2026-12-03 and proven by two real DMDsuite
  checks (sgen.fleet.runner, sgen.platform.backups). Remaining: Owner App
  (cross-tenant console, every cross-tenant action logged), Support App +
  AI knowledge bundle (machine-readable docs of itself: manifests, schema,
  event catalog, diagnostics API so an AI can guide support specialists),
  "how to add a new customer business" document, and mounting the dashboard
  behind the gateway.
Phase 6 - THE AI DEVELOPMENT PLATFORM (D14-D16, restated by D17): the Knowledge
  System (engine/knowledge/, D15) BUILT 2026-12-02 and now serving AGENT; the
  former UGEN AI core + AI Studio + Qwen adapter (BUILT 2026-12-02) were MERGED
  AND SHRUNK 2026-12-03 into engine/agent/ (D17): the seven agents + locked
  prompts + the mechanical guarantee survive; the in-engine model runtime is
  deleted. Remaining: an EXTERNAL AI (outside the engine) actually using agent_brief
  to build a plugin to the D12 bar, end to end, on a real product.

OPEN QUESTIONS for the owner (spec section 12):
  Q1 hosting provider + domain | Q2 billing shape (monthly per business,
  tiered by plugins?) | Q3 RESOLVED by D16 on 2026-12-02 (local Qwen on our
  servers), then SUPERSEDED by D17 on 2026-12-03: the engine runs no model
  at all, so this question is closed.

=====================================================================
RULES FOR ANY AI WORKING HERE
=====================================================================
1. NEVER modify anything in "First Call MDS - Copy". Read it as reference.
2. Plain-language chat replies; the owner is not a coder.
3. Keep tests green. New core/plugin code ships with its own tests.
   Segregation principle: turning any plugin off must never break the build.
   Removal is a supported operation: engine.uninstall(id) (see above).
4. Plugins never import other plugins - only core services + events
   (spec rule 1). Each plugin owns only its declared tables (rule 2).
   BOTH are now ENFORCED by the Plugin Engine's guarded toolkit: do not
   hand a plugin a raw connection or a raw event board, and do not add
   plugin-specific code to the core - add a TOOL to the cabinet in
   engine/plugins/contract.py instead (decision D6).
5. LANGUAGE LOCK-IN (D9, D17): CORE + PLUGEN + SGEN + AGENT's own code are
   pure Python 3 stdlib only - no third-party packages, ever (the agent.stdlib
   lock-in check scans engine/ + dmdsuite/ every suite run). The UIs AGENT
   builds use the LANGUAGE PILE (HTML, CSS, JavaScript, TypeScript) and
   talk to CORE/PLUGEN ONLY through the JSON API (the single door; the D10
   performance contract applies). Target Linux servers (SaaS), Windows is
   dev-only.
6. Update ENGINE-SPEC.md and this file together when anything changes.


DMDsuite - the internal main dashboard (rebuilt 2026-12-04)
-----------------------------------------------------------
DMDsuite (:8100) is the ONE internal home and access point for DMDsuite
workers (D21): the five pillar check tabs on a throw-away synthetic
instance, the Plugin library (each office is a product.json check-box file;
create offices, switch plugins on/off with dependency rules), per-office
checks (office_checks.py smoke-tests each office's own product on a
temporary engine through the real JSON door), live checks against a running
practice instance (never production, D13), the product website preview
(site_host.py - one lazy instance, one door, D9) and the Word audit (D18).
DMDsuite contains nothing else - no outside software, no outside data.
The customer-facing dashboard is OFFICEdash (D22): one repeatable shell in
saas/officedash/, built from the design tokens, plugin doors come from the
JSON API, one shell renders every office.
