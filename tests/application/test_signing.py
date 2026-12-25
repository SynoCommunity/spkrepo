# -*- coding: utf-8 -*-
"""Pure unit tests for spkrepo.application.signing."""

from spkrepo.application.signing import plan_sign, plan_unsign


class TestPlanSign:
    def test_categorises_builds(self):
        remote = {
            "label": "remote",
            "storage": "remote",
            "signed": False,
            "has_signature": True,
            "gnupg_configured": True,
        }
        recovered = {
            "label": "recover",
            "storage": "local",
            "signed": False,
            "has_signature": True,
            "gnupg_configured": True,
        }
        already_signed = {
            "label": "signed",
            "storage": "local",
            "signed": True,
            "has_signature": True,
            "gnupg_configured": False,
        }
        missing_gnupg = {
            "label": "missing",
            "storage": "local",
            "signed": False,
            "has_signature": False,
            "gnupg_configured": False,
        }
        to_sign = {
            "label": "sign",
            "storage": "local",
            "signed": False,
            "has_signature": False,
            "gnupg_configured": True,
        }
        plan = plan_sign([remote, recovered, already_signed, missing_gnupg, to_sign])
        assert plan == {
            "not_local": [remote],
            "recovered": [recovered],
            "already_signed": [already_signed],
            "missing_gnupg": [missing_gnupg],
            "to_sign": [to_sign],
        }


class TestPlanUnsign:
    def test_categorises_builds(self):
        remote = {
            "label": "remote",
            "storage": "remote",
            "active": False,
            "has_signature": True,
        }
        active = {
            "label": "active",
            "storage": "local",
            "active": True,
            "has_signature": True,
        }
        not_signed = {
            "label": "unsigned",
            "storage": "local",
            "active": False,
            "has_signature": False,
        }
        to_unsign = {
            "label": "signed",
            "storage": "local",
            "active": False,
            "has_signature": True,
        }
        plan = plan_unsign([remote, active, not_signed, to_unsign])
        assert plan == {
            "not_local": [remote],
            "active_skipped": [active],
            "not_signed": [not_signed],
            "to_unsign": [to_unsign],
        }
