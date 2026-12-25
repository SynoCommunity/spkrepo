# -*- coding: utf-8 -*-
"""Pure unit tests for spkrepo.domain.downloads."""

import json
from datetime import date

import pytest

from spkrepo.domain import downloads


class TestDownloads:
    def test_classify(self):
        assert downloads.classify_source("x", 1) == "catalog"
        assert downloads.classify_source(None, 1) == "manual"
        assert downloads.classify_source("x", None) == "manual"

    def test_parse_today_injected(self):
        fixed = date(2020, 1, 2)
        _, _, _, rd, _, _ = downloads.parse_download({"url": "/p/1.spk"}, today=fixed)
        assert rd == fixed

    def test_aggregate_and_rows(self):
        parsed = [(("p", None, None, None, date(2020, 1, 1)), False, "manual")] * 2
        counts, noarchs, sources = downloads.aggregate_parsed(parsed)
        key = ("p", None, None, None, date(2020, 1, 1))
        assert counts[key] == 2
        rows = downloads.build_upsert_rows(counts, {key: 7}, noarchs, sources)
        assert rows[0]["count"] == 2
        assert rows[0]["build_id"] == 7

    @pytest.mark.parametrize(
        "value,expected",
        [("", True), ("bytes=0-100", True), ("bytes=5-", False), (None, True)],
    )
    def test_is_full_range(self, value, expected):
        assert downloads.is_full_range(value) is expected

    @pytest.mark.parametrize(
        "record,expected",
        [
            ({"url": "/p/1.spk", "response_status": 200}, True),
            ({"url": "/p/1.spk?a=1", "response_status": 200}, True),
            ({"url": "/p/1.spk", "response_status": 206}, True),
            ({"url": "/p/1.spk", "response_status": 206, "range": "bytes=0-99"}, True),
            ({"url": "/p/1.spk", "response_status": 206, "range": "bytes=5-"}, False),
            ({"url": "/p/1.spk", "response_status": 404}, False),
            ({"url": "/a.txt", "response_status": 200}, False),
            ({"url": "/a.spk"}, False),
            ({"url": "/a.spk", "response_status": "200"}, False),
        ],
    )
    def test_is_countable_download(self, record, expected):
        assert downloads.is_countable_download(record) is expected

    def test_parse_download_url_decoding(self):
        url_path, arch, fw, rd, tfw, noarch = downloads.parse_download(
            {
                "url": "/sab/81/sab.v81.f42661%5Bx86_64%5D.spk?x=1",
                "arch": "x86_64",
                "build": "1594",
                "timestamp": "2026-06-14T10:53:08",
            }
        )
        assert url_path == "sab/81/sab.v81.f42661[x86_64].spk"
        assert arch == "x86_64" and fw == 1594
        assert rd == date(2026, 6, 14)
        assert tfw == 42661 and noarch is False

    def test_parse_download_fallbacks(self):
        fixed = date(2020, 1, 1)
        # No-slash URL, integer build, missing timestamp -> injected date.
        path, arch, fw, rd, tfw, noarch = downloads.parse_download(
            {"url": "pkg.spk", "build": 1594}, today=fixed
        )
        assert path == "pkg.spk" and arch is None and fw == 1594
        assert rd == fixed and tfw is None and noarch is False
        # Empty/bad fields and falsy zeros fall back to None.
        _, arch, fw, _, tfw, noarch = downloads.parse_download(
            {"url": "/p/1.spk?x=1", "arch": "", "build": "bad", "timestamp": "bad"},
            today=date(2021, 5, 6),
        )
        assert arch is None and fw is None and tfw is None and noarch is False
        _, arch, fw, _, _, _ = downloads.parse_download(
            {"url": "/p/1.spk", "arch": 0, "build": 0}, today=fixed
        )
        assert arch is None and fw is None
        # Missing timestamp without an injected date falls back to today.
        _, _, _, rd, _, _ = downloads.parse_download({"url": "/p/1.spk"})
        assert rd == date.today()

    def test_aggregate_empty_last_write_and_defaults(self):
        counts, noarchs, sources = downloads.aggregate_parsed([])
        assert (counts, noarchs, sources) == ({}, {}, {})
        assert downloads.build_upsert_rows({}, {}, {}, {}) == []
        k1 = ("p", 1, 1, 1, date(2020, 1, 1))
        k2 = ("p", 2, 2, 2, date(2020, 1, 2))
        counts, noarchs, sources = downloads.aggregate_parsed(
            [(k1, False, "catalog"), (k1, True, "manual"), (k2, False, "catalog")]
        )
        assert counts[k1] == 2 and noarchs[k1] is True and sources[k1] == "manual"
        rows = downloads.build_upsert_rows(counts, {}, noarchs, sources)
        by_date = {r["date"]: r for r in rows}
        assert by_date[date(2020, 1, 1)]["target_noarch"] is True
        assert by_date[date(2020, 1, 2)]["target_noarch"] is False
        default_key = ("p", None, None, None, date(2021, 1, 1))
        rows = downloads.build_upsert_rows({default_key: 1}, {}, {}, {})
        assert rows[0]["build_id"] is None
        assert rows[0]["target_noarch"] is False
        assert rows[0]["download_source"] == "catalog"

    def test_iter_log_records_skips_bad_lines(self):
        valid = {"url": "/p/1.spk", "response_status": 200}
        lines = [
            json.dumps(valid).encode(),
            b"  ",
            b"not-json",
            b"\xff",
            b"123",
            "   " + json.dumps({"a": 1}) + "  ",
        ]
        assert list(downloads.iter_log_records(lines)) == [valid, {"a": 1}]

    def test_normalize_download_clears_manual_dimensions(self):
        today = date(2020, 1, 1)
        assert downloads.normalize_download(
            {"url": "/p/1.spk", "arch": "88f6281", "build": "1594"}, today=today
        ) == ("p/1.spk", "88f6281", 1594, today, None, False, "catalog")
        # Partial device context (arch without build) is still manual: clear both.
        assert downloads.normalize_download(
            {"url": "/p/1.spk?x=1", "arch": "88f6281"}, today=today
        ) == ("p/1.spk", None, None, today, None, False, "manual")

    def test_iter_downloads_filters_and_normalises(self):
        today = date(2020, 1, 1)
        lines = [
            json.dumps(
                {
                    "url": "/p/1.spk",
                    "response_status": 200,
                    "arch": "88f6281",
                    "build": "1594",
                }
            ),
            json.dumps({"url": "/p/1.spk", "response_status": 404}),
            b"garbage",
        ]
        assert list(downloads.iter_downloads(lines, today=today)) == [
            ("p/1.spk", "88f6281", 1594, today, None, False, "catalog")
        ]
        assert list(downloads.iter_downloads([], today=today)) == []
