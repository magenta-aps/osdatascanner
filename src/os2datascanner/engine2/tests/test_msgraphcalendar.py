# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

import time

import pytest

from os2datascanner.engine2.model.msgraph.calendar import MSGraphCalendarEventHandle


@pytest.fixture(autouse=True)
def local_timezone(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Copenhagen")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def handle():
    return MSGraphCalendarEventHandle(
            source=None,
            path="path/to/event",
            event_subject="Event subject",
            weblink="https://example.com/event",
            start={
                "dateTime": "2023-03-13T09:00:00.000",
                "timeZone": "UTC"})


class TestMSGraphCalendarEventHandle:
    @pytest.mark.parametrize("tz,utc,local", [
        ("Europe/Copenhagen", "2023-03-13T09:00:00.000", "10:00 13/3/23"),
        ("Europe/Copenhagen", "2023-07-13T09:00:00.000", "11:00 13/7/23"),
        ("Asia/Tokyo", "2023-03-13T09:00:00.000", "18:00 13/3/23"),
    ])
    def test_start(self, handle, monkeypatch, tz, utc, local):
        monkeypatch.setenv("TZ", tz)
        time.tzset()
        handle._start["dateTime"] = utc
        assert handle.start == local

    def test_presentation_name(self, handle):
        assert handle.presentation_name == "[10:00 13/3/23] Event subject"

    def test_presentation_url(self, handle):
        assert handle.presentation_url == "https://example.com/event"
