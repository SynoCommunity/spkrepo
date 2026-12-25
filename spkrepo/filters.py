# -*- coding: utf-8 -*-
"""Jinja2 template filters for the web frontend."""

import nh3
from markupsafe import Markup
from wtforms import HiddenField

#: Conservative HTML allowlist for SPK changelogs. SPK metadata historically
#: contains simple formatting/link HTML, but must not be able to inject active
#: content (scripts, event handlers, javascript: URLs, iframes, ...).
_CHANGELOG_TAGS = {
    "a",
    "b",
    "blockquote",
    "br",
    "code",
    "em",
    "i",
    "li",
    "ol",
    "p",
    "pre",
    "strong",
    "u",
    "ul",
}
_CHANGELOG_ATTRIBUTES = {"a": {"href", "title", "target"}}


def render_changelog(value):
    """Render SPK changelog HTML through a strict allowlist sanitizer."""
    if not value:
        return ""
    return Markup(
        nh3.clean(
            str(value),
            tags=_CHANGELOG_TAGS,
            attributes=_CHANGELOG_ATTRIBUTES,
            url_schemes={"http", "https", "mailto"},
            link_rel="noopener noreferrer",
        )
    )


def is_hidden_field(field):
    """Return True if the given WTForms field is a hidden field."""
    return isinstance(field, HiddenField)


def sort_fields(form, field_names=None):
    """Return form fields in ``field_names`` order, then the rest as-is."""
    field_names = field_names or []
    fields = []
    for field in form:
        if field.name in field_names:
            fields.insert(field_names.index(field.name), field)
        else:
            fields.append(field)
    return fields


def abbreviate_number(value):
    """Abbreviate large numbers with K/M suffixes (e.g. 103897 -> 103.9K)."""
    if value is None:
        return "0"
    try:
        value = int(value)
    except TypeError, ValueError:
        return str(value)
    if abs(value) >= 1_000_000:
        result = f"{value / 1_000_000:.1f}M"
        return result.replace(".0M", "M")
    if abs(value) >= 1_000:
        result = f"{value / 1_000:.1f}K"
        result = result.replace(".0K", "K")
        return "1M" if result == "1000K" else result
    return f"{value:,}"


def register_filters(app):
    """Register all Jinja2 template filters on the given Flask app."""
    app.template_filter()(is_hidden_field)
    app.template_filter()(sort_fields)
    app.template_filter()(abbreviate_number)
    app.template_filter()(render_changelog)
