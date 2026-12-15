# -*- coding: utf-8 -*-
"""Pure registration bot-protection policy: Turnstile verdict and email
template suppression. No Flask/DB/network imports."""

#: Flask-Security email templates only triggered by duplicate/replayed
#: registration attempts (already-taken email or username).
SUPPRESSED_BOT_TEMPLATES = frozenset(
    {
        "welcome_existing",
        "welcome_existing_username",
    }
)


def should_suppress_email_template(template):
    """True for registration mail templates that target an existing account."""
    basename = (template or "").rsplit("/", 1)[-1]
    return basename in SUPPRESSED_BOT_TEMPLATES


def turnstile_response_ok(result, expected_hostname):
    """Interpret a Cloudflare Turnstile siteverify response."""
    if not result.get("success", False):
        return False
    if expected_hostname and result.get("hostname") != expected_hostname:
        return False
    return True
