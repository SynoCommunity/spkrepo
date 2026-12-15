# -*- coding: utf-8 -*-
"""Pure planners for the admin sign/unsign build actions.

Snapshots carry only resolved state (storage, signed column, on-disk signature
presence, active, GNUPG availability); the admin adapter inspects files and
applies the returned plan.
"""


def plan_sign(builds):
    """Categorise sign-action candidates.

    Each snapshot mapping has ``label``, ``storage``, ``signed``,
    ``has_signature`` and ``gnupg_configured``. Returns lists keyed by outcome:
    ``not_local``, ``recovered`` (on-disk signature already present but DB
    unsigned), ``already_signed``, ``missing_gnupg`` and ``to_sign``.
    """
    plan = {
        "not_local": [],
        "recovered": [],
        "already_signed": [],
        "missing_gnupg": [],
        "to_sign": [],
    }
    for build in builds:
        if build.get("storage") != "local":
            plan["not_local"].append(build)
        elif build.get("has_signature"):
            key = "already_signed" if build.get("signed") else "recovered"
            plan[key].append(build)
        elif not build.get("gnupg_configured"):
            plan["missing_gnupg"].append(build)
        else:
            plan["to_sign"].append(build)
    return plan


def plan_unsign(builds):
    """Categorise unsign-action candidates.

    Each snapshot mapping has ``label``, ``storage``, ``active`` and
    ``has_signature``. Returns lists keyed by outcome: ``not_local``,
    ``active_skipped``, ``not_signed`` and ``to_unsign``.
    """
    plan = {
        "not_local": [],
        "active_skipped": [],
        "not_signed": [],
        "to_unsign": [],
    }
    for build in builds:
        if build.get("storage") != "local":
            plan["not_local"].append(build)
        elif build.get("active"):
            plan["active_skipped"].append(build)
        elif not build.get("has_signature"):
            plan["not_signed"].append(build)
        else:
            plan["to_unsign"].append(build)
    return plan
