# Info - what Dispatch Engine IS, in one JSON answer for the dashboard
#
# The dashboard's top screen and /api/dmd/info render straight from this
# file: languages in use, the five pillars, the seven-agent team (read
# from the real engine.agent registry, never hand-copied) and the locked
# decisions the whole system adheres to. Update here when reality changes.
#
# D17 (2026-12-03): AGENT replaces UGEN + UGEN AI as ONE pillar. No model,
# no adapters, no pipeline live in the engine - AGENT holds the standard
# and the guarantee, and an EXTERNAL AI does the building. D16 retired.
import os
import platform
import sys

from engine.agent import AGENTS, ORDER
from engine.agent.guarantee import FORBIDDEN

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

VERSION = "0.1.0"

PILLARS = [
    {"id": "CORE", "title": "The Core",
     "what": "One database per business (D1), accounts, roles, sign-in "
              "including the pure-stdlib authenticator app (D5), devices and "
              "trust states, jobs, events, backups, exports and the WSGI "
              "app. Built first, completely, with zero knowledge of any "
              "plugin (D6)."},
    {"id": "PLUGEN", "title": "The Plugin Generation System",
     "what": "The only thing that talks to plugins: it discovers them "
              "on disk, enforces the contract, and lets a plugin hold a complete "
              "sub-plugin - data + events + API + UI - or any part of one. "
              "Its guarantee tests run before install and nothing installs "
              "until they pass."},
    {"id": "JSON API", "title": "The One Door",
     "what": "The single surface every customer, product and UI may touch: "
              "versioned /api/v1 endpoints with bearer tokens, scoped to a "
              "plugin. Every response carries a timestamp, and the whole-"
              "speed bar (worst of 10 health checks under 250 ms) is tested "
              "like any other check."},
    {"id": "AGENT", "title": "The AGENT pillar - the standard an external AI builds to",
     "what": "The single pillar that replaces UGEN and UGEN AI. It holds the "
              "D12 design system - one set of design tokens (colors, type, "
              "spacing, radii, motion) every app is painted from, through its "
              "one JSON door (D9) - plus the seven-agent development standard "
              "(D14) and the Engine Knowledge System (D15). No model runs here: "
              "an EXTERNAL AI reads AGENT and builds UIs and plugins to "
              "the D bar, and every build is checked by mechanical tests - "
              "structure, Security, scope and PLUGEN's guarantee checks - never "
              "by anyone's say-so."},
    {"id": "SGEN", "title": "The SaaS Generation Layer",
     "what": "One process per business on our servers (D1), nightly cross-"
              "location backups and platform tooling. Phase 5 - the two "
              "registered checks report honestly as 'not built yet' instead "
              "of pretending."},
]

LOCKED = [
    {"id": "D1", "text": "Full SaaS: we host; every business is one instance + one database on our servers, and leaving is always possible via a verified export of the entire database."},
    {"id": "D2", "text": "We are building the ENGINE, not a program. First Call is reference material only and later becomes the first program built on it."},
    {"id": "D4", "text": "CORE completely first; every plugin may carry optional sub-plugins, included or not per customer."},
    {"id": "D5", "text": "Sign-in is a TOTP authenticator app (pure stdlib), plus one-time recovery codes for lost phones."},
    {"id": "D6", "text": "The core is generic - it knows nothing about any plugin. The Plugin Engine is the only thing that talks to plugins."},
    {"id": "D7", "text": "Never half-built: a refused request leaves nothing behind, and quality problems are fixed at the source."},
    {"id": "D9", "text": "Standard library only - no third-party package ever enters the engine. UIs reach the engine only through its JSON API."},
    {"id": "D10", "text": "Speed is a contract: worst of 10 health checks under 250 ms, tested in every suite run."},
    {"id": "D12", "text": "One design system: every AGENT-built app is painted from the same design tokens; off-token values fail the tests."},
    {"id": "D13", "text": "Safety first: DMDsuite's live mode is never production - it only ever reads, and says so on screen."},
    {"id": "D14", "text": "The AGENT standard builds plugins from plain-English requests - global or product-scoped - through seven agents in a fixed order."},
    {"id": "D15", "text": "The Engine Knowledge System rebuilds its index from source and serves only the slice a task needs."},
    {"id": "D17", "text": "AGENT replaces UGEN and the UGEN AI runtime: no model, no adapters, no pipeline. AGENT holds the seven-agent standard + guarantee; an EXTERNAL AI does the building. D16 retired."},
    {"id": "D18", "text": "The WORD AUDIT is the OWNER's clean-up tool: up to five plain words, a READ-ONLY sweep of every text file, hits grouped by AREA and REMOVAL CLASS, and one plain-English brief an EXTERNAL AI must act on without breaking anything."},
]


