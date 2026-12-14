# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

# XXX: The true (project-relative) path of this file is src/os2datascanner/
# projects/utils/database_roles.py; the administration system and report module
# reference it by relative symbolic links. Don't edit it through the symbolic
# links, as that might break them!

"""Creates the web and background database roles, or checks that they work.

apply connects as the given superuser (password from PGPASSWORD or ~/.pgpass), creates or
updates the configured roles, grants them row access and runs check. check logs in as each role
and reports what is missing.
"""

from typing import override

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import DEFAULT_DB_ALIAS, connections
from django.db.backends.base.base import BaseDatabaseWrapper
from psycopg2 import OperationalError, connect, sql
from psycopg2.extensions import connection as Psycopg2Connection
from psycopg2.extensions import encrypt_password

MISSING_TABLE_PRIVILEGES = """
    SELECT r.rolname, c.relname, privilege
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    CROSS JOIN pg_roles r
    CROSS JOIN unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE']) AS privilege
    WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v') AND r.rolname = ANY(%s)
      AND NOT has_table_privilege(r.oid, c.oid, privilege)
"""
MISSING_SEQUENCE_PRIVILEGES = """
    SELECT r.rolname, c.relname, privilege
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    CROSS JOIN pg_roles r
    CROSS JOIN unnest(ARRAY['USAGE', 'SELECT', 'UPDATE']) AS privilege
    WHERE n.nspname = 'public' AND c.relkind = 'S' AND r.rolname = ANY(%s)
      AND NOT has_sequence_privilege(r.oid, c.oid, privilege)
"""
OWNED_TABLES = """
    SELECT c.relname
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
      AND pg_has_role(%s, c.relowner, 'MEMBER')
"""
ESCALATING_ROLES = """
    SELECT rolname, rolsuper
    FROM pg_roles
    WHERE rolname <> current_user AND pg_has_role(current_user, oid, 'MEMBER')
      AND (rolsuper OR (rolbypassrls AND NOT %s))
"""


def configured_roles() -> list[tuple[str, str, bool]]:
    """The configured web and background roles as (user, password, bypasses row-level security)."""
    return [
        (user, password, bypassrls)
        for user, password, bypassrls in (
            (settings.WEB_DATABASE_USER, settings.WEB_DATABASE_PASSWORD, False),
            (settings.BACKGROUND_DATABASE_USER, settings.BACKGROUND_DATABASE_PASSWORD, True),
        )
        if user
    ]


def connect_as(user: str, password: str) -> Psycopg2Connection:
    """Returns a new autocommit connection to the default database as another user, for the caller
    to close.

    It bypasses Django, whose connection setup queries through the default connection. An empty
    password lets libpq read it from PGPASSWORD or ~/.pgpass.
    """
    params = connections[DEFAULT_DB_ALIAS].get_connection_params()
    params["user"] = user
    params.pop("password", None)
    if password:
        params["password"] = password
    connection = connect(**params)
    connection.autocommit = True
    return connection


def grant_row_access(
    connection: BaseDatabaseWrapper | Psycopg2Connection, roles: list[str], owner: str
) -> None:
    """Grants the roles row access to every table and sequence in public, including those the
    owner creates later.

    Needs the owner or a superuser.
    """
    names = sql.SQL(", ").join(sql.Identifier(role) for role in roles)
    statements = [
        "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {names}",
        "GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO {names}",
        "ALTER DEFAULT PRIVILEGES FOR ROLE {owner} IN SCHEMA public"
        " GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {names}",
        "ALTER DEFAULT PRIVILEGES FOR ROLE {owner} IN SCHEMA public"
        " GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO {names}",
    ]
    with connection.cursor() as cursor:
        for statement in statements:
            cursor.execute(sql.SQL(statement).format(names=names, owner=sql.Identifier(owner)))


def refuse_migrate_unless_owner(using: str, **kwargs) -> None:
    """pre_migrate handler that refuses to migrate as any user but the owner."""
    user = connections[using].settings_dict["USER"]
    if using == DEFAULT_DB_ALIAS and user != settings.DATABASE_OWNER:
        raise CommandError(
            f"migrate connects as {user}, not as the owner {settings.DATABASE_OWNER};"
            " set OSDS_DATABASE_ROLE=owner"
        )


