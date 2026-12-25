# -*- coding: utf-8 -*-
"""Pure unit tests for spkrepo.domain.access."""

from spkrepo.domain import access


class TestAccess:
    def test_fastly_wins(self):
        headers = {"Fastly-Client-IP": "1.2.3.4", "X-Forwarded-For": "9.9.9.9, 5.6.7.8"}
        assert access.resolve_client_ip(headers, "127.0.0.1") == "1.2.3.4"

    def test_xff_second_to_last(self):
        headers = {"X-Forwarded-For": "client, fastly, nginx-peer"}
        assert access.resolve_client_ip(headers, "127.0.0.1") == "fastly"

    def test_xff_single(self):
        assert access.resolve_client_ip({"X-Forwarded-For": "peer"}, "r") == "peer"

    def test_remote_fallback(self):
        assert access.resolve_client_ip({}, "127.0.0.1") == "127.0.0.1"
        assert access.resolve_client_ip({}, None) == ""

    def test_header_edge_cases(self):
        assert access.resolve_client_ip({"X-Forwarded-For": "  "}, "r") == "r"
        assert access.resolve_client_ip({"x-forwarded-for": "a, , b,"}, "r") == "a"
        assert access.resolve_client_ip({"X-Forwarded-For": ","}, "r") == "r"
        assert access.resolve_client_ip({"X-Forwarded-For": " , "}, "r") == "r"
        assert (
            access.resolve_client_ip({"FASTLY-CLIENT-IP": "9.9.9.9"}, "r") == "9.9.9.9"
        )
