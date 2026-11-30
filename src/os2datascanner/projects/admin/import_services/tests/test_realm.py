# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

import io

import pytest
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.forms import modelform_factory
from django.utils.timezone import now

from os2datascanner.projects.admin.import_services.models import Realm
from os2datascanner.projects.admin.import_services.models.realm import KeycloakClient
from os2datascanner.projects.admin.organizations.broadcast_bulk_events import BulkUpdateEvent
from os2datascanner.projects.admin.organizations.models import organization as organization_module
from os2datascanner.projects.admin.organizations.models.organization import (
    Organization, OrganizationSerializer)


@pytest.fixture
def waterdeep_realm(test_org):
    return Realm.objects.create(
        realm_id="waterdeep", organization=test_org, last_modified=now())


@pytest.fixture
def report_client(waterdeep_realm):
    return KeycloakClient.objects.create(
        realm=waterdeep_realm, client_id=settings.OIDC_RP_CLIENT_ID,
        root_url="https://report.sword-coast.test")


@pytest.mark.django_db
class TestOrganizationRealmSerialization:

    def test_without_realm(self, test_org):
        data = OrganizationSerializer(test_org).data

        assert (data["realm_id"], data["sso_enabled"]) == (None, False)

    def test_realm_without_report_client(self, test_org, waterdeep_realm):
        test_org.refresh_from_db()
        data = OrganizationSerializer(test_org).data

        assert (data["realm_id"], data["sso_enabled"]) == ("waterdeep", False)

    def test_realm_with_report_client(self, test_org, report_client):
        test_org.refresh_from_db()
        data = OrganizationSerializer(test_org).data

        assert (data["realm_id"], data["sso_enabled"]) == ("waterdeep", True)

    def test_report_client_save_and_delete_broadcast(
            self, test_org, waterdeep_realm, monkeypatch):
        published = []
        monkeypatch.setattr(organization_module, "publish_events", published.extend)

        client = KeycloakClient.objects.create(
            realm=waterdeep_realm, client_id=settings.OIDC_RP_CLIENT_ID,
            root_url="https://report.sword-coast.test")
        client.delete()

        assert [e.classes["Organization"][0]["sso_enabled"] for e in published] == [
            True, False]


@pytest.fixture
def baldurs_gate_org(test_client):
    return Organization.objects.create(name="Baldur's Gate", client=test_client)


@pytest.mark.django_db
class TestOrganizationHostname:

    def test_save_lowercases(self, test_org):
        test_org.hostname = " Waterdeep.Sword-Coast.test "
        test_org.save()

        assert test_org.hostname == "waterdeep.sword-coast.test"

    @pytest.mark.parametrize("hostname", ["", "   "])
    def test_save_stores_blank_as_null(self, test_org, hostname):
        test_org.hostname = hostname
        test_org.save()

        assert test_org.hostname is None

    @pytest.mark.parametrize("hostname", [
        "https://waterdeep.test", "waterdeep.test:8040", "waterdeep.test/report", "-waterdeep.test",
        "localhost",
    ])
    def test_rejects_non_hostnames(self, test_org, hostname):
        test_org.hostname = hostname

        with pytest.raises(ValidationError) as exc:
            test_org.full_clean()
        assert "hostname" in exc.value.message_dict

    def test_form_rejects_case_insensitive_duplicate(self, test_org, baldurs_gate_org):
        test_org.hostname = "waterdeep.sword-coast.test"
        test_org.save()
        form = modelform_factory(Organization, fields=["hostname"])(
            {"hostname": "Waterdeep.Sword-Coast.test"}, instance=baldurs_gate_org)

        assert not form.is_valid()
        assert "hostname" in form.errors

    def test_accepts_hostname(self, test_org):
        test_org.hostname = "Waterdeep.Sword-Coast.test"
        test_org.full_clean()


@pytest.mark.django_db
class TestBroadcastUpdateOrgs:

    def test_sends_each_organization_as_an_update(
            self, test_org, report_client, baldurs_gate_org, monkeypatch):
        from os2datascanner.projects.admin.adminapp.management.commands import broadcast
        published = []
        monkeypatch.setattr(broadcast, "publish_events", published.extend)

        call_command("broadcast", "--update-orgs", stdout=io.StringIO())

        assert all(isinstance(event, BulkUpdateEvent) for event in published)
        organizations = {o["name"]: o for e in published for o in e.classes["Organization"]}
        assert organizations.keys() == {"test_org", "Baldur's Gate"}
        assert organizations["test_org"]["realm_id"] == "waterdeep"
        assert organizations["test_org"]["sso_enabled"]
        assert organizations["Baldur's Gate"]["slug"] == "baldurs-gate"
