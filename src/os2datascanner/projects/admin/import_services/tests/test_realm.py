# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

import io
import json

import pytest
import requests
from django.conf import settings
from django.contrib.messages import get_messages
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.management import CommandError, call_command
from django.db import IntegrityError, transaction
from django.forms import modelform_factory
from django.urls import reverse
from django.utils.timezone import now

from os2datascanner.projects.admin.core.models.client import ImportSource

from os2datascanner.projects.admin.import_services.models import (
    AuthenticationFlow, IdentityProvider, Realm)
from os2datascanner.projects.admin.import_services.models.realm import KeycloakClient
from os2datascanner.projects.admin.organizations.broadcast_bulk_events import BulkUpdateEvent
from os2datascanner.projects.admin.organizations.models import organization as organization_module
from os2datascanner.projects.admin.organizations.models.organization import (
    Organization, OrganizationSerializer)
from os2datascanner.projects.admin.organizations.views import keycloak_sso_views
from os2datascanner.projects.admin.organizations.views.keycloak_sso_views import IdPForm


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


class FakeKeycloak:
    """The client endpoints of the Keycloak admin API of a realm. Raises
    HTTPError for error responses, as TokenCaller does."""

    def __init__(self, *clients):
        self.clients = [{"id": f"id-{i}"} | c for i, c in enumerate(clients)]
        self.down = False
        self.posts = 0

    @staticmethod
    def response(status, body=None):
        response = requests.Response()
        response.status_code = status
        response._content = json.dumps(body).encode()
        response.raise_for_status()
        return response

    def get(self, tail, params):
        assert tail == "/clients"
        if self.down:
            return self.response(503)
        return self.response(
            200, [c for c in self.clients if c["clientId"] == params["clientId"]])

    def post(self, tail, json):
        assert tail == "/clients"
        if self.down:
            return self.response(503)
        self.posts += 1
        self.clients.append({"id": f"id-{len(self.clients)}"} | json)
        return self.response(201)

    def put(self, tail, json):
        if self.down:
            return self.response(503)
        [client] = [c for c in self.clients if tail == f"/clients/{c['id']}"]
        client.update(json)
        return self.response(204)


@pytest.fixture
def keycloak(monkeypatch, settings):
    settings.REPORT_URL = "https://report.sword-coast.test"
    settings.OIDC_RP_CLIENT_SECRET = "tarrasque"
    fake = FakeKeycloak()
    monkeypatch.setattr(Realm, "make_caller", lambda realm: fake)
    return fake


@pytest.fixture
def baldurs_gate_org(test_client):
    return Organization.objects.create(name="Baldur's Gate", client=test_client)


