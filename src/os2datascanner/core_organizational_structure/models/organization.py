# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

import datetime
from typing import override
from django.db.models import ImageField
from recurrence.fields import RecurrenceField
from uuid import uuid4

from django.db import models
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator, EmailValidator, DomainNameValidator
from drf_extra_fields.fields import Base64ImageField
from rest_framework import serializers
from ..serializer import BaseSerializer


char_dict = {
    "Æ": "Ae",
    "Ø": "Oe",
    "Å": "Aa",
    "æ": "ae",
    "ø": "oe",
    "å": "aa",
}


def replace_nordics(name: str):
    """ Replaces 'æ', 'ø' and 'å' with 'ae', 'oe' and 'aa'."""
    global char_dict
    for char in char_dict:
        name = name.replace(char, char_dict[char])
    return name


class StatisticsPageConfigChoices(models.TextChoices):
    MANAGERS = "M", "Managers"
    DPOS = "D", "Data Protection Officers"
    SUPERUSERS = "S", "Superusers"
    NONE = "N", "None"


class SBSYSTabConfigChoices(models.TextChoices):
    NONE = "N", _("Hidden for all")
    WITH_PERMISSION = "P", _("Visible with permission")
    ALL = "A", _("Visible for all")


class SupportContactChoices(models.TextChoices):
    NONE = "NO", _("None")
    WEBSITE = "WS", _("Website")
    EMAIL = "EM", _("Email")


class DPOContactChoices(models.TextChoices):
    NONE = "NO", _("None")
    SINGLE_DPO = "SD", _("Single DPO")
    UNIT_DPO = "UD", _("Unit DPO")


class OutlookCategorizeChoices(models.TextChoices):
    ORG_LEVEL = "ORG", _("Automatic categorization for everyone")
    INDIVIDUAL_LEVEL = "IND", _("Individual users manage categorization")
    NONE = "NON", _("Categorization disabled")


class LeaderTabConfigChoices(models.TextChoices):
    UNITS = "UNI", _("Only allow managers to see units they manage in the leader overview")
    ACCOUNTS = "ACC", _("Only allow managers to see accounts they manage in the leader overview")
    BOTH = "BOT", _("Allow managers to see both units and accounts they manage in the leader "
                    "overview")


