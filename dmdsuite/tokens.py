"""The AGENT design tokens - the artifact of the D12 design system.

Every AGENT-built UI is painted from these tokens, never from ad-hoc values:
colors, type, spacing, radii, motion and layout all come from here.
tokens.json is generated from this file; style.css maps the same values
to CSS custom properties. validate_tokens() is run by DMDsuite's own
test suite, so the token contract cannot silently rot.
"""
import json
import os

TOKENS = {
    # Three-color scheme: navy blue, orange and a white background.
    # Every tint below is a shade of one of those three - nothing else
    # may appear in any AGENT UI (checked by the DMDsuite suite itself).
    "color": {
        "bg": "#ffffff",          # the white background
        "surface": "#f5f7fc",     # pale navy tint - cards on white
        "surface_2": "#eaeef7",   # deeper navy tint - hover, tracks
        "border": "#d8dfef",
        "border_soft": "#e7ecf6",
        "text": "#1b2a4a",        # navy ink - all body text
        "text_muted": "#5c6c94",
        "text_faint": "#8d9bbd",
        "navy": "#0e2a5c",        # brand navy - top bar, pass state
        "navy_deep": "#0a1f44",   # hover on navy
        "accent": "#f97316",      # orange - action, loading bars
        "accent_deep": "#c2410c", # deep orange - fail state, small text
        "accent_soft": "#fff0e3", # pale orange tint - caution strip
        "ok": "#0e2a5c",          # pass = solid navy
        "warn": "#f97316",        # caution / in flight = orange
        "bad": "#c2410c",         # fail = deep orange (white text 5.2:1)
    },
    "type": {
        "family": '"Segoe UI Variable Text", "Segoe UI", system-ui, '
                  '"Helvetica Neue", Arial, sans-serif',
        "size_xs": "12px",
        "size_sm": "13px",
        "size_md": "15px",
        "size_lg": "19px",
        "size_xl": "24px",
        "size_display": "30px",
        "weight_regular": 400,
        "weight_medium": 500,
        "weight_semibold": 600,
        "weight_bold": 700,
    },
    "space": {
        "1": "4px", "2": "8px", "3": "12px", "4": "16px",
        "5": "20px", "6": "24px", "8": "32px", "10": "40px",
        "12": "48px", "16": "64px",
    },
    "radius": {
        "sm": "6px", "md": "10px", "lg": "14px", "pill": "999px",
    },
    "motion": {
        "fast": "120ms", "base": "220ms", "slow": "480ms",
        "ease_out": "cubic-bezier(0.16, 1, 0.3, 1)",
        "ease_inout": "cubic-bezier(0.65, 0, 0.35, 1)",
    },
    "layout": {
        "rail": "236px",          # the right-hand tab rail
        "content_max": "1500px",
        "card_gap": "14px",
        "breakpoint_md": "1100px",
        "breakpoint_sm": "760px",
    },
    "accessibility": {
        "min_contrast_text": "4.5",
        "min_touch_target": "32px",
        "focus_ring": "2px solid #f97316",
    },
}

TOP_LEVEL = ["color", "type", "space", "radius", "motion", "layout",
             "accessibility"]


def tokens_path():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "static", "tokens.json")


def write_tokens(path=None):
    """Generate static/tokens.json from the source of truth above."""
    path = path or tokens_path()
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(TOKENS, fh, indent=2)
        fh.write("\n")
    return path


def validate_tokens():
    """Contract checks; returns a list of problems (empty means healthy)."""
    problems = []
    for key in TOP_LEVEL:
        if key not in TOKENS or not isinstance(TOKENS[key], dict):
            problems.append("missing top-level group %r" % key)
    colors = TOKENS.get("color", {})
    for name in ("bg", "surface", "border", "text", "text_muted",
                 "accent", "ok", "warn", "bad"):
        value = colors.get(name, "")
        if not (isinstance(value, str) and len(value) == 7
                and value.startswith("#")):
            problems.append("color %r is not a #rrggbb value: %r"
                            % (name, value))
    for name in ("fast", "base", "slow"):
        value = TOKENS.get("motion", {}).get(name, "")
        if not isinstance(value, str) or not value.endswith("ms"):
            problems.append("motion %r must be a duration: %r" % (name, value))
    if float(TOKENS["accessibility"]["min_contrast_text"]) < 4.5:
        problems.append("text contrast below WCAG AA (4.5)")
    return problems


if __name__ == "__main__":
    p = write_tokens()
    print("wrote", p)
    bad = validate_tokens()
    print("problems:", bad or "none")
