# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError


def setup_user(username, password, org_name=None):
    users = User.objects.filter(account__username=username)
    if org_name:
        users = users.filter(account__organization__name=org_name)
    user = users.get()
    user.set_password(password)
    user.save()
    return user


class Command(BaseCommand):
    """Sets password for user created by initial_setup from the admin module
    """

    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument(
            "--password",
            type=str,
            metavar="Password for user",
            default="setup",
        )

        parser.add_argument(
            "--username",
            type=str,
            metavar="Username for User and Account",
            default="os",
        )

        parser.add_argument(
            "--org-name",
            type=str,
            metavar="Name of the Organization of the Account",
            default=None,
        )

    def handle(self, *args, password, username, org_name, **options):
        self.stdout.write(f"Looking for user \'{username}\'..")
        try:
            setup_user(username, password, org_name)
            self.stdout.write(self.style.SUCCESS(
                f"Superuser {username} updated successfully!"))
            if password == "setup":
                self.stdout.write(
                    self.style.WARNING("Default password used. CHANGE THIS IMMEDIATELY"))
        except User.DoesNotExist:
            self.stdout.write(self.style.WARNING(f"User \'{username}\' does not exist! "
                                                 "Did you run this command in the admin module?"))
        except User.MultipleObjectsReturned:
            raise CommandError(f"Several organizations have an Account called \'{username}\'."
                               " Specify one with --org-name.")
