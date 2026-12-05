"""DMDsuite fake data - synthetic identities only.

The rule behind DMDsuite (D13): tests NEVER use real information.
Everything this module produces is invented on the spot, clearly tagged,
and safe to delete: usernames start with "dmd_", job titles start with
"[DMD-TEST]", emails use the .invalid domain that can never exist.
"""

FAKE_PASSWORD = "dmd-fake-password-987654321"

FIRST_NAMES = ["Ada", "Cal", "Dot", "Eve", "Finn", "Gia", "Hal", "Ivy"]
LAST_NAMES = ["Ashford", "Bryant", "Calloway", "Dexter", "Ellery", "Foxton"]


def fake_person(seed=0):
    """An invented person. Same seed, same person - easy to reproduce."""
    first = FIRST_NAMES[seed % len(FIRST_NAMES)]
    last = LAST_NAMES[(seed * 7 + 3) % len(LAST_NAMES)]
    return "%s %s" % (first, last)


def fake_username(kind):
    """Every DMDsuite account is unmistakably synthetic."""
    return "dmd_%s" % kind


def fake_email(kind):
    return "%s@example.invalid" % fake_username(kind)


def fake_job_title(n=1):
    return "[DMD-TEST] Synthetic job %d" % n