@pytest.mark.django_db
class TestSyncReportClient:

    def test_creates_client(self, test_org, waterdeep_realm, keycloak):
        client = KeycloakClient.sync_report_client(waterdeep_realm)

        [created] = keycloak.clients
        assert created["clientId"] == settings.OIDC_RP_CLIENT_ID
        assert created["rootUrl"] == "https://report.sword-coast.test"
        assert created["secret"] == settings.OIDC_RP_CLIENT_SECRET
        assert created["publicClient"] is False
        assert client.pk is not None
        test_org.refresh_from_db()
        assert OrganizationSerializer(test_org).data["sso_enabled"]

    def test_updates_client_only_keycloak_has(self, waterdeep_realm, keycloak):
        keycloak.clients = FakeKeycloak({
            "clientId": settings.OIDC_RP_CLIENT_ID, "rootUrl": "https://old.test",
            "publicClient": True, "secret": "generated",
            "redirectUris": ["https://old.test/*"]}).clients

        KeycloakClient.sync_report_client(waterdeep_realm)

        [updated] = keycloak.clients
        assert keycloak.posts == 0
        assert updated["rootUrl"] == "https://old.test"
        assert updated["secret"] == settings.OIDC_RP_CLIENT_SECRET
        assert updated["publicClient"] is False
        assert updated["redirectUris"] == ["https://old.test/*"]
        assert waterdeep_realm.clients.get().root_url == "https://old.test"

    def test_recreates_client_only_admin_has(self, report_client, keycloak):
        KeycloakClient.sync_report_client(report_client.realm)

        [created] = keycloak.clients
        assert created["clientId"] == settings.OIDC_RP_CLIENT_ID

    def test_saves_nothing_when_keycloak_fails(self, waterdeep_realm, keycloak):
        keycloak.down = True

        with pytest.raises(requests.HTTPError):
            KeycloakClient.sync_report_client(waterdeep_realm)
        assert not waterdeep_realm.clients.exists()

    def test_requires_secret_when_another_realm_has_client(
            self, waterdeep_realm, baldurs_gate_org, keycloak, settings):
        settings.OIDC_RP_CLIENT_SECRET = ""
        baldurs_gate_realm = Realm.objects.create(
            realm_id="baldurs-gate", organization=baldurs_gate_org, last_modified=now())
        KeycloakClient.objects.create(
            realm=baldurs_gate_realm, client_id=settings.OIDC_RP_CLIENT_ID,
            root_url="https://report.sword-coast.test")

        with pytest.raises(ImproperlyConfigured):
            KeycloakClient.sync_report_client(waterdeep_realm)
        assert not keycloak.clients

    def test_updates_recorded_client_without_secret_when_another_realm_has_client(
            self, report_client, baldurs_gate_org, keycloak, settings):
        settings.OIDC_RP_CLIENT_SECRET = ""
        baldurs_gate_realm = Realm.objects.create(
            realm_id="baldurs-gate", organization=baldurs_gate_org, last_modified=now())
        KeycloakClient.objects.create(
            realm=baldurs_gate_realm, client_id=settings.OIDC_RP_CLIENT_ID,
            root_url="https://report.sword-coast.test")
        keycloak.clients = FakeKeycloak({"clientId": settings.OIDC_RP_CLIENT_ID}).clients

        assert KeycloakClient.sync_report_client(report_client.realm) == report_client
        assert "secret" not in keycloak.clients[0]
        assert "publicClient" not in keycloak.clients[0]

    def test_leaves_client_type_to_keycloak_without_secret(
            self, waterdeep_realm, keycloak, settings):
        settings.OIDC_RP_CLIENT_SECRET = ""

        KeycloakClient.sync_report_client(waterdeep_realm)

        assert "secret" not in keycloak.clients[0]
        assert "publicClient" not in keycloak.clients[0]

    def test_creates_client_without_root_url_without_report_url(
            self, waterdeep_realm, keycloak, settings):
        settings.REPORT_URL = "*"

        KeycloakClient.sync_report_client(waterdeep_realm)

        assert "rootUrl" not in keycloak.clients[0]


@pytest.mark.django_db
class TestAuthenticationFlow:

    def test_flow_name_is_unique_per_realm(self, waterdeep_realm, baldurs_gate_org):
        baldurs_gate_realm = Realm.objects.create(
            realm_id="baldurs-gate", organization=baldurs_gate_org, last_modified=now())
        AuthenticationFlow.objects.create(realm=waterdeep_realm, flow_name="NON-FEDERATED")

        AuthenticationFlow.objects.create(realm=baldurs_gate_realm, flow_name="NON-FEDERATED")
        with pytest.raises(IntegrityError), transaction.atomic():
            AuthenticationFlow.objects.create(realm=waterdeep_realm, flow_name="NON-FEDERATED")


