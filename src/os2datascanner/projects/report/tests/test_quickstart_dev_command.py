# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

import pytest
import re

from django.core.management import call_command

from os2datascanner.projects.report.organizations.models import Account


@pytest.fixture
def existing_user(olsenbanden_organization):
    return Account.objects.create(
        username="dev", is_superuser=True, organization=olsenbanden_organization).user


@pytest.fixture
def debug_setting_on(temp_settings):
    temp_settings.DEBUG = True


@pytest.mark.django_db
class TestQuickstartDevCommand:

    def test_debug_off(self, temp_settings, existing_user):
        temp_settings.DEBUG = False

        with pytest.raises(SystemExit) as pytest_wrapped_e:
            call_command("quickstart_dev")
        assert pytest_wrapped_e.value.code == 1

    def test_no_user(self, debug_setting_on, capfd):
        """The command should fail if there is no user with username 'dev'."""

        call_command("quickstart_dev")

        out = capfd.readouterr()[0]

        stdout_match = re.search(r"User does not exist! Did you run this "
                                 r"command in the admin module\?", out)

        assert stdout_match

    def test_user_is_staff(self, debug_setting_on, existing_user):
        """The command should find the user with username 'dev', and set the
        'is_staff'-flag to True."""

        call_command("quickstart_dev")
        existing_user.refresh_from_db()
        assert existing_user.is_staff

    def test_user_password(self, debug_setting_on, existing_user):
        """The command should find the user with username 'dev', and set the
        password to 'dev'."""

        call_command("quickstart_dev")
        existing_user.refresh_from_db()
        assert existing_user.check_password("dev")

    def test_user_in_multiple_organizations(
            self, debug_setting_on, existing_user, marvel_organization):
        """The command should configure every 'dev' user when the username
        exists in several organizations."""
        other_user = Account.objects.create(
            username="dev", is_superuser=True, organization=marvel_organization).user

        call_command("quickstart_dev")

        for user in (existing_user, other_user):
            user.refresh_from_db()
            assert user.is_staff
            assert user.check_password("dev")
