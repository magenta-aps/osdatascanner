# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

import pytest
from django.contrib.auth.models import User

from os2datascanner.projects.report.organizations.models import (Account, Alias,
                                                                 Organization, OrganizationalUnit,
                                                                 Position)
from os2datascanner.projects.report.reportapp.models.documentreport import DocumentReport
from os2datascanner.projects.report.reportapp.models.scanner_reference import ScannerReference

from os2datascanner.projects.grants.models import SMBGrant
from ..management.commands.event_collector import event_message_received_raw


@pytest.mark.django_db
class TestEventCollector:

    @pytest.fixture(autouse=True)
    def setup_fixture(self, create_message):
        with pytest.raises(StopIteration):
            # This function is a generator, so we need to treat it like one.
            next(event_message_received_raw(create_message))

    # CREATE #

    def test_event_collector_create_account(self, create_message_account_body):
        # Arrange/Act is performed through the fixtures.
        for account in create_message_account_body:
            # Assert: filters for every obj, unpacking all their expected params.
            assert Account.objects.filter(**account).exists() is True

            # Assert: We have to remember the User
            assert User.objects.filter(
                username=account.get("pk"),
                first_name=account.get("first_name"),
                last_name=account.get("last_name"),
            ).exists() is True

    def test_event_collector_create_alias(self, create_message_alias_body):
        # Arrange/Act is performed through the fixtures.
        for alias in create_message_alias_body:
            # Assert: filters for every obj, unpacking all their expected params.
            assert Alias.objects.filter(**alias).exists() is True

    def test_event_collector_create_org(self, create_message_org_body):
        # Arrange/Act is performed through the fixtures.
        for org in create_message_org_body:
            # Assert: filters for every obj, unpacking all their expected params.
            assert Organization.objects.filter(**org).exists() is True

    def test_event_collector_create_ou(self, create_message_ou_body):
        # Arrange/Act is performed through the fixtures.
        for ou in create_message_ou_body:
            assert OrganizationalUnit.objects.filter(**ou).exists() is True

    def test_event_collector_create_position(self, create_message_position_body):
        # Arrange/Act is performed through the fixtures.
        for position in create_message_position_body:
            # Assert: filters for every obj, unpacking all their expected params.
            assert Position.objects.filter(**position).exists() is True

    # UPDATE #

    def test_event_collector_update_org_realm(self, create_message_org_body):
        org_pk = create_message_org_body[0]["pk"]
        message = {
            'time': '2024-04-04T15:18:17+02:00',
            'type': 'bulk_event_update',
            'publisher': 'admin',
            'classes': {
                'Organization': [{
                    'pk': org_pk,
                    'name': 'Waterdeep',
                    'hostname': 'waterdeep.sword-coast.test',
                    'realm_id': 'waterdeep',
                    'sso_enabled': True,
                }],
            },
        }

        with pytest.raises(StopIteration):
            next(event_message_received_raw(message))

        org = Organization.objects.get(pk=org_pk)
        assert (org.hostname, org.realm_id, org.sso_enabled) == (
            'waterdeep.sword-coast.test', 'waterdeep', True)

    def test_event_collector_update_in_order(
            self, update_message_in_order, update_message_account_body_in_order,
            update_message_alias_body_in_order, update_message_ou_body_in_order,
            update_message_position_body_in_order, update_message_org_body_in_order):

        # Arrange is performed through the fixtures.

        # Act
        with pytest.raises(StopIteration):
            next(event_message_received_raw(update_message_in_order))

        # Assert
        for account in update_message_account_body_in_order:
            # Assert: filters for every obj, unpacking all their expected params.
            assert Account.objects.filter(**account).exists() is True
            # Assert: We have to remember the User
            assert User.objects.filter(
                username=account.get("pk"),
                first_name=account.get("first_name"),
                last_name=account.get("last_name"),
            ).exists() is True

        for alias in update_message_alias_body_in_order:
            # Assert: filters for every obj, unpacking all their expected params.
            assert Alias.objects.filter(**alias).exists() is True

        for org in update_message_org_body_in_order:
            # Assert: filters for every obj, unpacking all their expected params.
            assert Organization.objects.filter(**org).exists() is True

        for ou in update_message_ou_body_in_order:
            assert OrganizationalUnit.objects.filter(**ou).exists() is True

        for position in update_message_position_body_in_order:
            # Assert: filters for every obj, unpacking all their expected params.
            assert Position.objects.filter(**position).exists() is True

    def test_event_collector_update_not_in_order(
            self, update_message_not_in_order, update_message_account_body_not_in_order,
            update_message_alias_body_not_in_order, update_message_ou_body_not_in_order,
            update_message_position_body_not_in_order, update_message_org_body_not_in_order):

        # Arrange; Via fixture

        # Act
        with pytest.raises(StopIteration):
            next(event_message_received_raw(update_message_not_in_order))

        # Assert
        for account in update_message_account_body_not_in_order:
            # Assert: filters for every obj, unpacking all their expected params.
            assert Account.objects.filter(**account).exists() is True
            assert User.objects.filter(
                username=account.get("pk"),
                first_name=account.get("first_name"),
                last_name=account.get("last_name"),
            ).exists() is True

        for alias in update_message_alias_body_not_in_order:
            # Assert: filters for every obj, unpacking all their expected params.
            assert Alias.objects.filter(**alias).exists() is True

        for org in update_message_org_body_not_in_order:
            # Assert: filters for every obj, unpacking all their expected params.
            assert Organization.objects.filter(**org).exists() is True

        for ou in update_message_ou_body_not_in_order:
            assert OrganizationalUnit.objects.filter(**ou).exists() is True

        for position in update_message_position_body_not_in_order:
            # Assert: filters for every obj, unpacking all their expected params.
            assert Position.objects.filter(**position).exists() is True

    # GRANT Create/Update/Delete

    def test_event_collector_smbgrant(self, create_message_smbgrant,
                                      update_message_smbgrant, delete_message_smbgrant):

        with pytest.raises(StopIteration):
            next(event_message_received_raw(create_message_smbgrant))

        serialized_obj_create = create_message_smbgrant.get("classes").get("SMBGrant")[0]

        assert SMBGrant.objects.filter(**serialized_obj_create).exists()

        with pytest.raises(StopIteration):
            next(event_message_received_raw(update_message_smbgrant))

        serialized_obj_update = update_message_smbgrant.get("classes").get("SMBGrant")[0]

        assert SMBGrant.objects.filter(**serialized_obj_update).exists()

        with pytest.raises(StopIteration):
            next(event_message_received_raw(delete_message_smbgrant))

        assert SMBGrant.objects.count() == 0

    # SCANNER Create/Update

    def test_event_collector_scanner(self, create_message_scanner, update_message_scanner):

        with pytest.raises(StopIteration):
            next(event_message_received_raw(create_message_scanner))

        serialized_obj_create = create_message_scanner.get("classes").get("Scanner")[0]

        assert ScannerReference.objects.filter(
            scanner_pk=serialized_obj_create['pk'],
            scanner_name=serialized_obj_create['name'],
            organization=serialized_obj_create['organization'],
            scan_entire_org=serialized_obj_create['scan_entire_org'],
            only_notify_superadmin=serialized_obj_create['only_notify_superadmin'],
        ).exists()

        with pytest.raises(StopIteration):
            next(event_message_received_raw(update_message_scanner))

        serialized_obj_update = update_message_scanner.get("classes").get("Scanner")[0]

        assert ScannerReference.objects.filter(
            scanner_pk=serialized_obj_update['pk'],
            scanner_name=serialized_obj_update['name'],
            organization=serialized_obj_update['organization'],
            scan_entire_org=serialized_obj_update['scan_entire_org'],
            only_notify_superadmin=serialized_obj_update['only_notify_superadmin'],
        ).exists()

    # SCANNER Delete

    def test_event_collector_scanner_delete(
            self, create_message_scanner, delete_message_scanner):
        # Arrange: create the ScannerReference, and a DocumentReport tied to it.
        with pytest.raises(StopIteration):
            next(event_message_received_raw(create_message_scanner))

        scanner_pk = create_message_scanner.get("classes").get("Scanner")[0]["pk"]
        scanner_ref = ScannerReference.objects.get(scanner_pk=scanner_pk)

        DocumentReport.objects.create(
            path="test/path",
            sort_key="test",
            source_type="test",
            scanner_job=scanner_ref,
        )

        assert ScannerReference.objects.filter(scanner_pk=scanner_pk).exists()
        assert DocumentReport.objects.filter(scanner_job=scanner_ref).exists()

        # Act
        with pytest.raises(StopIteration):
            next(event_message_received_raw(delete_message_scanner))

        # Assert
        assert not ScannerReference.objects.filter(scanner_pk=scanner_pk).exists()
        assert not DocumentReport.objects.filter(scanner_job__scanner_pk=scanner_pk).exists()
