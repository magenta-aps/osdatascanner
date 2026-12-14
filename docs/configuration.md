# Configuration

The OSdatascanner system is configured using `.toml`-files -- one for each
module. Most configuration settings come with reasonable defaults and need not
be changed for a standard set-up, but most can be adjusted as needed, and a few
must be given in order for the system to work. Below follows minimal examples
for each module.

## Configuration for the Admin-module

An almost minimal example of the `admin-user-settings.toml` configuration file:

```toml
SECRET_KEY = "<some secret key - see Django documentation>"
DECRYPTION_HEX = "<hex value of 32 random bytes for en-/decryption>"

# [site]
# The URL of this site, used in links in emails and in the redirect URL for
# OAuth 2.0 services. (This value should end with a forward slash.)
SITE_URL = "<domain url for admin module>"
# See the official Django documentation for details on ALLOWED_HOSTS
ALLOWED_HOSTS = []

# [scans] All scans are disabled by default, enable only the ones to use
ENABLE_FILESCAN = true
ENABLE_WEBSCAN = true
ENABLE_EXCHANGESCAN = true

# [email]
DEFAULT_FROM_EMAIL = "<email address used as sender from the system>"
ADMIN_EMAIL = "<email address for sys-admin>"
EMAIL_HOST = "<host name of email service>"

[amqp]
# Nested amqp settings are picked up by the common amqp utility module
AMQP_HOST = "<amqp service name>"
AMQP_USER = "<amqp user name>"
AMQP_PWD = "<amqp user password>"

[DATABASES]

    [DATABASES.default]
    ENGINE = "django.db.backends.postgresql_psycopg2"
    NAME = "os2datascanner_admin"
    USER = "<user name for dedicated admin db-user>"
    PASSWORD = "<user password for dedicated admin db-user>"
    HOST = "<database service name>"
```

### Keycloak Settings
These settings are not mandatory for running the admin module, but can be used to enable LDAP import of users and hierarchy.

A prerequisite for this functionality is running and configuring a Keycloak instance.
OSdatascanner contains a Keycloak installation that can be used, but using an external installation is also possible.

To configure the admin module's Keycloak functionality the following settings must be set.
```toml
# [keycloak]
KEYCLOAK_BASE_URL = "" # Host url for Keycloak
KEYCLOAK_ADMIN_CLIENT = "" # Admin client to use Keycloak's API to perform actions
KEYCLOAK_ADMIN_SECRET = "" # Admin client secret for authenticating 
```



## Configuration for the Engine components

A minimal example of the `enginge-user-settings.toml` configuration file:

```toml
[amqp]
# Nested amqp settings are picked up by the common amqp utility module
AMQP_HOST = "<amqp service name>"
AMQP_USER = "<amqp user name>"
AMQP_PWD = "<amqp user password>"
```

Each container also accepts the following environment variables:

|Variable|                   Values                    |Default|
|:------:|:-------------------------------------------:|:-----:|
|LOG_LEVEL| critical, error, warn, warning, info, debug |info|
|ENABLE_PROFILING|                 true, false                 |false|
|EXPORT_METRICS|                 true, false                 |false|
|PROMETHEUS_PORT|                 port number                 |9091|
|WIDTH|                 size (int)                  |3|
|SCHEDULE_ON_CPU|                  cpu (int)                  |None|
|RESTART_AFTER|             Message count (int)             |None|


## Configuration for the Report-module

An almost minimal example of the `report-user-settings.toml` configuration file
can be seen below. 

```toml
SECRET_KEY = "<some secret key - see Django documentation>"

# [site]
# The URL of this site, used in links in emails and in the redirect URL for
# OAuth 2.0 services. (This value should end with a forward slash.)
SITE_URL = "<domain url for admin module>"
# See the official Django documentation for details on ALLOWED_HOSTS
ALLOWED_HOSTS = []

# [installation]
# The name of the institution, to be included in the notification signoff
NOTIFICATION_INSTITUTION = '<organisation name>'

# [email]
DEFAULT_FROM_EMAIL = "<email address used as sender from the system>"
ADMIN_EMAIL = "<email address for sys-admin>"
EMAIL_HOST = "<host name of email service>"

[amqp]
# Nested amqp settings are picked up by the common amqp utility module
AMQP_HOST = "<amqp service name>"
AMQP_USER = "<amqp user name>"
AMQP_PWD = "<amqp user password>"

[DATABASES]

    [DATABASES.default]
    ENGINE = "django.db.backends.postgresql_psycopg2"
    NAME = "os2datascanner_admin"
    USER = "<user name for dedicated admin db-user>"
    PASSWORD = "<user password for dedicated admin db-user>"
    HOST = "<database service name>"
```

## Database roles

By default, every admin and report process connects to its database with `DATABASES.default`,
the user that owns the tables. An installation can instead split the connections between three
roles by setting both role users:

```toml
WEB_DATABASE_USER = "<user name for the web role>"
WEB_DATABASE_PASSWORD = "<password for the web role>"
BACKGROUND_DATABASE_USER = "<user name for the background role>"
BACKGROUND_DATABASE_PASSWORD = "<password for the background role>"
```

Set both users or neither; setting only one stops every process at startup, as does reusing
`DATABASES.default.USER` or one user for both roles. With neither, the rest of this section does
not apply and nothing changes.

With both set, each module connects as one of these roles:

| Role | Used by | Privileges |
|---|---|---|
| owner | `migrate` | Owns the tables. `DATABASES.default` |
| web | the webservers | `NOBYPASSRLS`, reads and writes rows |
| background | collectors, the job runner and management commands | `BYPASSRLS`, reads and writes rows |

