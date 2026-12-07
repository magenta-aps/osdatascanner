# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

from typing import Any, Dict, override
from django.contrib.auth.models import User
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.urls import reverse_lazy
from django.utils.translation import gettext_lazy as _
from os2datascanner.projects.admin.adminapp.views.views import (
    RestrictedDeleteView,
    RestrictedDetailView,
    RestrictedCreateView,
    RestrictedListView,
    RestrictedUpdateView)
from django.core.exceptions import PermissionDenied

from os2datascanner.projects.grants.models import GraphGrant, EWSGrant

from os2datascanner.projects.admin.core.models import Client, ImportSource, Administrator
from os2datascanner.core_organizational_structure.models.organization import (
    OutlookCategorizeChoices)
from ..models.organization import Organization

from django.conf import settings

import structlog

logger = structlog.get_logger("admin_organizations")


class OrganizationListView(RestrictedListView):
    model = Client
    paginate_by = 10
    context_object_name = 'client_list'
    template_name = "organizations/org_list.html"

    # filter list based on user
    def get_queryset(self):
        user = self.request.user
        queryset = Client.objects.none()
        if user.has_perm('core.view_client'):
            queryset = Client.objects.all()
        elif hasattr(user, 'administrator_for'):
            client_id = user.administrator_for.client_id
            queryset = Client.objects.filter(pk=client_id)
        return queryset.prefetch_related('organizations')

    def get_context_data(self, **kwargs):
        context = super().get_context_data()
        context['IMPORT_SOURCE'] = ImportSource
        return context

    @override
    def get_template_names(self):
        """Method inherited from way up the chain, from Django TemplateResponseMixin -
        decides which template to use, the HTMX request here being a press on the sync button.
        """
        is_htmx = self.request.headers.get('HX-Request') == "true"
        return 'organizations/org_table.html' if is_htmx else "organizations/org_list.html"


class AddOrganizationView(PermissionRequiredMixin, RestrictedCreateView):
    model = Organization
    permission_required = 'organizations.add_organization'
    template_name = 'organizations/org_add.html'
    success_url = reverse_lazy('organization-list')
    fields = ['name', 'contact_email', 'contact_phone',
              'email_header_banner', 'email_notification_schedule']

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        form.required_css_class = 'required-form'
        # form.error_css_class = # TODO: add if relevant?
        return form

    def form_valid(self, form):
        client_id = self.kwargs['client_id']
        form.instance.client = Client.objects.get(pk=client_id)
        if Organization.objects.filter(
                slug=Organization.convert_name_to_slug(form.instance.name)).exists():
            form.add_error('name', _('That name is already taken.'))
            return self.form_invalid(form)
        else:
            return super().form_valid(form)

    def get_queryset(self):
        return super().get_queryset(org_path="uuid")

    def dispatch(self, request, *args, **kwargs):
        if request.user.has_perm('core.view_client') or \
                Administrator.objects.filter(user=request.user, client_id=self.kwargs['client_id']
                                             ).exists():
            return super().dispatch(request, *args, **kwargs)
        else:
            raise PermissionDenied


