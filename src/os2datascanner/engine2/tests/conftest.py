# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

import pytest
from io import BytesIO
from requests.models import Response

from os2datascanner.engine2.model._staging.sbsysdb import SBSYSDBSource
from os2datascanner.engine2.model.core.utilities import SourceManager
from os2datascanner.engine2.pipeline.utilities import deduplication


@pytest.fixture
def dedup_client():
    """A connection to the deduplication store named by the engine settings,
    with the database emptied before and after.

    Built the way the worker builds its own, so the settings the development
    stack and the deployments are configured with are what the tests below
    connect with. Skipped when there is no store to connect to, but a store that
    rejects those settings is a failure."""
    redis = pytest.importorskip("redis")

    conf = deduplication._dedup_settings()
    client = deduplication.build_client(conf)
    if client is None:
        pytest.skip("no deduplication store configured")

    try:
        client.ping()
    except redis.AuthenticationError:
        raise
    except redis.ConnectionError:
        pytest.skip(f"no claim store reachable at {conf['host']}")

    client.flushdb()
    yield client
    client.flushdb()


@pytest.fixture
def mock_graphcaller(monkeypatch):
    def mock_open(*args, **kwargs):
        return MockGraphCaller()

    # Mock the 'open' method of the SourceManager object
    monkeypatch.setattr(SourceManager, "open", mock_open)


class MockGraphCaller:
    def get(self, *args, **kwargs):
        # Used in test_msgraph_mail.py
        res = Response()
        res.code = 200
        res.raw = BytesIO(b'{ "id" : "a_very_real_folder_id" }')
        return res

    def paginated_get(self, url, *args, **kwargs):
        match url:
            case "sites/getAllSites?$filter=isPersonalSite ne true":
                return [
                    {"id": "domain,site1"},
                    {"id": "domain,site2"}
                ]
            case "sites/site1/lists":
                return [
                    {
                        "id": "list1",
                        "name": "Regular List",
                        "list": {"template": "genericList"},
                        "webUrl": "https://example.com/sites/site1/lists/regular"
                    },
                    {
                        "id": "list2",
                        "name": "Document Library",
                        "list": {"template": "documentLibrary"},
                        "webUrl": "https://example.com/sites/site1/lists/docs"
                    },
                    {
                        "id": "list3",
                        "name": "Catalog List",
                        "list": {"template": "genericList"},
                        "webUrl": "https://example.com/sites/site1/lists/_catalogs/content"
                    }
                ]
            case "sites/site2/lists":
                return [
                    {
                        "id": "list4",
                        "name": "Another Regular List",
                        "list": {"template": "genericList"},
                        "webUrl": "https://example.com/sites/site2/lists/regular"
                    },
                    {
                        "id": "list5",
                        "name": "Sneaky Catalog",
                        "list": {"template": "taskList"},
                        "webUrl": "https://example.com/sites/site2/lists/web_catalog"
                    }
                ]

        return None


# SBSYS

@pytest.fixture
def sbsys_source():
    return SBSYSDBSource(
            "sbsys-db-host", 1433, "SbSysNetDrift", "sa", "hunter2",
            reflect_tables=None, base_weblink=None)