Row-level security does not apply to a table's owner, and the owner can disable it, so only
`migrate` connects as the owner. Roles exist once per PostgreSQL server, not per database, so
give the admin and report modules different role names.

The environment variable `OSDS_DATABASE_ROLE` selects the role. The webservers set it to `web`
in `asgi.py`, the `migrate` process must set it to `owner`, and every other process defaults
to `background`. Without the role users, every role connects with `DATABASES.default`. Pytest
runs as `owner`, as it creates the test database; the Django test runner needs
`OSDS_DATABASE_ROLE=owner` set explicitly.

A process that sets no role bypasses row-level security. Defaulting to `web` instead would make
collectors and management commands silently see no rows, so every web entrypoint must go
through `asgi.py`.

`migrate` refuses to run as any user but the owner. After migrating, it grants the web and
background roles `SELECT`, `INSERT`, `UPDATE` and `DELETE` on all tables and `USAGE`, `SELECT`
and `UPDATE` on all sequences in the `public` schema (`loaddata` resets sequences). Default
privileges extend this to every table and sequence the owner creates later.

### Secrets per process

A process only needs the password of the role it connects as. Settings can be overridden by
environment variables (`WEB_DATABASE_PASSWORD`, `DATABASES__default__PASSWORD`), so the owner
password can be kept out of every process but `migrate`:

| Process | `OSDS_DATABASE_ROLE` | Needs |
|---|---|---|
| webservers | `web` (set by `asgi.py`) | both role users, `WEB_DATABASE_PASSWORD`, `DATABASES.default.USER` |
| collectors, job runner, cron | unset (`background`) | both role users, `BACKGROUND_DATABASE_PASSWORD`, `DATABASES.default.USER` |
| `migrate` | `owner` | both role users, `DATABASES.default` |
| `database_roles` | unset (`background`) | both role users and passwords, `DATABASES.default.USER` |

`DATABASES.default.USER` names the owner, which `migrate` must connect as and the role users must
differ from. Set it to the real owner even where its password is left out, as it otherwise
falls back to the default in `default-settings.toml`.

### Setting up the roles

The roles can be created by the deployment or by the
[`database_roles apply`](management-commands.md#database_roles) command. Either way, each role
must be `LOGIN` and `NOSUPERUSER`, the web role `NOBYPASSRLS` and the background role
`BYPASSRLS`, and neither may be a member of the owner, a superuser or, for the web role, a
`BYPASSRLS` role. `CONNECT` on the database and `USAGE` on the `public` schema come from the
`PUBLIC` defaults; grant them to the roles if the installation has revoked those.

A new installation can use the roles from the start: create the roles, run `migrate` with the
four settings in place, then start the other processes. To move an existing installation onto
the roles:

1. Set `OSDS_DATABASE_ROLE=owner` on the `migrate` process. Without the role settings this
   changes nothing.
2. Let the new users connect: add them wherever `pg_hba.conf`, a firewall, a connection pooler
   or a connection limit names database users.
3. Create the roles for each module, either in the deployment or with
   `django-admin database_roles apply --superuser <superuser>` from a one-off process that has
   the four settings, with the superuser's password in `PGPASSWORD` or `~/.pgpass`.
4. Run `migrate` for each module with both role users set. It grants the roles row access.
5. Set the four settings for every other process and restart them.
6. Run `django-admin database_roles check` for each module.

Until step 5, the other processes still connect as the owner. To roll back, empty the four
settings and restart; the roles can stay.

### Maintenance

- `migrate` fails with "permission denied for table" while a table in `public` belongs to
  another user, for instance after restoring a dump with `pg_restore --no-owner` as a superuser.
  Give the tables and sequences back to the owner with `ALTER TABLE ... OWNER TO <owner>` and
  run `migrate` again. `check` lists what the roles lack.
- A new role password applies to new connections at once. Change it in the settings and restart
  the processes of that role together.
- Before PostgreSQL 15, `PUBLIC` may create objects in the `public` schema, which `check`
  reports. Fix it with `REVOKE CREATE ON SCHEMA public FROM PUBLIC` and
  `GRANT CREATE ON SCHEMA public TO <owner>`.

## Gunicorn

The two Django apps and the API use `Gunicorn` to serve web requests. By
default Gunicorn starts up `CPU_COUNT*2+1` workers. To override this default
use the `GUNICORN_WORKERS` environment variable. Eg.  `GUNICORN_WORKERS=2`.

## Note

The configuration system is _layered_; each module defines a basic set of
sensible defaults, and user configuration is applied on top of that set.
The layering is strictly enforced by default, so you can't define a setting
not already defined by a lower level.

| Base | User | Allowed? |
| ---- | ---- | -------- |
| `SECRET_KEY = "placeholder"` | `SECRET_KEY = "ProductionValue!4"` | yes |
| `HOSTNAME = "localhost"` | `HOSTNAME = "production.vstkom.internal"` | yes |
| (`TIME_ZONE` not set) | `TIME_ZONE = "Europe/Copenhagen"` | no |

You can override this enforcement and extend the set of allowed settings at
any level by setting the special setting `__also__` to a list of names of
settings:

| Base | User | Allowed? |
| ---- | ---- | -------- |
| (`TIME_ZONE` not set) | `TIME_ZONE = "Europe/Copenhagen"` | no |
| (`TIME_ZONE` not set) | `__also__ = ["TIME_ZONE"]`<br>`TIME_ZONE = "Europe/Copenhagen"` | yes |
