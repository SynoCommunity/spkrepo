# -*- coding: utf-8 -*-
"""Web frontend views: package browsing, auth pages, user profile.

Renders the HTML pages: ``/`` landing, ``/packages`` with an architecture
filter (persisted in a cookie), ``/package/<name>`` detail with version
history, and ``/profile`` for API-key management. Registration and login
are provided by Flask-Security with Turnstile bot protection.
"""

import logging
import secrets

import requests
from flask import (
    Blueprint,
    abort,
    current_app,
    g,
    make_response,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_security import RegisterFormV2, current_user, login_required
from flask_security.forms import ChangePasswordForm
from flask_wtf import FlaskForm
from wtforms import HiddenField, StringField, SubmitField, ValidationError
from wtforms.validators import InputRequired, Length

from ..adapters.package_repository import default_descriptions as _default_descriptions
from ..adapters.package_repository import latest_version_rows as _latest_versions_query
from ..adapters.package_repository import list_architecture_codes
from ..adapters.package_repository import package_detail as _package_detail_query
from ..domain.browsing import filter_package_versions
from ..domain.browsing import resolve_arch_filter as _resolve_arch_selection
from ..domain.registration import turnstile_response_ok
from ..ext import cache, db
from ..models import Architecture, user_datastore
from ..net import get_client_ip

frontend = Blueprint("frontend", __name__)

logger = logging.getLogger(__name__)

#: Cookie persisting the selected frontend architecture filter.
ARCH_COOKIE = "spk_arch"
#: How long the architecture list is cached (nas catalog uses 600s too).
ARCH_LIST_TIMEOUT = 600
#: How long the packages list is cached, per architecture (or unfiltered).
PACKAGES_CACHE_TIMEOUT = 300


@cache.memoize(timeout=ARCH_LIST_TIMEOUT)
def get_architectures():
    """Sorted list of selectable architecture codes, excluding noarch.

    noarch builds are universal so they are always included in filtered
    results, but noarch itself is not a device architecture to select.
    """
    return list_architecture_codes()


def _resolve_arch_filter():
    """Resolve the requested architecture filter from query/cookie.

    Unknown query values abort with 404; pure resolution lives in
    :func:`spkrepo.domain.browsing.resolve_arch_filter`.
    """
    try:
        return _resolve_arch_selection(
            request.args.get("arch"),
            request.cookies.get(ARCH_COOKIE),
            lambda code: Architecture.find(code) is not None,
        )
    except ValueError:
        abort(404)


def _arch_response(template, param_present, clear_cookie, selected_arch, **context):
    """Render a template, persisting the arch selection in a cookie."""
    response = make_response(render_template(template, **context))
    if param_present:
        if clear_cookie or not selected_arch:
            response.delete_cookie(ARCH_COOKIE, path="/")
        else:
            response.set_cookie(
                ARCH_COOKIE, selected_arch, max_age=31536000, path="/", samesite="Lax"
            )
    return response


@frontend.context_processor
def inject_arch_selector():
    """Expose the architecture list + current selection to frontend
    templates (packages.html renders the selector; other pages ignore
    the extra variables)."""
    try:
        architectures = get_architectures()
    except Exception:
        architectures = []
    return {
        "architectures": architectures,
        "selected_arch": getattr(g, "selected_arch", None),
    }


def _arch_request_context():
    """Resolve the arch filter for this request and stash it on g for
    the context processor. Returns (selected_arch, clear_cookie,
    param_present)."""
    selected_arch, clear_cookie = _resolve_arch_filter()
    g.selected_arch = selected_arch
    return selected_arch, clear_cookie, "arch" in request.args


@frontend.route("/")
def index():
    """Render the site's home page."""
    return render_template("frontend/index.html")


class GenerateApiKeyForm(FlaskForm):
    """Form for generating an API key."""

    api_key = StringField("API Key")
    submit = SubmitField("Generate API Key")


def _generate_api_key():
    """Generate a random 64-character hex API key."""
    return secrets.token_hex(32)


@frontend.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    """Render the current user's profile page.

    Developers additionally see an API key generation form; submitting
    it regenerates their API key.
    """
    if not current_user.has_role("developer"):
        return render_template(
            "frontend/profile.html",
            change_password_form=ChangePasswordForm(),
        )
    form = GenerateApiKeyForm()
    if form.validate_on_submit():
        current_user.api_key = _generate_api_key()
        db.session.commit()
        return redirect(url_for("frontend.profile"), code=303)
    form.api_key.data = current_user.api_key
    return render_template(
        "frontend/profile.html",
        change_password_form=ChangePasswordForm(),
        generate_api_key_form=form,
    )


@frontend.route("/packages")
def packages():
    """Render the package list page, showing each package's latest
    version. Results are memoized for 5 minutes per architecture (and for
    the unfiltered case) by :func:`_packages_for_arch`.

    With ?arch=<code> (or the spk_arch cookie), only packages with a
    build for that architecture — or a universal noarch build — are
    shown, and "latest" means latest version carrying such a build.
    invalidate_packages_cache() clears every variant.
    """
    selected_arch, clear_cookie, param_present = _arch_request_context()

    versions = _packages_for_arch(selected_arch)
    active_versions = [v for v in versions if not v["archived"]]
    archived_versions = [v for v in versions if v["archived"]]
    return _arch_response(
        "frontend/packages.html",
        param_present,
        clear_cookie,
        selected_arch,
        active_versions=active_versions,
        archived_versions=archived_versions,
    )


@cache.memoize(timeout=PACKAGES_CACHE_TIMEOUT)
def _packages_for_arch(arch_code):
    """Memoized packages-list rows for ``arch_code`` (None = all).

    Memoizing (rather than manual get/set) lets invalidate_packages_cache()
    drop every architecture variant with one call, with no need to
    enumerate the architectures.
    """
    return _latest_versions_query(arch_code)


def invalidate_packages_cache():
    """Drop the memoized packages list for every architecture variant.

    Called by admin actions and background tasks whenever build metadata or
    activation state changes.
    """
    cache.delete_memoized(_packages_for_arch)


@frontend.route("/package/<name>")
def package(name):
    """Render a single package's detail page, showing its full version
    history. Returns 404 if the package doesn't exist or has no versions.

    When an architecture filter is active, only versions with a build
    for that architecture (or a universal noarch build) are shown, and
    only the matching builds within them. Returns 404 when nothing
    targets the selected arch.
    """
    selected_arch, clear_cookie, param_present = _arch_request_context()
    pkg = _package_detail_query(name)
    if pkg is None or not pkg.versions:
        abort(404)
    descriptions = _default_descriptions([v.id for v in pkg.versions])
    display_versions, version_build_groups, header_version = filter_package_versions(
        pkg.versions, selected_arch
    )
    if display_versions is not None and not display_versions:
        abort(404)
    return _arch_response(
        "frontend/package.html",
        param_present,
        clear_cookie,
        selected_arch,
        package=pkg,
        descriptions=descriptions,
        display_versions=display_versions,
        version_build_groups=version_build_groups,
        header_version=header_version,
    )


def unique_user_username(form, field):
    """WTForms validator: reject usernames that are already taken.

    Records the existing user on ``form.existing_username_user`` so that the
    Flask-Security ``SECURITY_RETURN_GENERIC_RESPONSES`` setting can squash
    the error and avoid leaking which usernames are registered.
    """
    form.existing_username_user = user_datastore.find_user(username=field.data)
    if form.existing_username_user is not None:
        raise ValidationError("Username already taken")


def _honeypot_must_be_empty(form, field):
    """WTForms validator: reject submissions that filled the hidden honeypot.

    The field is hidden from human visitors via CSS, so any content means an
    automated bot auto-filled every text input.
    """
    if field.data:
        logger.warning(
            "Registration honeypot triggered (client IP %s, username %r, email %r)",
            get_client_ip(),
            form.username.data,
            form.email.data,
        )
        raise ValidationError("Please leave this field empty")


TURNSTILE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


def _verify_turnstile_token(token, remote_ip):
    """Verify a Turnstile token with Cloudflare. Returns True on success.

    When TURNSTILE_HOSTNAME is configured, the hostname Cloudflare reports
    the challenge was solved on must also match (defense against tokens
    minted for a different site).
    """
    secret = current_app.config.get("TURNSTILE_SECRET_KEY")
    if not secret:
        logger.error("TURNSTILE_SECRET_KEY is not configured; rejecting registration")
        return False
    try:
        response = requests.post(
            TURNSTILE_VERIFY_URL,
            data={"secret": secret, "response": token, "remoteip": remote_ip},
            timeout=10,
        )
        result = response.json()
        expected_hostname = current_app.config.get("TURNSTILE_HOSTNAME")
        if turnstile_response_ok(result, expected_hostname):
            return True
        if result.get("success", False) and expected_hostname:
            logger.warning(
                "Turnstile hostname mismatch: expected %r, got %r",
                expected_hostname,
                result.get("hostname"),
            )
        return False
    except Exception:
        logger.exception("Turnstile verification request failed")
        return False


def _turnstile_must_verify(form, field):
    """WTForms validator: verify the Cloudflare Turnstile challenge token.

    The widget posts its token as ``cf-turnstile-response``. Skipped when
    TESTING (same pattern flask-security itself uses). Fail-closed: a missing
    token, missing secret, provider error, or explicit failure all reject the
    registration — no user is created and no email is sent.
    """
    if current_app.config.get("TESTING"):
        return
    token = request.form.get("cf-turnstile-response")
    if not token or not _verify_turnstile_token(token, get_client_ip()):
        raise ValidationError("Bot verification failed. Please try again.")


class SpkrepoRegisterForm(RegisterFormV2):
    """Flask-Security registration form extended with a required, unique
    username field, a CSS-hidden honeypot, and Cloudflare Turnstile
    verification to reject scripted bots."""

    username = StringField(
        "Username", [InputRequired(), Length(min=4), unique_user_username]
    )
    website = StringField(
        "Website",
        [_honeypot_must_be_empty],
        render_kw={
            "tabindex": "-1",
            "autocomplete": "off",
            "aria-hidden": "true",
        },
    )
    # NOTE: the field name must NOT be "turnstile" — browsers expose every
    # id as a window global, so <input id="turnstile"> shadows window.turnstile
    # and the Cloudflare library refuses to initialize ("already loaded"),
    # silently killing the widget. Carries Turnstile failures so the error
    # renders via form_errors; the widget posts its token as
    # cf-turnstile-response (see validator).
    turnstile_check = HiddenField("Turnstile", [_turnstile_must_verify])
