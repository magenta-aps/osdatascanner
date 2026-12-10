# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

# XXX: The true (project-relative) path of this file is src/os2datascanner/
# projects/utils/test_database_roles.py; the administration system and report
# module reference it by relative symbolic links. Don't edit it through the
# symbolic links, as that might break them!

import pytest

from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection

from os2datascanner.projects.django_toml_configuration import _process_database_role
from os2datascanner.projects.utils.database_roles import refuse_migrate_unless_owner


@pytest.fixture
def configuration() -> dict:
    return {
        "DATABASES": {"default": {"USER": "elminster", "PASSWORD": "owner_secret"}},
        "WEB_DATABASE_USER": "volo",
        "WEB_DATABASE_PASSWORD": "web_secret",
        "BACKGROUND_DATABASE_USER": "manshoon",
        "BACKGROUND_DATABASE_PASSWORD": "background_secret",
    }


class TestDatabaseRoleSelection:

    @pytest.mark.parametrize("role,user,password", [
        ("owner", "elminster", "owner_secret"),
        ("web", "volo", "web_secret"),
        ("background", "manshoon", "background_secret"),
    ])
    def test_role_selects_credentials(self, monkeypatch, configuration, role, user, password):
        monkeypatch.setenv("OSDS_DATABASE_ROLE", role)

        _process_database_role(configuration)

        default = configuration["DATABASES"]["default"]
        assert (default["USER"], default["PASSWORD"]) == (user, password)
        assert configuration["DATABASE_OWNER"] == "elminster"

    def test_role_defaults_to_background(self, monkeypatch, configuration):
        monkeypatch.delenv("OSDS_DATABASE_ROLE", raising=False)

        _process_database_role(configuration)

        assert configuration["DATABASES"]["default"]["USER"] == "manshoon"

    @pytest.mark.parametrize("role", ["web", "background"])
    def test_no_role_users_fall_back_to_owner(self, monkeypatch, configuration, role):
        monkeypatch.setenv("OSDS_DATABASE_ROLE", role)
        configuration["WEB_DATABASE_USER"] = configuration["BACKGROUND_DATABASE_USER"] = ""

        _process_database_role(configuration)

        default = configuration["DATABASES"]["default"]
        assert (default["USER"], default["PASSWORD"]) == ("elminster", "owner_secret")

    @pytest.mark.parametrize("empty", ["WEB_DATABASE_USER", "BACKGROUND_DATABASE_USER"])
    def test_one_role_user_is_rejected(self, monkeypatch, configuration, empty):
        monkeypatch.setenv("OSDS_DATABASE_ROLE", "owner")
        configuration[empty] = ""

        with pytest.raises(ImproperlyConfigured):
            _process_database_role(configuration)

    @pytest.mark.parametrize("user,same_as", [
        ("WEB_DATABASE_USER", "elminster"),
        ("BACKGROUND_DATABASE_USER", "elminster"),
        ("BACKGROUND_DATABASE_USER", "volo"),
    ])
    def test_shared_user_is_rejected(self, monkeypatch, configuration, user, same_as):
        monkeypatch.setenv("OSDS_DATABASE_ROLE", "owner")
        configuration[user] = same_as

        with pytest.raises(ImproperlyConfigured, match="must be different users"):
            _process_database_role(configuration)

    def test_unknown_role_is_rejected(self, monkeypatch, configuration):
        monkeypatch.setenv("OSDS_DATABASE_ROLE", "vecna")

        with pytest.raises(ImproperlyConfigured):
            _process_database_role(configuration)


class TestRefuseMigrateUnlessOwner:

    def test_owner_may_migrate(self, settings):
        settings.DATABASE_OWNER = connection.settings_dict["USER"]

        refuse_migrate_unless_owner(using=connection.alias)

    def test_other_user_may_not_migrate(self, settings):
        settings.DATABASE_OWNER = "strahd"

        with pytest.raises(CommandError, match="OSDS_DATABASE_ROLE=owner"):
            refuse_migrate_unless_owner(using=connection.alias)

    @pytest.mark.django_db
    def test_migrate_refuses_other_user(self, settings):
        settings.DATABASE_OWNER = "strahd"

        with pytest.raises(CommandError, match="OSDS_DATABASE_ROLE=owner"):
            call_command("migrate", verbosity=0)