def grant_row_access_after_migrate(using: str, **kwargs) -> None:
    """post_migrate handler that grants the configured roles row access as the owner."""
    if using == DEFAULT_DB_ALIAS and (roles := configured_roles()):
        grant_row_access(
            connections[using], [user for user, _, _ in roles], settings.DATABASE_OWNER
        )


def create_roles(connection: Psycopg2Connection) -> None:
    """Creates or updates the configured roles and grants them row access. Needs a superuser."""
    database = sql.Identifier(connection.info.dbname)
    with connection.cursor() as cursor:
        for user, password, bypassrls in configured_roles():
            role = sql.Identifier(user)
            cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [user])
            if not cursor.fetchone():
                cursor.execute(sql.SQL("CREATE ROLE {}").format(role))
            rls = sql.SQL("BYPASSRLS" if bypassrls else "NOBYPASSRLS")
            # Sends the hashed password, so the plaintext never reaches query logs
            hashed = sql.Literal(encrypt_password(password, user, connection))
            cursor.execute(
                sql.SQL("ALTER ROLE {} WITH LOGIN NOSUPERUSER {} PASSWORD {}").format(
                    role, rls, hashed
                )
            )
            cursor.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(database, role))
            cursor.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role))
    grant_row_access(
        connection, [user for user, _, _ in configured_roles()], settings.DATABASE_OWNER
    )


def find_role_problems(user: str, password: str, bypassrls: bool) -> list[str]:
    """Logs in as the role and lists what stops it from working as configured."""
    try:
        connection = connect_as(user, password)
    except OperationalError as ex:
        return [f"{user} cannot connect: {ex}"]
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT rolsuper, rolbypassrls, has_schema_privilege('public', 'USAGE'),"
                " has_schema_privilege('public', 'CREATE')"
                " FROM pg_roles WHERE rolname = current_user"
            )
            is_superuser, actual_bypassrls, has_schema_usage, has_schema_create = (
                cursor.fetchone()
            )
            problems = []
            if is_superuser:
                problems.append(f"{user} is a superuser")
            if actual_bypassrls != bypassrls:
                expected = "BYPASSRLS" if bypassrls else "NOBYPASSRLS"
                problems.append(f"{user} should be {expected}")
            if not has_schema_usage:
                problems.append(f"{user} lacks USAGE on schema public")
            if has_schema_create:
                problems.append(f"{user} can create objects in schema public")
            cursor.execute(ESCALATING_ROLES, [bypassrls])
            problems += [
                f"{user} is a member of {role}, which is a superuser"
                if role_is_superuser
                else f"{user} is a member of {role}, which bypasses row-level security"
                for role, role_is_superuser in cursor.fetchall()
            ]
            cursor.execute(OWNED_TABLES, [user])
            problems += [f"{user} owns {table}" for [table] in cursor.fetchall()]
            cursor.execute(MISSING_TABLE_PRIVILEGES, [[user]])
            missing = cursor.fetchall()
            cursor.execute(MISSING_SEQUENCE_PRIVILEGES, [[user]])
            missing += cursor.fetchall()
            problems += [f"{user} lacks {privilege} on {name}" for _, name, privilege in missing]
            return problems
    finally:
        connection.close()


class Command(BaseCommand):
    help = __doc__

    @override
    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("action", choices=["apply", "check"])
        parser.add_argument("--superuser", help="the superuser apply connects as")

    @override
    def handle(self, *args, action: str, superuser: str | None, **options) -> None:
        roles = configured_roles()
        if not roles:
            self.stdout.write(
                "No web or background user is configured, so every process connects with"
                " DATABASES.default"
            )
            return

        if action == "apply":
            if not superuser:
                raise CommandError("apply needs --superuser")
            if superuser in (user for user, _, _ in roles):
                raise CommandError(f"{superuser} cannot be both the superuser and a role")
            if empty := [user for user, password, _ in roles if not password]:
                raise CommandError(f"No password is configured for {', '.join(empty)}")
            try:
                connection = connect_as(superuser, "")
            except OperationalError as ex:
                raise CommandError(f"Cannot connect as {superuser}: {ex}") from ex
            try:
                create_roles(connection)
            finally:
                connection.close()

        if problems := [problem for role in roles for problem in find_role_problems(*role)]:
            raise CommandError("\n".join(problems))
        for user, _, _ in roles:
            self.stdout.write(self.style.SUCCESS(f"{user} is set up correctly"))
