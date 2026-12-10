# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

from django.conf import settings
from django.core.management.base import CommandError
from django.db import DEFAULT_DB_ALIAS, connections


def refuse_migrate_unless_owner(using: str, **kwargs) -> None:
    """pre_migrate handler that refuses to migrate as any user but the owner."""
    user = connections[using].settings_dict["USER"]
    if using == DEFAULT_DB_ALIAS and user != settings.DATABASE_OWNER:
        raise CommandError(
            f"migrate connects as {user}, not as the owner {settings.DATABASE_OWNER};"
            " set OSDS_DATABASE_ROLE=owner"
        )
