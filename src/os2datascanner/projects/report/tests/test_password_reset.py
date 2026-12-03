# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

import pytest

from os2datascanner.projects.report.organizations.models import Account
from os2datascanner.projects.shared.views.password_reset_views import (
    CustomPasswordResetForm, CustomPasswordResetView)


@pytest.mark.django_db
def test_reset_email_shows_account_username(mailoutbox, olsenbanden_organization):
    jarlaxle = Account.objects.create(
        username="jarlaxle", email="jarlaxle@bregan-daerthe.example",
        organization=olsenbanden_organization)
    form = CustomPasswordResetForm({"email": jarlaxle.email})
    assert form.is_valid()

    form.save(
        domain_override="report.example",
        email_template_name=CustomPasswordResetView.email_template_name,
        html_email_template_name=CustomPasswordResetView.html_email_template_name)

    [mail] = mailoutbox
    [(html, _mimetype)] = mail.alternatives
    for body in (mail.body, html):
        assert jarlaxle.username in body
        assert jarlaxle.user.username not in body