class Organization(models.Model):
    """Stores data for a specific organization.

    An Organization represents the administrative context for a self-contained
    organization, with an optional reference to a representation of its
    hierarchical structure.

    Note that the system distinguishes between Client and Organization. This
    is to allow the case where one Client (e.g. a service provider) administers
    scans for several Organizations.

    All Organizations are related to exactly one Client.
    """

    serializer_class = None

    uuid = models.UUIDField(
        primary_key=True,
        default=uuid4,
        editable=False,
        verbose_name=_('UUID'),
    )
    name = models.CharField(
        max_length=256,
        verbose_name=_('name'),
    )
    slug = models.SlugField(
        max_length=256,
        allow_unicode=True,
        unique=True,
        verbose_name=_('slug'),
    )
    hostname = models.CharField(
        max_length=253,
        unique=True,
        blank=True,
        null=True,
        # Requires a top-level domain, so development hostnames are <name>.localhost,
        # which browsers resolve to the local machine
        validators=[DomainNameValidator(
            accept_idna=False,
            message=_("enter a hostname without scheme, port or path"))],
        verbose_name=_('hostname'),
        help_text=_("hostname of the report module for this organization, without scheme "
                    "or port. Used to select the organization's Keycloak realm at login"),
    )
    contact_email = models.CharField(
        max_length=256,
        blank=True,
        null=True,
        verbose_name=_('email'),
    )
    contact_phone = models.CharField(
        max_length=32,
        blank=True,
        null=True,
        verbose_name=_('phone number'),
    )

    email_notification_schedule = RecurrenceField(
        max_length=1024,
        null=True,
        blank=True,
        default="RRULE:FREQ=WEEKLY;BYDAY=FR",
        include_dtstart=False,
        verbose_name=_('Email notification interval')
    )

    dtstart = models.DateField(default=datetime.date.today, verbose_name=_('schedule start time'))

    email_header_banner = ImageField(null=True, blank=True,
                                     verbose_name=_("Email header banner"))

    # Retention policy settings
    retention_policy = models.BooleanField(default=False, verbose_name=_("retention policy"))
    retention_days = models.PositiveIntegerField(
        default=30, verbose_name=_("retention days"), blank=True)

    # Outlook settings
    outlook_delete_email_permission = models.BooleanField(
        default=False,
        verbose_name=_("allow deletion of emails in Outlook directly"))

    outlook_delete_calendar_permission = models.BooleanField(
        default=False,
        verbose_name=_("allow deletion of calendar events in Outlook directly"))

    outlook_categorize_email_permission = models.CharField(
        max_length=3,
        choices=OutlookCategorizeChoices.choices,
        default=OutlookCategorizeChoices.NONE,
        verbose_name=_("Outlook category settings"),
        help_text=_(
            "Choose whether matched emails are automatically categorized for the entire "
            "organization, categorized individually by users, or not categorized at all."
        )
    )

    # Onedrive/Sharepoint
    onedrive_delete_permission = models.BooleanField(
        default=False,
        verbose_name=_("allow deletion of online drive files directly")
    )

    # smb settings
    smb_delete_permission = models.BooleanField(
        default=False,
        verbose_name=_("allow deletion of on-premise drive files directly")
    )

    # Exchange settings
    exchange_delete_permission = models.BooleanField(
        default=False,
        verbose_name=_("allow deletion of emails on Exchange server directly")
    )

    exchange_calendar_delete_permission = models.BooleanField(
        default=False,
        verbose_name=_("allow deletion of calendar events on Exchange server directly")
    )

    # Gmail settings
    gmail_delete_permission = models.BooleanField(
        default=False,
        verbose_name=_("allow deletion of emails in gmail directly")
    )

    # Google Drive settings
    gdrive_delete_permission = models.BooleanField(
        default=False,
        verbose_name=_("allow deletion of files in Google Drive directly")
    )

    # Access settings
    leadertab_access = models.CharField(
        max_length=1,
        choices=StatisticsPageConfigChoices.choices,
        default=StatisticsPageConfigChoices.MANAGERS,
        verbose_name=_("Leadertab access")
    )
    dpotab_access = models.CharField(
        max_length=1,
        choices=StatisticsPageConfigChoices.choices,
        default=StatisticsPageConfigChoices.DPOS,
        verbose_name=_("Dpotab access")
    )
    sbsystab_access = models.CharField(
        max_length=1,
        choices=SBSYSTabConfigChoices.choices,
        default=SBSYSTabConfigChoices.NONE,
        verbose_name=_("SBSYS tab access")
    )
    leadertab_config = models.CharField(
        max_length=3,
        choices=LeaderTabConfigChoices.choices,
        default=LeaderTabConfigChoices.UNITS,
        verbose_name=_("Leader tab configuration")
    )
    leader_snapshot_interval = models.PositiveIntegerField(
        default=24,
        verbose_name=_("Leader statistics snapshot interval"),
        help_text=_(
            "How many hours may pass before the leader statistics snapshot is "
            "regenerated. The leader overview is served from the most recent "
            "snapshot rather than computed live on every page load. Set to 0 to "
            "disable snapshotting and always compute the overview live."
        )
    )

    # Grant prioritization configuration
    prioritize_graphgrant = models.BooleanField(
        default=False, verbose_name=_("Prioritize MSGraph grant"), help_text=_(
            "prioritize a Microsoft Graph Grant over an EWS Service Account for example when using"
            " Exchange online rather than Exchange on-premises"))

    # Support button settings
    show_support_button = models.BooleanField(
        default=False, verbose_name=_("show support button"))
    support_contact_method = models.CharField(
        max_length=2,
        choices=SupportContactChoices.choices,
        default=SupportContactChoices.NONE,
        verbose_name=_("support contact method"),
        blank=False
    )
    support_name = models.CharField(
        max_length=100, default="IT",
        blank=True, verbose_name=_("support name"))
    support_value = models.CharField(
        max_length=1000, default="",
        blank=True, verbose_name=_("support value"))
    dpo_contact_method = models.CharField(
        max_length=2,
        choices=DPOContactChoices.choices,
        default=DPOContactChoices.NONE,
        verbose_name=_("DPO contact method"),
        blank=False
    )
    dpo_name = models.CharField(
        max_length=100, default="",
        blank=True, verbose_name=_("DPO name"))
    dpo_value = models.CharField(
        max_length=100, default="",
        blank=True, verbose_name=_("DPO value"))

    @staticmethod
    def convert_name_to_slug(name: str) -> str:
        """Converts Organization name to slug"""
        encoded_name = replace_nordics(name)
        return slugify(encoded_name, allow_unicode=True)

    @override
    def clean(self):
        # Request hosts are lowercase. Blank is stored as NULL, as unique allows many NULLs
        self.hostname = (self.hostname or "").strip().lower() or None
        errors = {}

        # Validate support contact value based on the type
        if self.support_contact_method == SupportContactChoices.WEBSITE:
            validator = URLValidator()
        elif self.support_contact_method == SupportContactChoices.EMAIL:
            validator = EmailValidator()
        if self.support_contact_method in (
                SupportContactChoices.EMAIL,
                SupportContactChoices.WEBSITE):
            if not self.support_name:
                errors['support_name'] = _("Provide a name of the support contact.")
            try:
                validator(self.support_value)
            except Exception as e:
                errors['support_value'] = e

        if self.dpo_contact_method == DPOContactChoices.SINGLE_DPO:
            if not self.dpo_name:
                errors['dpo_name'] = _("Provide a name of the DPO.")

            try:
                EmailValidator()(self.dpo_value)
            except Exception as e:
                errors['dpo_value'] = e

        if errors:
            raise ValidationError(errors)

        return super().clean()

    @override
    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = self.convert_name_to_slug(self.name)
        self.clean()
        return super().save(*args, **kwargs)

    @property
    def get_next_email_schedule_date(self):
        if not self.email_notification_schedule:
            return None

        if schedule := self.email_notification_schedule.after(
                datetime.datetime.combine(datetime.date.today(), datetime.time()),
                inc=True,
                dtstart=datetime.datetime.combine(self.dtstart, datetime.time())):

            return schedule.date()

    class Meta:
        abstract = True
        verbose_name = _('organization')
        verbose_name_plural = _('organizations')

    def __str__(self):
        return self.name

    def __repr__(self):
        return f"<{self.__class__.__name__}: {self.name} ({self.uuid})>"