class UpdateOrganizationView(PermissionRequiredMixin, RestrictedUpdateView):
    model = Organization
    permission_required = 'organizations.change_organization'
    template_name = 'organizations/org_update.html'
    success_url = reverse_lazy('organization-list')
    fields = [
        'name',
        'contact_email',
        'contact_phone',
        'leadertab_access',
        'dpotab_access',
        'sbsystab_access',
        'prioritize_graphgrant',
        'show_support_button',
        'support_contact_method',
        'support_name',
        'support_value',
        'dpo_contact_method',
        'dpo_name',
        'dpo_value',
        'outlook_categorize_email_permission',
        'outlook_delete_email_permission',
        'outlook_delete_calendar_permission',
        'onedrive_delete_permission',
        'smb_delete_permission',
        'exchange_delete_permission',
        'exchange_calendar_delete_permission',
        'gmail_delete_permission',
        'gdrive_delete_permission',
        'email_header_banner',
        'email_notification_schedule',
        'synchronization_time',
        'retention_policy',
        'retention_days',
        'leadertab_config',
        'leader_snapshot_interval']

    def get_form(self, form_class=None):
        form = super().get_form(form_class)

        organization = self.object

        has_graphgrant = GraphGrant.objects.filter(organization=organization).exists()
        has_ewsgrant = EWSGrant.objects.filter(organization=organization).exists()

        # Only show prioritize_graphgrant field if both EWS- and Graph grants are present
        if not (has_ewsgrant and has_graphgrant):
            form.fields.pop('prioritize_graphgrant', None)

        if not settings.ENABLE_SBSYSSCAN:
            form.fields.pop('sbsystab_access', None)

        if not settings.ENABLE_FILESCAN:
            form.fields.pop('smb_delete_permission', None)

        if not settings.ENABLE_EXCHANGESCAN:
            form.fields.pop('exchange_delete_permission', None)

        if not settings.ENABLE_EXCHANGECALENDARSCAN:
            form.fields.pop('exchange_calendar_delete_permission', None)

        if not settings.ENABLE_MSGRAPH_MAILSCAN:
            form.fields.pop('outlook_delete_email_permission', None)
            form.fields.pop('outlook_categorize_email_permission', None)

        if not settings.ENABLE_MSGRAPH_CALENDARSCAN:
            form.fields.pop('outlook_delete_calendar_permission', None)

        if not settings.ENABLE_MSGRAPH_FILESCAN:
            form.fields.pop('onedrive_delete_permission', None)

        if not settings.ENABLE_GMAILSCAN:
            form.fields.pop('gmail_delete_permission', None)

        if not settings.ENABLE_GOOGLEDRIVESCAN:
            form.fields.pop('gdrive_delete_permission', None)

        form.required_css_class = 'required-form'
        # TODO: Overhaul styling of form: Dropdowns & Helptext
        # form.error_css_class = # TODO: add if relevant?
        return form

    def form_valid(self, form):
        slug = self.kwargs['slug']
        if Organization.objects.filter(
            slug=Organization.convert_name_to_slug(form.instance.name)).exclude(
                slug=slug).exists():
            form.add_error('name', _('That name is already taken.'))

        # Categorization relies on the report module having a GraphGrant for the
        # organization. Enabling it before that grant is synchronized could crash
        # the report event_collector.
        categorize = form.cleaned_data.get('outlook_categorize_email_permission')
        if (categorize and categorize != OutlookCategorizeChoices.NONE
                and not self._has_synced_graphgrant(form.instance)):
            form.add_error(
                'outlook_categorize_email_permission',
                _('Outlook categorization requires a Microsoft Graph grant that is '
                  'synchronized to the report module.'))

        if form.errors:
            return self.form_invalid(form)

        return super().form_valid(form)

    @staticmethod
    def _has_synced_graphgrant(organization) -> bool:
        return GraphGrant.objects.filter(
            organization=organization, grant_extra__should_broadcast=True).exists()

    def get_queryset(self):
        return super().get_queryset(org_path="uuid")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        form = context["form"]
        context["show_delete_fields"] = any([field_name in form.fields.keys() for field_name in [
            "smb_delete_permission",
            "exchange_delete_permission",
            "exchange_calendar_delete_permission",
            "outlook_delete_email_permission",
            "outlook_delete_calendar_permission",
            "onedrive_delete_permission",
            "gmail_delete_permission",
            "gdrive_delete_permission"
            ]])
        return context


class DeleteOrganizationView(PermissionRequiredMixin, RestrictedDeleteView):
    """Delete an organization view."""
    model = Organization
    permission_required = 'organizations.delete_organization'
    success_url = '/organizations/'

    def post(self, request, *args, **kwargs):
        username = request.user.username
        if not User.objects.get(username=username).has_perm("organizations.delete_organization"):
            # Imposter! Keep out!.
            raise PermissionDenied

        # User is OK. Proceed.
        return super().post(request, *args, **kwargs)

    def get_queryset(self):
        return super().get_queryset(org_path="uuid")


class OrganizationDeletionBlocked(RestrictedDetailView):
    """Prompt when user is trying to delete organization with running scannerjob"""
    model = Organization
    fields = []
    template_name = "organizations/org_delete_blocked.html"

    def get_context_data(self, **kwargs: Any) -> Dict[str, Any]:
        return super().get_context_data(**kwargs)