@pytest.mark.django_db
class TestSSOViewsReportClient:

    @pytest.fixture(autouse=True)
    def keycloak_enabled(self, settings, test_org):
        settings.KEYCLOAK_ENABLED = True
        test_org.client.import_source = ImportSource.LDAP
        test_org.client.save()

    @pytest.fixture
    def idp(self):
        return IdentityProvider(
            entity_id="https://candlekeep.sword-coast.test/saml",
            idp_entity_id="https://candlekeep.sword-coast.test/idp",
            single_sign_on_service_url="https://candlekeep.sword-coast.test/sso")

    @staticmethod
    def form_data(idp):
        return {k: v for k, v in IdPForm(instance=idp).initial.items()
                if v is not None and v is not False}

    def save(self, client, user_admin, idp, realm):
        idp.realm = realm
        idp.save()
        client.force_login(user_admin)
        return client.post(
            reverse("edit-sso", kwargs={"org_id": realm.organization.pk}), self.form_data(idp))

    def test_create_requires_secret_before_changing_keycloak(
            self, monkeypatch, client, user_admin, test_org, idp, baldurs_gate_org, keycloak,
            settings):
        monkeypatch.setattr(keycloak_sso_views, "create_realm", lambda realm_id: None)
        settings.OIDC_RP_CLIENT_SECRET = ""
        baldurs_gate_realm = Realm.objects.create(
            realm_id="baldurs-gate", organization=baldurs_gate_org, last_modified=now())
        KeycloakClient.objects.create(
            realm=baldurs_gate_realm, client_id=settings.OIDC_RP_CLIENT_ID,
            root_url="https://report.sword-coast.test")
        keycloak.down = True
        client.force_login(user_admin)

        response = client.post(
            reverse("add-sso", kwargs={"org_id": test_org.pk}), self.form_data(idp))

        assert response.status_code == 200
        assert response.context["form"].non_field_errors()
        assert not IdentityProvider.objects.exists()

    def test_update_leaves_existing_report_client_alone(
            self, client, user_admin, idp, report_client, keycloak):
        keycloak.down = True

        response = self.save(client, user_admin, idp, report_client.realm)

        assert response.status_code == 302
        assert response.url == "/organizations/"

    def test_update_creates_missing_report_client(
            self, client, user_admin, idp, waterdeep_realm, keycloak):
        response = self.save(client, user_admin, idp, waterdeep_realm)

        assert response.status_code == 302
        assert response.url == "/organizations/"
        assert [c["clientId"] for c in keycloak.clients] == [settings.OIDC_RP_CLIENT_ID]
        assert idp.realm.clients.exists()

    def test_update_reports_failure_and_returns_to_form(
            self, client, user_admin, idp, waterdeep_realm, keycloak):
        keycloak.down = True

        response = self.save(client, user_admin, idp, waterdeep_realm)

        assert response.status_code == 302
        assert response.url == reverse(
            "edit-sso", kwargs={"org_id": idp.realm.organization.pk})
        assert [m.level_tag for m in get_messages(response.wsgi_request)] == ["error"]
        assert not idp.realm.clients.exists()


@pytest.mark.django_db
class TestSyncReportClientsCommand:

    def test_syncs_every_realm_with_client(
            self, monkeypatch, test_org, report_client, baldurs_gate_org, keycloak):
        Realm.objects.create(
            realm_id="baldurs-gate", organization=baldurs_gate_org, last_modified=now())
        baldurs_gate_keycloak = FakeKeycloak()
        monkeypatch.setattr(Realm, "make_caller", lambda realm: (
            baldurs_gate_keycloak if realm.realm_id == "baldurs-gate" else keycloak))

        call_command("keycloakctl", "sync-report-clients", stdout=io.StringIO())

        assert [c["clientId"] for c in keycloak.clients] == [settings.OIDC_RP_CLIENT_ID]
        assert not baldurs_gate_keycloak.clients
        assert list(KeycloakClient.objects.values_list("realm__realm_id", flat=True)) == [
            "waterdeep"]

    def test_skips_realm_without_recorded_client(self, waterdeep_realm, keycloak):
        keycloak.clients = FakeKeycloak({
            "clientId": settings.OIDC_RP_CLIENT_ID, "secret": "generated"}).clients
        stdout = io.StringIO()

        call_command("keycloakctl", "sync-report-clients", stdout=stdout)

        assert "skipped" in stdout.getvalue()
        assert keycloak.clients[0]["secret"] == "generated"
        assert not waterdeep_realm.clients.exists()

    def test_fails_without_secret(self, report_client, keycloak, settings):
        settings.OIDC_RP_CLIENT_SECRET = ""

        with pytest.raises(CommandError):
            call_command("keycloakctl", "sync-report-clients", stdout=io.StringIO())
        assert not keycloak.clients

    def test_fails_when_a_realm_fails(self, report_client, keycloak):
        keycloak.down = True

        with pytest.raises(CommandError):
            call_command("keycloakctl", "sync-report-clients",
                         stdout=io.StringIO(), stderr=io.StringIO())

    def test_fails_for_unknown_realm_id(self, waterdeep_realm, keycloak):
        with pytest.raises(CommandError):
            call_command("keycloakctl", "sync-report-clients", "--realm-id", "neverwinter",
                         stdout=io.StringIO())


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
