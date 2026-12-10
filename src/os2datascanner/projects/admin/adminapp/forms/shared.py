# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

from django import forms
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.contrib.auth.models import User
from django.db.models import Q
from django.db.models.functions import Lower

from os2datascanner.projects.shared.forms import GroupingModelForm
from os2datascanner.projects.admin.organizations.models import Account, Organization
from os2datascanner.projects.admin.organizations.grant_utils import (grant_create_url_map,
                                                                     grant_label_map,
                                                                     grant_permission_map,
                                                                     grant_plural_label_map)
from os2datascanner.projects.admin.utilities import UserWrapper
from os2datascanner.projects.admin.adminapp.models.rules import Rule

from ...organizations.models.aliases import AliasType


def get_possible_contacts(orgs):
    """Returns the users who can be contacts for scanners in the given organizations."""
    return User.objects.filter(
        Q(administrator_for__client__in=orgs.values("client")) |
        Q(groups__permissions__codename="view_client") |
        Q(user_permissions__codename="view_client")
    ).distinct()


class Groups:
    GENERAL_SETTINGS = (
        _("General settings"),
        [
            "name",
            "organization",
            "validation_status"
        ],
    )

    RESULT_SETTINGS = (
        _("Result settings"),
        [
            "keep_false_positives",
            "contacts",
            "only_notify_superadmin",
            "only_notify_remediators",
        ],
    )

    ADVANCED_RESULT_SETTINGS = (
        _("Result settings"),
        [
            "keep_false_positives",
            (
                _("User associations"),
                [
                    "contacts",
                    "remediators",
                    "universal_remediators",
                ],
            ),
            (
                _("Result allocation"),
                [
                    "only_notify_superadmin",
                    "only_notify_remediators",
                ],
            ),
        ],
    )

    SCHEDULED_EXECUTION_SETTINGS = (
        _("Scheduled execution settings"),
        ["schedule"],
    )

    SCOPE_SETTINGS = (
        _("Scan scope"),
        ["scan_scope_mode"],
    )

    FILE_SETTINGS = (
        _("File settings"),
        [
            "do_ocr",
            "max_file_size",
        ],
    )


class Excludes:
    # Model fields no scanner form should show or save:
    BASE = ("pk", "dtstart", "validation_method", "hidden", "columns")

    # For scanners that don't scan accounts. Forms with ScanScopeMixin keep these:
    ORG_UNITS = ("org_units", "scan_entire_org")


class UniversalRemediatorsWidget(forms.Widget):
    """Read-only chips for the universal remediators in the field's queryset, each linking to the
    account."""
    template_name = "components/admin_widgets/universal_remediators.html"

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context["accounts"] = self.choices.queryset
        return context


class PersonSelectMultipleWidget(forms.SelectMultiple):
    """A select2-based dropdown for accounts or users. The chosen ones are shown as chips with a
    person icon, and their full name, if they have one, is shown as tooltip."""

    def __init__(self, attrs=None, choices=()):
        super().__init__({"data-chip-icon": "person", **(attrs or {})}, choices)

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex, attrs)
        person = getattr(value, "instance", None)
        if person and (full_name := person.get_full_name()) and full_name != str(person):
            option["attrs"]["title"] = full_name
        return option


class OrgUnitSelectMultipleWidget(forms.SelectMultiple):
    """A select2-based dropdown for organizational units, whose options carry their parent and
    depth."""

    def __init__(self, *args, **kwargs):
        # Set by ScanScopeMixin: {unit pk: (parent pk, depth)}
        self.tree = {}
        super().__init__(*args, **kwargs)

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex, attrs)
        parent, depth = self.tree.get(str(value), ("", 0))
        option["attrs"]["data-parent"] = parent
        option["attrs"]["data-depth"] = depth
        return option


class GrantSelectWidget(forms.Select):
    """A select2-based dropdown for grants, whose list ends with a "Create new …" action, opening
    the create-grant modal, if the user has the permission to create grants. create_url, can_add,
    and labels are set in the ScannerForm's __init__, since they depend on the selected
    organization and the user."""
    template_name = "components/admin_widgets/grant_select.html"

    class Media:
        js = ["js/forms/grant-select.js"]

    def __init__(self, *args, **kwargs):
        self.create_url = None
        self.can_add = False
        self.grant_label = ""
        self.grant_label_plural = ""
        super().__init__(*args, **kwargs)

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        widget_attrs = context["widget"]["attrs"]
        # The create action depends on the organization, so the whole widget is swapped when the
        # selected organization changes:
        context["oob"] = widget_attrs.pop("hx-swap-oob", None)
        context["create_url"] = self.create_url
        context["can_add"] = self.can_add
        context["grant_label"] = self.grant_label
        context["grant_label_plural"] = self.grant_label_plural
        return context


