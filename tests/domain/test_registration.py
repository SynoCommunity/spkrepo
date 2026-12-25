# -*- coding: utf-8 -*-
"""Pure unit tests for spkrepo.domain.registration."""

import pytest

from spkrepo.domain import registration


class TestRegistration:
    @pytest.mark.parametrize(
        "result,expected_hostname,expected",
        [
            ({"success": True}, None, True),
            ({"success": True, "hostname": "example.com"}, None, True),
            ({"success": True, "hostname": "example.com"}, "example.com", True),
            ({"success": True, "hostname": "evil.example.com"}, "example.com", False),
            ({"success": True}, "example.com", False),
            ({"success": False}, None, False),
            ({}, None, False),
        ],
    )
    def test_turnstile_response_ok(self, result, expected_hostname, expected):
        assert registration.turnstile_response_ok(result, expected_hostname) is expected

    def test_should_suppress_email_template(self):
        assert registration.should_suppress_email_template("welcome_existing") is True
        assert (
            registration.should_suppress_email_template(
                "security/email/welcome_existing_username"
            )
            is True
        )
        assert registration.should_suppress_email_template("welcome") is False
        assert (
            registration.should_suppress_email_template("welcome_existing_other")
            is False
        )
        assert registration.should_suppress_email_template(None) is False
