# OFFICEdash - the customer dashboard (decision D22)

One shell renders EVERY office. It is static HTML/CSS/JS built from the
design tokens (tokens.json), and it knows nothing about any particular
business: office name, pages and plugins all come from the engine's JSON
door (D9). Install a plugin and its page appears here with no change to
these files.

## Run it

The engine serves it same-origin - no second server, no CORS:

    python run.py first_call        # dev server on :8000
    then open:  http://127.0.0.1:8000/office

Sign in with an account on that instance (username + password + the 6-digit
authenticator code). The session token lives in sessionStorage only.

## The repeat contract

* `index.html`  - the shell: sign-in card + rail/topbar/content frame
* `app.js`      - the client: door helper, sign-in, nav built from
                  `/api/panels`, and one renderer per page type
* `style.css`   - painted from the design tokens (no framework, no build)
* `manifest.webmanifest` - installability (PWA)
* `tokens.json` - the design tokens this shell is painted from

Core pages: Overview, Jobs, Drivers, Vehicles, Shifts - each rendered from
the engine's own door (`/api/me`, `/api/health`, `/api/jobs`, ...).
Plugin pages: every panel in `/api/panels.office` becomes a nav entry
listing that plugin's own doors. Nothing is hardcoded per office.

The old `ui/office_app.html` prototype is superseded by this folder and
is kept only as a reference - the engine never serves it.
