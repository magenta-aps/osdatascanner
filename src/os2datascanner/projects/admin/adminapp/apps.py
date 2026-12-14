# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

from typing import override

from django.apps import AppConfig
from django.db.models.signals import post_migrate, pre_migrate

from os2datascanner.projects.utils.database_roles import (
    grant_row_access_after_migrate,
    refuse_migrate_unless_owner,
)


class AdminappConfig(AppConfig):
    name = "os2datascanner.projects.admin.adminapp"
    label = 'os2datascanner'
    verbose_name = "OS2datascanner"
    default = True

    @override
    def ready(self) -> None:
        pre_migrate.connect(refuse_migrate_unless_owner, sender=self)
        post_migrate.connect(grant_row_access_after_migrate, sender=self)
