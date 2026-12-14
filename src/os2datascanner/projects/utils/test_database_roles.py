# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

# XXX: The true (project-relative) path of this file is src/os2datascanner/
# projects/utils/test_database_roles.py; the administration system and report
# module reference it by relative symbolic links. Don't edit it through the
# symbolic links, as that might break them!

from collections.abc import Iterator
from io import StringIO

import pytest

from django.contrib.auth.models import Group
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import CommandError
from django.core.management.color import no_style
from django.db import connection
from psycopg2 import sql

from os2datascanner.projects.django_toml_configuration import _process_database_role
from os2datascanner.projects.utils.database_roles import (
    MISSING_SEQUENCE_PRIVILEGES,
    MISSING_TABLE_PRIVILEGES,
    connect_as,
    grant_row_access,
    refuse_migrate_unless_owner,
)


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


@pytest.fixture
def roles() -> list[str]:
    """Web and background roles the owner can switch to, granted row access."""
    roles = ["waterdeep_web", "waterdeep_background"]
    with connection.cursor() as cursor:
        for role in roles:
            cursor.execute(f"CREATE ROLE {role} NOLOGIN")
            cursor.execute(f"GRANT {role} TO CURRENT_USER")
    grant_row_access(connection, roles, connection.settings_dict["USER"])
    return roles


@pytest.mark.django_db
class TestGrantRowAccess:

    def test_roles_can_read_and_write_every_table(self, roles):
        with connection.cursor() as cursor:
            cursor.execute(MISSING_TABLE_PRIVILEGES, [roles])
            assert cursor.fetchall() == []
            cursor.execute(MISSING_SEQUENCE_PRIVILEGES, [roles])
            assert cursor.fetchall() == []

    def test_roles_can_read_and_write_tables_the_owner_creates_later(self, roles):
        with connection.cursor() as cursor:
            cursor.execute("CREATE TABLE candlekeep_tomes (id serial PRIMARY KEY)")

            cursor.execute(MISSING_TABLE_PRIVILEGES, [roles])
            assert cursor.fetchall() == []
            cursor.execute(MISSING_SEQUENCE_PRIVILEGES, [roles])
            assert cursor.fetchall() == []

    def test_role_names_are_quoted(self):
        role = 'xanathar\'s "guild"'
        with connection.cursor() as cursor:
            cursor.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(role)))

            grant_row_access(connection, [role], connection.settings_dict["USER"])

            cursor.execute(MISSING_TABLE_PRIVILEGES, [[role]])
            assert cursor.fetchall() == []

    @pytest.mark.parametrize("role", ["waterdeep_web", "waterdeep_background"])
    def test_role_can_write_rows_and_reset_sequences(self, roles, role):
        with connection.cursor() as cursor:
            cursor.execute(f"SET LOCAL ROLE {role}")
            cursor.execute("SELECT current_user")
            assert cursor.fetchone() == (role,)

            group = Group.objects.create(name="Harpers")
            group.name = "Zhentarim"
            group.save()
            # loaddata resets the sequences of the models it loads
            for statement in connection.ops.sequence_reset_sql(no_style(), [Group]):
                cursor.execute(statement)
            group.delete()

            assert not Group.objects.filter(pk=group.pk).exists()

    def test_migrate_restores_row_access(self, roles, settings):
        settings.WEB_DATABASE_USER, settings.BACKGROUND_DATABASE_USER = roles
        with connection.cursor() as cursor:
            cursor.execute("REVOKE INSERT ON auth_group FROM waterdeep_web")

            call_command("migrate", verbosity=0)

            cursor.execute(MISSING_TABLE_PRIVILEGES, [roles])
            assert cursor.fetchall() == []


