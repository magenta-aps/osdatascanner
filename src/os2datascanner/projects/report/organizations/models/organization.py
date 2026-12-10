# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

from django.db import models
from django.utils.translation import gettext_lazy as _
from rest_framework import serializers
from os2datascanner.core_organizational_structure.models import Organization as Core_Organization
from os2datascanner.core_organizational_structure.models import \
    OrganizationSerializer as Core_OrganizationSerializer
from os2datascanner.core_organizational_structure.models import OutlookCategorizeChoices

from os2datascanner.core_organizational_structure.serializer import BaseBulkSerializer


class OrganizationManager(models.Manager):

    def bulk_update(self, objects, fields, **kwargs):
        updated = super().bulk_update(objects, fields, **kwargs)
        from ..models.account import Account
        # We _might_ need to do perform some extra steps here if
        # we're dealing with user impacting organization updates.
        # These should only ever be relevant on update, as an Organization is the basis of all.
        if (field_name := "outlook_categorize_email_permission") in fields:
            for organization in objects:
                outlook_categorize_email_permission = getattr(organization, field_name)
                accs_in_org = Account.objects.filter(organization=organization)

                if outlook_categorize_email_permission == OutlookCategorizeChoices.ORG_LEVEL:
                    # Make sure we have AccountOutlookSetting objects, which in this
                    # case should have categorize_email set to True.
                    # That will use bulk_create and AccountOutlookSetting will handle
                    # the creation of categories and categorize existing.
                    accs_in_org.create_account_outlook_setting(categorize_email=True)
                # Setting NONE, will 'soft' delete existing.
                elif outlook_categorize_email_permission == OutlookCategorizeChoices.NONE:
                    from ..models.account_outlook_setting import AccountOutlookSetting
                    # We'll just go straight through AccountOutlookSetting in this case.
                    AccountOutlookSetting.objects.filter(
                        account__in=accs_in_org).delete_categories()

        return updated


class Organization(Core_Organization):
    """ Core logic lives in the core_organizational_structure app. """
    serializer_class = None
    # Set manager
    objects = OrganizationManager()

    realm_id = models.SlugField(
        allow_unicode=True,
        blank=True,
        null=True,
        verbose_name=_('Keycloak realm id'),
    )
    sso_enabled = models.BooleanField(
        default=False,
        verbose_name=_('single sign-on enabled'),
    )

    def has_categorize_permission(self) -> bool:
        return bool(
            self.outlook_categorize_email_permission in
            (OutlookCategorizeChoices.ORG_LEVEL, OutlookCategorizeChoices.INDIVIDUAL_LEVEL)
        )

    def has_smb_file_delete_permission(self) -> bool:
        return self.smb_delete_permission

    def has_exchange_email_delete_permission(self) -> bool:
        return self.exchange_delete_permission

    def has_exchange_calendar_delete_permission(self) -> bool:
        return self.exchange_calendar_delete_permission

    def has_msgraph_email_delete_permission(self) -> bool:
        return self.outlook_delete_email_permission

    def has_msgraph_calendar_delete_permission(self) -> bool:
        return self.outlook_delete_calendar_permission

    def has_msgraph_file_delete_permission(self) -> bool:
        return self.onedrive_delete_permission

    def has_gmail_email_delete_permission(self) -> bool:
        return self.gmail_delete_permission

    def has_gdrive_file_delete_permission(self) -> bool:
        return self.gdrive_delete_permission

    @property
    def false_positive_rate(self) -> float:
        from os2datascanner.projects.report.reportapp.models.documentreport import DocumentReport
        all_matches = DocumentReport.objects.filter(
            scanner_job__organization=self,
            resolution_status__isnull=False,
            number_of_matches__gte=1,
        )
        fp_matches = all_matches.filter(
            resolution_status=DocumentReport.ResolutionChoices.FALSE_POSITIVE)

        return fp_matches.count() / all_matches.count() if all_matches.count() > 0 else 0


class OrganizationBulkSerializer(BaseBulkSerializer):
    """ Bulk create & update logic lives in BaseBulkSerializer """

    def update(self, instances, validated_data):
        for instance, new_data in zip(instances, validated_data):
            for field, value in new_data.items():
                if field == "email_header_banner":
                    # We have to make sure to actually write the file to disk
                    instance.email_header_banner = value
                    instance.save()

        # ... and then just do as usual
        return super().update(instances, validated_data)

    class Meta:
        model = Organization


class OrganizationSerializer(Core_OrganizationSerializer):
    pk = serializers.UUIDField(read_only=False)
    realm_id = serializers.CharField(required=False, allow_null=True, allow_blank=True)

    class Meta(Core_OrganizationSerializer.Meta):
        model = Organization
        fields = Core_OrganizationSerializer.Meta.fields + ['realm_id', 'sso_enabled']
        list_serializer_class = OrganizationBulkSerializer


Organization.serializer_class = OrganizationSerializer
