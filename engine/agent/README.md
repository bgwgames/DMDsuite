# AGENT - THE UI + AI-DEVELOPMENT PILLAR of Dispatch Engine

AGENT is the single pillar that merged the old UGEN (the UI engine) and UGEN
AI (the built-in developer). It is AGENT, not "the AI": AGENT holds no model
and runs no model (decision D17 retired the Qwen adapter and the model-calling
pipeline). AGENT is the self-contained package an EXTERNAL AI reads in order
to build a UI or a plugin for a business and still stay inside the D
rules - plus the design system and panel machinery every app is built on.

Status: PILLAR DEFINED. The UI foundation (shell, panel loader, JSON API
client, branding) is still to be built as code (Phase 5); the AI-development
standard is fully built: agents.py (the seven agents), brief (agent_brief,
the hand-off), guarantee.py (the mechanical D-bar).

What AGENT is (decision D9, ENGINE-SPEC.md section 2):
- The foundation every UI in Dispatch Engine is built on: Office App,
  Driver App, Owner App and Support App all start from AGENT.
- It gives each app: the shell (sign-in with 2FA, device pairing, session),
  the panel loader (reads /api/panels, shows ONLY panels for plugins
  present in this build), the JSON API client layer (the single door to
  CORE/PLUGEN - tokens, errors, batching, caching), the branding/theme system,
  and PWA scaffolding so apps install on phones.
- The seven-agent standard (Architect, Designer, Developer, QA, Security,
  Reviewer, Documentation) - the fixed order and D-rule-locked prompts an
  external AI must follow when it develops for a business (D14).

The LANGUAGE PILE (locked for the life of the software until a major engine
update):
- HTML    structure
- CSS     look & theme
- JavaScript / TypeScript - logic; TypeScript compiles to JavaScript at build
  time, so the browser only ever runs HTML/CSS/JS.

The one-door rule: AGENT talks to CORE and PLUGEN ONLY through the engine's
JSON API. There is no other path from a UI into the engine, and no other
language enters the engine (CORE + PLUGEN remain pure Python 3 stdlib).

Performance (decision D10): the JSON API is a performance contract - lean
payloads, pagination, batching, client caching of stable data. AGENT's API
client layer enforces these rules from the UI side.

The QUALITY BAR (decision D12): every UI must be professional-grade - fluid,
detailed, current, never cheap or dated. AGENT ships a DESIGN SYSTEM before
any customer screen: design tokens (color, type, spacing), a reusable
component library, motion standards (hardware-accelerated, 60fps transitions),
responsive layouts for phone/tablet/desktop and accessibility rules. No
panel ships until it meets the bar. The D9 lock-in covers the door, not the
paint: frameworks and browser plugins inside the four languages may evolve
freely.