@pytest.fixture
def superuser(monkeypatch) -> str:
    """The test database user, skipping the test unless it is a superuser."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_user, rolsuper FROM pg_roles WHERE rolname = current_user")
        name, is_superuser = cursor.fetchone()
    if not is_superuser:
        pytest.skip("creating roles with BYPASSRLS needs a superuser")
    monkeypatch.setenv("PGPASSWORD", connection.settings_dict["PASSWORD"])
    return name


def execute_as(user: str, *statements: str) -> None:
    """Runs statements on a separate connection, so they are visible to other logins."""
    other = connect_as(user, "")
    try:
        with other.cursor() as cursor:
            for statement in statements:
                cursor.execute(statement)
    finally:
        other.close()


@pytest.fixture
def login_roles(settings, superuser) -> Iterator[str]:
    """Web and background login roles in settings, dropped after the test."""
    settings.WEB_DATABASE_USER = "neverwinter_web"
    settings.WEB_DATABASE_PASSWORD = "lords_alliance"
    settings.BACKGROUND_DATABASE_USER = "neverwinter_background"
    settings.BACKGROUND_DATABASE_PASSWORD = "harpers"

    yield superuser

    execute_as(superuser, *(
        f"""DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN
                DROP OWNED BY {role};
                DROP ROLE {role};
            END IF;
        END $$"""
        for role in ("neverwinter_web", "neverwinter_background")
    ))


def apply(superuser: str) -> str:
    out = StringIO()
    call_command("database_roles", "apply", "--superuser", superuser, stdout=out)
    return out.getvalue()


@pytest.mark.django_db
class TestDatabaseRolesCommand:

    def test_apply_creates_roles_that_pass_check(self, login_roles):
        out = apply(login_roles)

        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT rolname, rolcanlogin, rolbypassrls FROM pg_roles"
                " WHERE rolname = ANY(%s) ORDER BY rolname",
                [["neverwinter_web", "neverwinter_background"]])
            assert cursor.fetchall() == [
                ("neverwinter_background", True, True),
                ("neverwinter_web", True, False),
            ]
        assert "neverwinter_web is set up correctly" in out
        assert "neverwinter_background is set up correctly" in out

    def test_apply_removes_superuser_from_existing_role(self, login_roles):
        execute_as(login_roles, "CREATE ROLE neverwinter_web SUPERUSER")

        assert "neverwinter_web is set up correctly" in apply(login_roles)

    def test_apply_refuses_superuser_as_role(self, login_roles, settings):
        settings.BACKGROUND_DATABASE_USER = login_roles

        with pytest.raises(CommandError, match="both the superuser and a role"):
            apply(login_roles)

    def test_check_reports_superuser(self, login_roles):
        apply(login_roles)
        execute_as(login_roles, "ALTER ROLE neverwinter_web SUPERUSER")

        with pytest.raises(CommandError, match="neverwinter_web is a superuser"):
            call_command("database_roles", "check")

    def test_check_reports_ownership_through_membership(self, login_roles, settings):
        apply(login_roles)
        execute_as(login_roles, f"GRANT {settings.DATABASE_OWNER} TO neverwinter_web")

        with pytest.raises(CommandError, match="neverwinter_web owns auth_group"):
            call_command("database_roles", "check")

    def test_check_reports_membership_of_bypassrls_role(self, login_roles):
        apply(login_roles)
        execute_as(login_roles, "GRANT neverwinter_background TO neverwinter_web")

        with pytest.raises(
            CommandError,
            match="neverwinter_web is a member of neverwinter_background,"
            " which bypasses row-level security",
        ):
            call_command("database_roles", "check")

    def test_check_reports_membership_of_superuser_role(self, login_roles):
        apply(login_roles)
        execute_as(login_roles, f"GRANT {login_roles} TO neverwinter_background")

        with pytest.raises(
            CommandError,
            match=f"neverwinter_background is a member of {login_roles}, which is a superuser",
        ):
            call_command("database_roles", "check")

    def test_check_reports_create_on_schema(self, login_roles):
        apply(login_roles)
        execute_as(login_roles, "GRANT CREATE ON SCHEMA public TO neverwinter_web")

        with pytest.raises(
            CommandError, match="neverwinter_web can create objects in schema public"
        ):
            call_command("database_roles", "check")

    def test_check_reports_missing_privileges(self, login_roles):
        apply(login_roles)
        execute_as(login_roles, "REVOKE INSERT ON auth_group FROM neverwinter_web")

        with pytest.raises(CommandError, match="neverwinter_web lacks INSERT on auth_group"):
            call_command("database_roles", "check")