class OrganizationSerializer(BaseSerializer):
    # Override to set represent_in_base64=True for serialization.
    email_header_banner = Base64ImageField(required=False,
                                           represent_in_base64=True)
    # Declared to leave out their UniqueValidators: on bulk updates DRF gives it the
    # whole instance list, which it cannot exclude by pk. The database enforces uniqueness.
    hostname = serializers.CharField(
        max_length=253, required=False, allow_null=True)
    slug = serializers.CharField(max_length=256, required=False)

    class Meta:
        fields = [
            'pk',
            'name',
            'slug',
            'hostname',
            'contact_email',
            'contact_phone',
            'email_notification_schedule',
            'leadertab_access',
            'dpotab_access',
            'sbsystab_access',
            'show_support_button',
            'support_contact_method',
            'support_name',
            'support_value',
            'dpo_contact_method',
            'dpo_name',
            'dpo_value',
            'outlook_categorize_email_permission',
            'smb_delete_permission',
            'exchange_delete_permission',
            'exchange_calendar_delete_permission',
            'outlook_delete_email_permission',
            'outlook_delete_calendar_permission',
            'onedrive_delete_permission',
            'gmail_delete_permission',
            'gdrive_delete_permission',
            'email_header_banner',
            'dtstart',
            'retention_policy',
            'retention_days',
            'prioritize_graphgrant',
            'leadertab_config',
            'leader_snapshot_interval']