class ScanMaxFileSizeWidget(forms.NumberInput):
    """Togglable number input widget for file size limits. Submits 0 when unchecked."""
    template_name = "components/admin_widgets/scan_max_file_size.html"

    class Media:
        js = ["js/forms/djangoforms/checkboxes/scanMaxFileSize.js"]

    def __init__(self, *args, **kwargs):
        self.checkbox_label = ""
        super().__init__(*args, **kwargs)

    def get_context(self, name, value, attrs):
        ctx = super().get_context(name, value, attrs)
        toggle = forms.CheckboxInput()
        toggle_checked = bool(value and value not in ("0", 0))
        toggle_id = (attrs.get("id") or name) + "_toggle"
        toggle_ctx = toggle.get_context(name + "_toggle", toggle_checked, {"id": toggle_id})
        ctx["toggle"] = toggle_ctx["widget"]
        ctx["checkbox_label"] = self.checkbox_label
        return ctx


class ScanScopeMixin(forms.Form):
    """
    Opt-in mixin for scanners that support OU scoping.

    Features:
      • Radio-based UI for scope selection
      • Nested rendering of org_units
      • Mapping scan_scope_mode -> scan_entire_org
    """

    class ScanScopeRadioWidget(forms.RadioSelect):
        template_name = "components/admin_widgets/scan_scope_radio.html"

        class Media:
            js = ["js/forms/djangoforms/checkboxes/scanAllUnits.js"]

        def __init__(self, *args, **kwargs):
            # BoundField for org_units is injected by the mixin
            # so the widget template can render it inline.
            self.org_units_bound_field = None
            super().__init__(*args, **kwargs)

        def get_context(self, name, value, attrs):
            ctx = super().get_context(name, value, attrs)
            ctx["org_units"] = self.org_units_bound_field
            return ctx

    scan_scope_mode = forms.ChoiceField(
        label="",  # Group legend is used instead of field label.
        choices=(
            ("all", _("Scan all accounts in organization")),
            ("select", _("Select organizational units to scan")),
        ),
        widget=ScanScopeRadioWidget,
        required=True,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._setup_scan_scope()

    def _setup_scan_scope(self):
        # Bound POST data takes precedence over instance/initial state.
        if self.is_bound:
            mode = self.data.get("scan_scope_mode")
        else:
            # Derive initial mode from legacy scan_entire_org.
            scan_entire = self.initial.get("scan_entire_org")
            if scan_entire is None:
                scan_entire = getattr(self.instance, "scan_entire_org", None)
            mode = "all" if scan_entire else "select"

        self.fields["scan_scope_mode"].initial = mode

        # Hide legacy checkbox — value is controlled via radio UI.
        if "scan_entire_org" in self.fields:
            self.fields["scan_entire_org"].widget = forms.HiddenInput()

        # Inject BoundField so widget template can render org_units inline.
        if "org_units" in self.fields:
            self.fields["org_units"].queryset = self.fields["org_units"].queryset.filter(
                hidden=False)
            self._setup_org_unit_tree(self.fields["org_units"])
            self.fields["scan_scope_mode"].widget.org_units_bound_field = self["org_units"]

    @staticmethod
    def _setup_org_unit_tree(field):
        """Orders the units as a tree and gives the widget each unit's parent and depth."""
        units = list(field.queryset)
        pks = {unit.pk for unit in units}
        children = {}
        for unit in units:
            parent = unit.parent_id if unit.parent_id in pks else None
            children.setdefault(parent, []).append(unit)

        widget = OrgUnitSelectMultipleWidget(attrs=field.widget.attrs)
        ordered = []

        def add(parent, depth):
            for unit in children.get(parent, []):
                ordered.append((unit.pk, str(unit)))
                widget.tree[str(unit.pk)] = (str(parent) if parent else "", depth)
                add(unit.pk, depth + 1)

        add(None, 0)
        field.widget = widget
        field.choices = ordered

    field_order = ["scan_scope_mode", "scan_entire_org"]

    def clean_scan_entire_org(self):
        mode = self.cleaned_data.get("scan_scope_mode")

        if mode:
            return mode == "all"
        return self.cleaned_data.get("scan_entire_org")

    def clean(self):
        cleaned_data = super().clean()
        scan_entire_org = cleaned_data.get("scan_entire_org")
        org_units = cleaned_data.get("org_units")

        if "org_units" in self.fields:
            if not scan_entire_org and not (org_units and org_units.exists()):
                self.add_error(
                    "org_units",
                    _(
                        "Select one or more organizational units, "
                        "or choose to scan the entire organization."
                    )
                )

        return cleaned_data


class ScannerForm(GroupingModelForm):
    remediators = forms.ModelMultipleChoiceField(
                    label=_("Remediators"),
                    queryset=Account.objects.all(),  # Narrowed to the organization in __init__
                    required=False,
                    widget=PersonSelectMultipleWidget(attrs={
                        "hx-swap-oob": "true"
                    }))

    # NOTE: This is display only and not a model field.
    universal_remediators = forms.ModelMultipleChoiceField(
                    label=_("Universal remediators"),
                    help_text=_("Universal remediators are automatically assigned as "
                                "remediators for all scanner jobs in their organization."),
                    queryset=Account.objects.none(),
                    required=False,
                    disabled=True,
                    widget=UniversalRemediatorsWidget)

    contacts = forms.ModelMultipleChoiceField(
                    label=_("Contacts"),
                    queryset=User.objects.all(),
                    required=False,
                    widget=PersonSelectMultipleWidget(attrs={
                        "hx-swap-oob": "true"
                    }))

    organization = forms.ModelChoiceField(
                    label=_("Organization"),
                    queryset=Organization.objects.all(),
                    empty_label=None,
                    widget=forms.Select(attrs={
                        "hx-swap": "none",  # Let the oob manage switching fields!
                        "hx-trigger": "change",
                        "hx-push-url": "true",
                    }))
    # Change validation_status to a RadioSelect

    rule = forms.ModelChoiceField(
                    label=_("Rule"),
                    queryset=Rule.objects.all(),
                    widget=forms.Select(attrs={
                        "hx-swap-oob": "true"
                    }))

    max_file_size = forms.IntegerField(
        label=_("Set a max size for files (MB)"),
        help_text=_("Set a size limit for files that the scanner will process (in megabytes). "
                    "(Only works for files where size is available.)"),
        required=False,
        min_value=0,
        widget=ScanMaxFileSizeWidget(
            attrs={
                "placeholder": _("E.g. 10")}),
             )

    def __init__(self, *args, **kwargs):
        self.user = kwargs.pop("user")
        self.org = kwargs.pop("org")
        self.this_url = kwargs.pop("this_url")
        super().__init__(*args, **kwargs)

        for field in self.fields.values():
            if isinstance(field.widget, ScanMaxFileSizeWidget):
                field.widget.checkbox_label = str(field.label)
                field.label = ""

        # Make sure changes to the organization field calls the correct view
        self.fields["organization"].widget.attrs["hx-get"] = self.this_url

        # Only allow the user to choose between organizations they have access to.
        user = UserWrapper(self.user)
        self.fields["organization"].queryset = self.fields["organization"].queryset.filter(
            user.make_org_Q("uuid")
        ).order_by("name")
        self.fields["organization"].initial = self.org.uuid

        # Restrict org-specific fields to the selected org (if present)
        for name in ("grant", "org_units"):
            if name not in self.fields:
                continue
            field = self.fields[name]
            field.queryset = field.queryset.filter(organization=self.org)
            field.widget.attrs["hx-swap-oob"] = "true"

        # Grant dropdowns: only the organization's grants, and a way to create new ones there:
        for name, field in self.fields.items():
            if isinstance(field.widget, GrantSelectWidget):
                field.queryset = field.queryset.filter(organization=self.org)
                # Sorted by name, after an empty option for select2's placeholder:
                field.choices = [("", ""), *sorted(
                    ((grant.pk, str(grant)) for grant in field.queryset),
                    key=lambda choice: choice[1].casefold())]
                field.widget.attrs["hx-swap-oob"] = "true"
                field.widget.create_url = reverse(grant_create_url_map(name),
                                                  kwargs={"org": self.org.pk})
                field.widget.can_add = self.user.has_perm(
                    f"grants.add_{grant_permission_map(name)}")
                field.widget.grant_label = grant_label_map(name)
                field.widget.grant_label_plural = grant_plural_label_map(name)

        # Only allow the user to choose between remediators related to the organization.
        # Exclude accounts which are already designated universal remediators.
        self.fields["remediators"].queryset = self.fields["remediators"].queryset.filter(
            organization=self.org).exclude(
                aliases___alias_type=AliasType.REMEDIATOR.value, aliases___value=0
        ).order_by(Lower("username"))

        self.fields["universal_remediators"].queryset = Account.objects.filter(
            organization=self.org,
            aliases___alias_type=AliasType.REMEDIATOR,
            aliases___value=0,
        ).select_related("organization")

        self.fields["contacts"].queryset = get_possible_contacts(
            Organization.objects.filter(pk=self.org.pk)).order_by(Lower("username"))

        # Only allow the user to choose between rules related to the organization
        self.fields["rule"].queryset = self.fields["rule"].queryset.filter(
            # Rules belonging to the organization ...
            Q(organization_id=self.org.uuid) |
            # ... or system rules applied to the organization
            Q(organization=None, organizations__uuid=self.org.uuid)
        )

        # Only allow the user to change the validation_status field with the correct permission
        if not self.user.has_perm("os2datascanner.can_validate"):
            self.fields["validation_status"].disabled = True
            self.fields["validation_status"].required = False