def agent_info():
    """The AGENT pillar: the seven-agent standard, the guarantee it verifies
    against, and the knowledge an EXTERNAL AI is handed. Read from the real
    engine.agent registry - never hand-copied. No model runs in the engine.
    """
    return {
        "runs_a_model": False,
        "who_builds": "An EXTERNAL AI (any model the owner chooses) reads AGENT "
                      "and builds UIs and plugins to the D bar; the engine "
                      "never calls a model itself (D17).",
        "agents": [{"role": role,
                    "title": {"qa": "QA"}.get(role, role.capitalize()),
                    "responsibility": AGENTS[role]["responsibility"]}
                   for role in ORDER],
        "guarantee": {
            "verify": "engine.agent.guarantee.verify_box",
            "checks": ["flat plugin (manifest.json + plugin.py only)",
                       "manifest id equals folder name",
                       "declared capabilities only",
                       "forbidden patterns refused: " + ", ".join(FORBIDDEN),
                       "scope: global plugins in plugins/, product plugins in "
                       "products/<name>/plugins/ only",
                       "PLUGEN contract check + install on a throw-away instance "
                       "+ clean removal"],
            "refusal": "refused in plain English and the plugin is deleted - "
                       "nothing half-built is left behind (D7)",
        },
        "guardrails": [
            "Every working agent's system prompt is locked to the D rules (D6/D8 tool cabinet, D9 stdlib lock-in, D12 quality bar, rules 1-4) - tested on every run.",
            "Mechanical tests beat the builder's word: a plugin that claims a CORE table fails PLUGEN's guarantee tests and is refused + deleted even if the person says 'pass'.",
            "A mechanical security scan refuses forbidden patterns (raw sqlite3, third-party imports) by name.",
            "Product-scoped plugins live in products/<name>/plugins/ and never in the global plugins/ folder - enforced by the filesystem.",
            "The whole engine + DMDsuite is scanned for non-stdlib imports; a third-party package anywhere fails the suite.",
        ],
    }


def engine_info():
    """The full info payload for GET /api/dmd/info."""
    impl = platform.python_implementation()
    return {
        "engine": {
            "name": "Dispatch Engine",
            "version": VERSION,
            "phase": "Phase 4 - DMDsuite is the first program built on it (D2)",
            "first_program": "First Call (reference material only)",
        },
        "languages": [
            {"name": impl, "version": sys.version.split()[0],
             "detail": "The entire engine and DMDsuite - server, core, "
                       "plugin engine, AGENT standard, this dashboard. "
                       "Standard library only (D9): no third-party package "
                       "anywhere; proven by a mechanical import scan in the "
                       "AGENT pillar."},
            {"name": "SQLite", "version": sqlite_version(),
             "detail": "One database per business (D1), WAL mode for "
                       "concurrent readers, integrity-checked and bounded-"
                       "backup in the CORE pillar."},
            {"name": "HTML / CSS / JavaScript", "version": "web-native",
             "detail": "The AGENT language pile: every app is painted from "
                       "the D12 design tokens (tokens.json) and reaches the "
                       "engine only through its JSON API (D9)."},
            {"name": "JSON", "version": "RFC 8259",
             "detail": "The contract language: every endpoint, every plugin "
                       "manifest, every design-token file, every decision "
                       "record."},
        ],
        "pillars": PILLARS,
        "agent": agent_info(),
        "locked_decisions": LOCKED,
    }


def sqlite_version():
    import sqlite3
    return sqlite3.sqlite_version
