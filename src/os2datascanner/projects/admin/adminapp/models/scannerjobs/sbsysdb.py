# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

from typing import override

from django.db import models
from django.utils.translation import gettext_lazy as _, pgettext_lazy
from django.conf import settings
import structlog

from os2datascanner.utils.ref import Counter
from os2datascanner.engine2.model._staging import sbsysdb, sbsysdb_rule
from os2datascanner.engine2.rules.rule import Rule
from os2datascanner.engine2.rules.logical import AndRule
from os2datascanner.engine2.pipeline import messages
from os2datascanner.projects.grants.models import SMBGrant

from ....organizations.models.aliases import AliasType
from .scanner import Scanner


logger = structlog.get_logger("adminapp")


class SBSYSDBScanner(Scanner):
    SUPPORTED_ALIASES = [
            (value, label)
            for value, label in AliasType.choices
            if value in (AliasType.USER_PRINCIPAL_NAME.value,
                         AliasType.LOGON.value,
                         AliasType.SID.value,)]

    _supports_account_annotations = True  # sort of :D

    @classmethod
    def get_type(cls):
        return "sbsys"

    @staticmethod
    def enabled():
        return settings.ENABLE_SBSYSSCAN

    db_server = models.CharField(
            max_length=None,
            blank=False,
            verbose_name=_("SBSYS database server"),
            help_text=_(
                    "The network name of the SQL Server instance used by your"
                    " SBSYS installation."))
    db_port = models.IntegerField(
            verbose_name=_("SBSYS database service port"),
            default=1433,
            help_text=_(
                    "The port on which to connect to the SQL Server"
                    " instance."))
    db_name = models.CharField(
            max_length=None,
            blank=False,
            default="SbSysNetDrift",
            verbose_name=_("SBSYS database name"),
            help_text=_(
                    "The name of the SBSYS database."))

    weblink = models.CharField(
            max_length=None,
            blank=True,
            verbose_name=_("SBSYS A-sag link"),
            help_text=_(
                    "The base URL of the SBSYS A-sag instance for your SBSYS"
                    " installation, used to build web links to SBSYS cases."))

    grant = models.ForeignKey(
            SMBGrant, null=True,
            on_delete=models.SET_NULL,
            verbose_name=_("Service account"),
            help_text=_(
                    "A service account with access to the SQL Server"
                    " instance."))

    owner_field = models.CharField(
            max_length=None,
            blank=False,
            choices=SUPPORTED_ALIASES,
            default=AliasType.USER_PRINCIPAL_NAME.value,
            verbose_name=_("Ownership field"),
            help_text=_(
                    "The database field to use to associate SBSYS cases"
                    " with imported users."))

    @property
    def owner_tuple(self) -> tuple[str, AliasType]:
        """Returns a tuple containing the name of the database field to be used
        to identify a user, and the corresponding OSdatascanner AliasType whose
        values might appear in that field. (Used by _yield_sources to build the
        filter rule.)"""
        match self.owner_field:
            case AliasType.USER_PRINCIPAL_NAME.value:
                return ("Behandler.UserPrincipalName", AliasType.USER_PRINCIPAL_NAME)
            case AliasType.SID.value:
                return ("Behandler.ObjectSid", AliasType.SID)
            case AliasType.LOGON.value:
                return ("Behandler.LogonID", AliasType.LOGON)
            case _:
                raise ValueError

    @override
    def generate_sources(self):
        if not self.grant:
            raise ValueError

        yield sbsysdb.SBSYSDBSource(
                self.db_server, self.db_port, self.db_name,
                self.grant.traditional_name, self.grant.password,
                reflect_tables=None,  # trust the defaults
                base_weblink=self.weblink or None,
                owner_field=self.owner_field)

    object_name = pgettext_lazy("unit of scan", "case")
    object_name_plural = pgettext_lazy("unit of scan", "cases")

    def _caseworker_rule(self) -> Rule | None:
        """Returns the rule that limits a scoped scanner to cases whose
        caseworker it covers (an empty one if it covers nobody), or None if it
        scans the whole organisation."""
        # Building a rule with tens of thousands of accounts /does/ work
        # correctly, remarkably, but it's unnecessary for the whole organisation
        # -- and it stops us from scanning SBSYS users without an Account
        if self.scan_entire_org:
            return None

        field_name, alias_type = self.owner_tuple
        id_set = set()
        for acc in self.compute_covered_accounts():
            acc_ids = {
                    a._value
                    for a in acc.aliases.filter(_alias_type=alias_type)}
            logger.debug(
                    "computed ID set for account",
                    scanner=self, account=acc, acc_ids=acc_ids)
            id_set |= acc_ids
        return sbsysdb_rule.SBSYSDBRule(
                field_name, "iin", list(id_set), synthetic=True)

    def _yield_sources(
            self, spec_template: messages.ScanSpecMessage, force: bool,
            source_counter: Counter | None = None):
        # Normally this method yields one ScanSpecMessage for each
        # CoveredAccount, but that's not how SBSYS scans work. Instead, we
        # yield a single scan spec with a tweaked Rule that filters out
        # everything not associated with a CoveredAccount
        source, = self.generate_sources()

        match self._caseworker_rule():
            case None:
                rule = spec_template.rule
            case sbsysdb_rule.SBSYSDBRule(_, _, []):
                # No account identifiers to scan, so don't emit a Source at
                # all. Failing early is better than submitting a broken scan
                logger.error(
                        "final ID set is empty, not creating a Source",
                        scanner=self)
                return
            case caseworkers:
                rule = AndRule.make(caseworkers, spec_template.rule)

        Counter.try_incr(source_counter)
        yield messages.replace(spec_template, source=source, rule=rule)

    @override
    def _yield_checkups(self, *args, **kwargs):
        # Checkups cover the same caseworkers as exploration, so a case handed
        # to someone out of scope comes back unreturned and resolves
        caseworkers = self._caseworker_rule()
        for message in super()._yield_checkups(*args, **kwargs):
            match message:
                case messages.ScanSpecMessage() if caseworkers is not None:
                    # Appended, so a LastModifiedRule stays the first fragment
                    # and an unchanged case is still recognised as one
                    yield messages.replace(
                            message, rule=AndRule.make(message.rule, caseworkers))
                case _:
                    yield message

    @override
    def _make_checkup_source(self, handles):
        # A Case can't be scanned without the database row that exploration
        # attaches to it, so have the explorer get all their rows
        source, = self.generate_sources()
        return sbsysdb.SBSYSDBCheckupSource(source, handles)

    class Meta:
        verbose_name = _("SBSYS scanner")
        verbose_name_plural = _("SBSYS scanners")
