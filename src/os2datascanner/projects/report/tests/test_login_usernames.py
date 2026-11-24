# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

import pytest
from django.contrib.auth.models import User

from os2datascanner.projects.report.organizations.models import Account
from os2datascanner.projects.report.reportapp.utils import (
    OIDCAuthenticationBackend, AccountModelBackend)


@pytest.fixture
def laeral(marvel_organization):
    account = Account.objects.create(
        username="laeral", first_name="Laeral", last_name="Silverhand",
        organization=marvel_organization)
    account.user.set_password("blackstaff")
    account.user.save()
    return account


@pytest.fixture
def volos(olsenbanden_organization, marvel_organization):
    accounts = []
    for organization in (olsenbanden_organization, marvel_organization):
        account = Account.objects.create(username="volo", organization=organization)
        account.user.set_password("tome-of-foes")
        account.user.save()
        accounts.append(account)
    return accounts


@pytest.mark.django_db
class TestAccountModelBackend:

    def authenticate(self, rf, username, password):
        return AccountModelBackend().authenticate(rf.post("/"), username, password)

    def test_authenticates_account(self, rf, laeral):
        assert self.authenticate(rf, "laeral", "blackstaff") == laeral.user

    def test_wrong_password_fails(self, rf, laeral):
        assert self.authenticate(rf, "laeral", "hunter2") is None

    def test_refuses_username_of_several_organizations(self, rf, volos):
        assert self.authenticate(rf, "volo", "tome-of-foes") is None

    def test_account_pk_fails(self, rf, laeral):
        assert self.authenticate(rf, laeral.user.username, "blackstaff") is None

    def test_user_without_account_uses_bare_username(self, rf):
        elminster = User.objects.create_user("elminster", password="mystra")

        assert self.authenticate(rf, "elminster", "mystra") == elminster


@pytest.mark.django_db
class TestOIDCAuthenticationBackend:

    def filter_users(self, rf, username):
        backend = OIDCAuthenticationBackend()
        backend.request = rf.get("/oidc/callback/")
        return backend, backend.filter_users_by_claims({"preferred_username": username})

    def test_finds_account_ignoring_case(self, rf, laeral):
        _backend, users = self.filter_users(rf, "Laeral")

        assert users == [laeral.user]

    def test_refuses_username_of_several_organizations(self, rf, volos):
        backend, users = self.filter_users(rf, "volo")

        assert not users
        assert backend.request.oidc_error_text

    def test_create_user_refuses_existing_username(self, rf, volos):
        backend = OIDCAuthenticationBackend()
        backend.request = rf.get("/oidc/callback/")
        account_count = Account.objects.count()

        assert backend.create_user({"preferred_username": "Volo"}) is None
        assert Account.objects.count() == account_count

    def test_unknown_username(self, rf, laeral):
        backend, users = self.filter_users(rf, "manshoon")

        assert not users
        assert backend.request.oidc_error_text
