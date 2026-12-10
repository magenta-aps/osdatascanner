# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

from django import forms
from django.conf import settings
from django.db import models
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from django.utils.translation import gettext_lazy as _
from rest_framework import serializers

from os2datascanner.core_organizational_structure.models import \
    OrganizationSerializer as Core_OrganizationSerializer
from .broadcasted_mixin import Broadcasted, get_broadcastable_dict
from ..broadcast_bulk_events import BulkUpdateEvent
from ..publish import publish_events
from os2datascanner.projects.admin.import_services.models.realm import KeycloakClient, Realm
from os2datascanner.projects.admin.adminapp.models.rules import Rule


from os2datascanner.core_organizational_structure.models import Organization as Core_Organization


class HourField(models.TimeField):
    """ Allow the user to pick time of day in the format HH:MM. """

    def formfield(self, **kwargs):
        kwargs['widget'] = forms.TimeInput(format='%H:%M', attrs={'type': 'time', 'step': '3600'})
        return super().formfield(**kwargs)


@Broadcasted.register
class Organization(Core_Organization):
    """ Core logic lives in the core_organizational_structure app.
        Additional specific logic can be implemented here. """

    client = models.ForeignKey(
        'core.Client',
        on_delete=models.CASCADE,
        related_name='organizations',
        verbose_name=_('client'),
    )
    system_rules = models.ManyToManyField(
        Rule,
        related_name='organizations',
        verbose_name=_('system rules'),
    )
    synchronization_time = HourField(
        default="17:00",
        verbose_name=_('synchronization time'),
    )

    @property
    def scanners_running(self) -> bool:
        from os2datascanner.projects.admin.adminapp.models.scannerjobs.scanner import ScanStatus
        org_scanners = self.scannerjobs.all()
        scanners_running = ScanStatus.objects.exclude(
                ScanStatus._completed_or_cancelled_Q).filter(
                    scanner_id__in=org_scanners)
        return scanners_running.exists()


class OrganizationSerializer(Core_OrganizationSerializer):
    realm_id = serializers.CharField(source="realm.realm_id", read_only=True, default=None)
    sso_enabled = serializers.SerializerMethodField()

    def get_sso_enabled(self, organization) -> bool:
        """Returns whether the report module can log in through @organization's realm,
        which requires the realm to have the report client."""
        realm = getattr(organization, "realm", None)
        return bool(realm and realm.clients.filter(client_id=settings.OIDC_RP_CLIENT_ID).exists())

    class Meta(Core_OrganizationSerializer.Meta):
        model = Organization
        fields = Core_OrganizationSerializer.Meta.fields + ['realm_id', 'sso_enabled']


Organization.serializer_class = OrganizationSerializer


@receiver(post_save, sender=Realm)
@receiver(post_delete, sender=Realm)
@receiver(post_save, sender=KeycloakClient)
@receiver(post_delete, sender=KeycloakClient)
def broadcast_realm(sender, instance, **kwargs):
    """Sends the Organization of a changed Realm or KeycloakClient to the report
    module, as its serialised realm_id and sso_enabled depend on them. Other Organization
    changes are broadcast through Broadcasted."""
    realm = instance if isinstance(instance, Realm) else instance.realm
    organization = Organization.objects.get(pk=realm.organization_id)
    publish_events([BulkUpdateEvent(get_broadcastable_dict(Organization, organization))])
