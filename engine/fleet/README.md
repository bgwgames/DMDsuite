# SGEN - THE SERVER/PLATFORM ENGINE (fourth pillar of Dispatch Engine)

Status: PILLAR DEFINED, NOT YET BUILT (Phase 5). This folder is SGEN's
home; it will hold the platform that hosts and protects the other three
pillars.

What SGEN is (decision D11, ENGINE-SPEC.md section 2):
- The FLEET RUNNER: one isolated process + one SQLite database per
  business, started/updated from the builder's output; subdomain routing
  so each customer gets their own address.
- Staged updates: practice/staging first, then all tenants - customers
  never install or update anything (a browser refresh is the upgrade).
- Platform backups: nightly cross-location copy of ALL tenant databases
  (builds on the per-tenant bounded backups already in CORE).
- The home of the Owner App and Support App on our side: they are UIs,
  so they are built on UGEN, but they run here, not in customer
  instances. Every cross-tenant action is logged.

Language lock-in (D9): SGEN is Python 3 stdlib only, like CORE and PLUGEN;
its apps use the LANGUAGE PILE through UGEN. Built last (Phase 5) - it
is the stage the other pillars run on.
