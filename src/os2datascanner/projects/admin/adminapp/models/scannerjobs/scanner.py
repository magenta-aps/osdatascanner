# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

"""Contains Django model for the scanner types."""

import os
import itertools
from typing import Iterator
import datetime
from dateutil.tz import gettz
import structlog
from rest_framework import serializers
from rest_framework.fields import UUIDField

from django.db import models
from django.db.models import Q
from django.core.validators import validate_comma_separated_integer_list
from django.utils.translation import gettext_lazy as _, pgettext_lazy
from django.urls import reverse_lazy
from django.conf import settings
from django.contrib.auth.models import User

from model_utils.managers import InheritanceManager, InheritanceQuerySet
from recurrence.fields import RecurrenceField

from os2datascanner.utils.ref import Counter
from os2datascanner.utils.system_utilities import time_now
from os2datascanner.engine2.model.core import Handle, Source
from os2datascanner.engine2.rules.meta import HasConversionRule, SizeRule
from os2datascanner.engine2.rules.logical import OrRule, AndRule, AllRule, make_if
from os2datascanner.engine2.rules.dimensions import DimensionsRule
from os2datascanner.engine2.rules.last_modified import LastModifiedRule
import os2datascanner.engine2.pipeline.messages as messages
from os2datascanner.engine2.pipeline.utilities.pika import PikaPipelineThread
from os2datascanner.engine2.conversions.types import OutputType
from os2datascanner.projects.admin.adminapp.utils import CleanProblemMessage
from os2datascanner.projects.admin.organizations.models.broadcasted_mixin import Broadcasted
from os2datascanner.projects.admin.organizations.models.organization import Organization

from ..rules import Rule
from .scanner_helpers import (  # noqa (interface backwards compatibility)
        ScanStatus, CoveredAccount, ScheduledCheckup, ScanStatusSnapshot,
        notify_new_conversion_queue)

logger = structlog.get_logger("adminapp")

# Checkups are only bounded by how many matches and problems past scans left,
# so batch them to spare both RabbitMQ and the data source.
# 2000 is honestly a guess, but a conservative one.
CHECKUP_BATCH_SIZE = 2000

base_dir = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.realpath(__file__))))


class ScannerQuerySet(InheritanceQuerySet):
    def delete(self):
        scanners = list(self.values_list("pk", flat=True))
        CleanProblemMessage.send(scanners, publisher="Scanner.objects.delete()")
        logger.info('CleanProblemMessage published to the events_queue with '
                    f'the list of scanners: {scanners}')
        return super().delete()


class ScannerManager(InheritanceManager):

    def __init__(self, *args, default_filters: dict[str, object] | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.default_filters = default_filters

    def get_queryset(self):
        return ScannerQuerySet(self.model, using=self._db, hints=self._hints
                               ).filter(**(self.default_filters or {}))

    def unfiltered(self):
        return ScannerQuerySet(self.model, using=self._db, hints=self._hints)


@Broadcasted.register
class Scanner(models.Model):

    """A scanner, i.e. a template for actual scanning jobs."""
    objects = ScannerManager(default_filters={"hidden": False})

    linkable = False

    object_name = pgettext_lazy("unit of scan", "object")
    object_name_plural = pgettext_lazy("unit of scan", "objects")

    name = models.CharField(
        max_length=256,
        unique=True,
        null=False,
        db_index=True,
        verbose_name=_('name')
    )

    organization = models.ForeignKey(
        'organizations.Organization',
        on_delete=models.CASCADE,
        related_name='scannerjobs',
        verbose_name=_('organization'),
        default=None,
        null=True,
    )

    contacts = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        related_name='contact_for',
        verbose_name=_('contacts'),
        blank=True,
        help_text=_("The users who should be notified on completed scans.")
    )

    org_units = models.ManyToManyField(
        "organizations.OrganizationalUnit",
        related_name="scanners",
        blank=True,
        verbose_name=_("organizational unit"),
    )

    scan_entire_org = models.BooleanField(
        verbose_name=_("scan all accounts in organization"),
        default=False,
    )

    schedule = RecurrenceField(
        max_length=1024,
        null=True,
        blank=True,
        include_dtstart=False,
        verbose_name=_('planned execution')
    )

    hidden = models.BooleanField(
        verbose_name=_("hidden"),
        default=False,
        blank=True
    )

    dtstart = models.DateField(
        default=datetime.date.today,
        verbose_name=_('schedule start time')
    )

    do_ocr = models.BooleanField(
        default=False,
        verbose_name=_('scan images')
    )

    do_last_modified_check = models.BooleanField(
        default=True,
        verbose_name=_('check date of last modification'),
    )

    only_notify_superadmin = models.BooleanField(
        default=False,
        verbose_name=_('only notify superadmin'),
        help_text=_('Results found by this scanner go to users with permission to view the '
                    '"Withheld" tab in the Report Module, '
                    'who can then delegate them to their owners.')
    )

    only_notify_remediators = models.BooleanField(
        default=False,
        verbose_name=_('only notify remediators'),
        help_text=_("Results found by this scanner only go to users with the scanner's remediator "
                    "role, and to universal remediators")
    )

    keep_false_positives = models.BooleanField(
        default=True,
        verbose_name=_('keep false positives'),
        help_text=_('Retain false positives in the report module, regardless '
                    'of the current state of the matched sources.')
    )

    max_file_size = models.PositiveIntegerField(
        blank=True,
        null=True,
        default=0,
        verbose_name=_('maximum file size (MB)'),
        help_text=_('The maximum size of files to scan, in megabytes. '
                    'Set to 0 for no limit. '
                    '(Only works for files where size is available.)')
    )

    columns = models.CharField(validators=[validate_comma_separated_integer_list],
                               max_length=128,
                               null=True,
                               blank=True
                               )

    rule = models.ForeignKey(Rule,
                             verbose_name=_('rule'),
                             related_name='scanners',
                             on_delete=models.PROTECT)

    VALID = 1
    INVALID = 0

    validation_choices = (
        (INVALID, _('Unverified')),
        (VALID, _('Verified')),
    )

    validation_status = models.IntegerField(choices=validation_choices,
                                            default=INVALID,
                                            verbose_name=_('validation status'))

    supports_rule_preexec = False

    def as_subclass(self) -> 'Scanner':
        """Converts this generic Scanner object to a concrete subclass.
        (This is necessary to access properties overridden in subclasses, like
        object_name and object_name_plural.)"""
        # If you already possess a valid reference to a Scanner, then you
        # should be able to get a reference to a FileScanner (or whatever)
        # regardless of whether or not it's been marked as hidden
        return Scanner.objects.unfiltered().select_subclasses().get(pk=self.pk)

    def verify(self) -> bool:
        """Method documentation"""
        raise NotImplementedError("Scanner.verify")

    def hide(self, hidden_by: User | None = None):
        self.hidden = True
        # Cancel running scan
        last_scan = self.statuses.last()
        if last_scan and last_scan.is_running:
            last_scan.cancel(cancelled_by=hidden_by)
        self.save()

    def unhide(self):
        self.hidden = False
        self.save()

    @property
    def schedule_date(self) -> datetime.date | None:
        """Returns the date for the next scheduled execution of this scanner,
        if there is one."""
        if not self.schedule:
            return None

        if schedule := self.schedule.after(
                datetime.datetime.combine(datetime.date.today(), datetime.time()),
                inc=True,
                dtstart=datetime.datetime.combine(self.dtstart, datetime.time())):

            return schedule.date()

    # First possible start time
    FIRST_START_TIME = datetime.time(hour=19, minute=0)
    # Amount of quarter-hours that can be added to the start time
    STARTTIME_QUARTERS = 5 * 4

    @property
    def schedule_datetime(self) -> datetime.datetime | None:
        """Returns the timestamp for the next scheduled execution of this
        scanner, if there is one.

        The current implementation of this method always returns a time between
        7pm and midnight; this time is not configurable, but is derived from
        the primary key of the scanner in an attempt to spread executions
        out."""
        if (schedule_date := self.schedule_date) is not None:
            added_minutes = 15 * (self.pk % self.STARTTIME_QUARTERS)
            return (datetime.datetime.combine(schedule_date,
                                              self.FIRST_START_TIME,
                                              tzinfo=gettz())
                    + datetime.timedelta(minutes=added_minutes))

    # Run error messages
    HAS_NO_RULES = (
        _("The scanner job could not be started because it has no assigned rules.")
    )
    NOT_VALIDATED = (
        _("The scanner job could not be started because it is not validated.")
    )
    ALREADY_RUNNING = (
        _("The scanner job could not be started because it is already running.")
    )

    def __str__(self):
        """Return the name of the scanner."""
        return self.name

    def local_or_rules(self) -> list:
        """Returns a list of OR rules specific for the scanner model
        """
        return []

    def local_and_rules(self) -> list:
        """Returns a list of AND rules specific for the scanner model
        """
        return []

    def local_all_rules(self) -> list:
        """Returns a list of ALL rules specific for the scanner model
        """
        return []

    def _construct_scan_tag(self, user=None):
        """Builds a scan tag fragment that describes a scan (started now) under
        this scanner."""
        return messages.ScanTagFragment(
                time=time_now(),
                user=user.username if user else None,
                scanner=messages.ScannerFragment(
                        pk=self.pk,
                        name=self.name,
                        test=self.only_notify_superadmin,
                        keep_fp=self.keep_false_positives,
                        only_notify_remediators=self.only_notify_remediators),
                organisation=messages.OrganisationFragment(
                        name=self.organization.name,
                        uuid=self.organization.uuid))

    def _construct_configuration(self):
        """Builds a configuration dictionary based on the parameters of this
        scanner."""
        return {} if self.do_ocr else {"skip_mime_types": ["image/*"]}

    def _construct_rule(self, force: bool) -> Rule:
        """Builds an object that represents the rules configured for this
        scanner."""
        configured_rule = self.rule.make_engine2_rule()

        prerules = []
        if not force and self.do_last_modified_check:
            if self._supports_account_annotations:
                # _yield_sources will add a per-Source LastModifiedRule, so we
                # don't need to do anything here
                pass
            else:
                # Create a single LastModifiedRule for the whole scan
                last = self.get_last_successful_run_at()
                if last:
                    prerules.append(LastModifiedRule(last))

        # Rules that inspect converted content.
        content_rules = AllRule.make(*self.local_all_rules(), configured_rule)

        if self.do_ocr and any(
                r.operates_on == OutputType.Text
                for r in content_rules.flatten()):
            # If we're doing OCR (and we have a rule that actually /requires/
            # text), then filter out any images smaller than 128x32 (or 32x128)
            cr = make_if(
                    HasConversionRule(OutputType.ImageDimensions),
                    DimensionsRule(
                            width_range=range(32, 16385),
                            height_range=range(32, 16385),
                            min_dim=128),
                    True)
            content_rules = AndRule.make(cr, content_rules)

        # append any model-specific rules. Order matters!
        # AllRule will evaluate all rules, no matter the outcome of current rule
        # AndRule will only evaluate next rule, if current rule have match
        # OrRule will stop evaluating as soon as one rule have match
        rule = OrRule.make(*self.local_or_rules(), content_rules)
        rule = AndRule.make(*self.local_and_rules(), rule)

        # prerules includes: LastModifiedRule
        return AndRule.make(*prerules, rule)

    def _construct_filter_rule(self) -> Rule:
        if self.max_file_size:
            return SizeRule(self.max_file_size * 1024 * 1024)
        else:
            return None

    def _construct_scan_spec_template(self, user, force: bool) -> (
            messages.ScanSpecMessage):
        """Builds a scan specification template for this scanner. This template
        has no associated Source, so make sure you put one in with
        dataclasses.replace or messages.deep_replace before trying to scan with
        it."""

        # Determine if we're running full or delta scan & set explorer queue accordingly
        is_true_delta_scan = (self.statuses.exists()
                              and self.do_last_modified_check) and not force
        explorer_queue = (self.organization.client.explorer_delta_queue if is_true_delta_scan
                          else self.organization.client.explorer_full_queue)

        rule = self._construct_rule(force)
        filter_rule = self._construct_filter_rule()
        scan_tag = self._construct_scan_tag(user)
        configuration = self._construct_configuration()

        # Each scan gets a dedicated conversion queue named after the scanner PK
        # and the scan start time. This allows instant cancellation via queue deletion.
        safe_time = scan_tag.time.strftime("%Y%m%dT%H%M%S")
        conversion_queue = f"osds_conversions.{self.pk}_{safe_time}"

        return messages.ScanSpecMessage(
                scan_tag=scan_tag, rule=rule, configuration=configuration,
                filter_rule=filter_rule, source=None, progress=None,
                conversion_queue=conversion_queue,
                explorer_queue=explorer_queue)

    @property
    def _supports_account_annotations(self) -> bool:
        return hasattr(self, "generate_sources_with_accounts")

    def _account_cutoff_rule(self, account, rule):
        """Adds a LastModifiedRule to rule based on the given Account's own
        last successful CoveredAccount for this Scanner, if any."""
        try:
            cva = CoveredAccount.objects.filter(
                    account=account, scanner=self,
                    status_is_error=False).latest()
            # OK, this Account has been covered by this Scanner before,
            # so make a custom LastModifiedRule for them
            logger.info(
                    f"{self}: account {account} last scanned at"
                    f" {cva.scan_status.start_time}")
            return AndRule.make(LastModifiedRule(cva.scan_status.start_time), rule)
        except CoveredAccount.DoesNotExist:
            # This Account is new to this Scanner, so do nothing -- the
            # default rule is fine
            logger.info(f"{self}: account {account} not previously scanned")
            return rule

    def _yield_sources(
            self, spec_template: messages.ScanSpecMessage, force: bool,
            source_counter: Counter | None = None):
        """Yields scan specifications, based on the provided scan
        specification template, for every Source covered by this scanner."""
        if self._supports_account_annotations:
            # CoveredAccount-aware scanner! account_uuid is tagged on every
            # scan spec regardless of do_last_modified_check/force, so an
            # exploration failure can always be traced back to its account -
            # even on a full scan, which has no cutoff to protect but can
            # still fail one account's Source without failing the others.
            # TODO: If an account has more than one Alias, we'll try to scan both.
            # This is an issue when it comes to service accounts/shared mailboxes.
            for account, source in self.generate_sources_with_accounts():
                rule = spec_template.rule
                # Some account-aware scanners yield sources with no owning
                # Account at all (e.g. MSGraphFileScanner's SharePoint site
                # drives) - there's nothing to track a per-account cutoff or
                # error against for those.
                if account is not None and self.do_last_modified_check and not force:
                    rule = self._account_cutoff_rule(account, rule)
                Counter.try_incr(source_counter)
                yield messages.replace(
                        spec_template, source=source, rule=rule,
                        account_uuid=str(account.uuid) if account else None)
        else:
            # The scanner isn't CoveredAccount-aware, or we're running without
            # the Last-Modified check. In either case, we just put Sources into
            # the queue without fiddling around with the rule
            for source in self.generate_sources():
                Counter.try_incr(source_counter)
                yield messages.replace(spec_template, source=source)

    @classmethod
    def _make_remap_dict(cls, source_iterator):
        uncensor_map = {}
        for source in source_iterator:
            censored = source.censor()
            match (censored, uncensor_map.get(source)):
                case (s, None):
                    # Our map doesn't know about this Source yet, so put it in
                    # there
                    uncensor_map[censored] = source
                case (s, t) if s == t:
                    # We've ended up with two references to the same Source
                    # (presumably through two different Accounts?), but that's
                    # harmless in this context
                    pass
                case (s, t):
                    # Something weird has happened
                    raise ValueError(
                            "Conflicting censored representations for "
                            f"{source}: {s.crunch()} / {t.crunch()}")

        return uncensor_map

    @classmethod
    def _uncensor_handle(cls, remap_dict, handle):
        for h in handle.walk_up():
            if h.source in remap_dict:
                break
        else:
            return (False, handle)

        return (True, handle.remap(remap_dict))

    def _make_checkup_source(self, handles: list[Handle]) -> Source | None:
        """Returns a Source whose exploration re-examines the handle objects,
        or None (the default) to send each of those objects straight
        to the workers instead.

        A scanner needs this if its objects can't be scanned without the hints
        that exploration gives them, as checkups are stored without hints."""
        return None

    def _yield_checkups(   # noqa: CCR001
            self, spec_template: messages.ScanSpecMessage,
            force: bool, dry_run: bool,
            checkup_counter: Counter | None = None,
            problem_counter: Counter | None = None,
            source_counter: Counter | None = None):
        """Yields instructions to rescan every object covered by this
        scanner's ScheduledCheckup objects (in the process deleting objects no
        longer covered by one of this scanner's Sources, unless the dry_run
        flag is set).

        Objects are sent straight to the workers as ConversionMessages,
        unless _make_checkup_source returns a Source for them, in which case they're
        sent to the explorer as ScanSpecMessages. """

        # We need to know that our LastModifiedRule will be the only one used
        # here, so reconstruct the scanner rule without one
        base_rule = self._construct_rule(force=True)

        uncensor_map = self._make_remap_dict(self.generate_sources())

        by_cutoff: dict[datetime.datetime | None, list[Handle]] = {}
        for reminder in self.checkups.iterator():
            remapped, rh = self._uncensor_handle(uncensor_map, reminder.handle)
            if not remapped:
                # This checkup refers to a Source that we no longer care about
                # (for example, an account that's been removed from the scan).
                # Let the report module know about it...
                Counter.try_incr(problem_counter)
                yield messages.ContentIrrelevantMessage(
                       scan_tag=spec_template.scan_tag,
                       handle=rh)
                # ... and then delete the checkup
                if not dry_run:
                    reminder.delete()
                continue

            # Checkups made from problems have no cutoff, and a forced scan
            # ignores cutoffs
            cutoff = None if force else reminder.interested_after
            # Checkups that share a cutoff timestamp need the same LastModifiedRule.
            # Scanners that send checkups through a Source (currently only SBSYS)
            # batch them by it.
            by_cutoff.setdefault(cutoff, []).append(rh)

        conv_template = messages.ConversionMessage(
                scan_spec=spec_template,
                handle=None,
                progress=messages.ProgressFragment(
                    rule=None,
                    matches=[]))
        for cutoff, handles in by_cutoff.items():
            rule = AndRule.make(
                    LastModifiedRule(cutoff) if cutoff else True, base_rule)

            for batch in itertools.batched(handles, CHECKUP_BATCH_SIZE):
                if isinstance(source := self._make_checkup_source(list(batch)), Source):
                    # This is going to increment "total_sources", because well, we need to
                    # treat these checkups as "Sources" - and the explorer is going to
                    # increment its counterpart "explored_sources".
                    Counter.try_incr(source_counter)
                    yield messages.replace(spec_template, source=source, rule=rule)
                else:
                    for rh in batch:
                        Counter.try_incr(checkup_counter)
                        yield messages.deep_replace(
                                conv_template,
                                scan_spec__source=rh.source,
                                handle=rh,
                                progress__rule=rule)

    def run(
            self, user=None,
            explore: bool = True,
            checkup: bool = True,
            force: bool = False,
            dry_run: bool = False):  # noqa: CCR001
        """Schedules a scan to be run by the pipeline. Returns the scan tag of
        the resulting scan on success.

        If the @explore flag is False, no ScanSpecMessages will be emitted for
        this Scanner's Sources. If the @checkup flag is False, no
        ConversionMessages will be emitted for this Scanner's
        ScheduledCheckups. (If both of these flags are False, then this method
        will have nothing to do and will raise an exception.)

        If the @force flag is True, then no Last-Modified checks will be
        requested, not even for ScheduledCheckup objects.

        If the @dry_run flag is True, then the method will return before
        creating a ScanStatus object or submitting anything to the pipeline
        (and the internal call to _yield_checkups will not delete irrelevant
        checkups). This allows callers to check the validity of the scanner
        without actually running it.

        An exception will be raised if the underlying source is not available,
        and a pika.exceptions.AMQPError (or a subclass) will be raised if it
        was not possible to communicate with the pipeline."""

        spec_template = self._construct_scan_spec_template(user, force)
        scan_tag = spec_template.scan_tag

        # Tag the conversion queue so workers can filter by scan type.
        # Same condition as _construct_scan_spec_template uses for
        # explorer queue selection.
        is_delta = (self.statuses.exists()
                    and self.do_last_modified_check) and not force
        conversion_queue_tag = "delta" if is_delta else "full"

        outbox = []
        source_counter = Counter()
        checkup_counter = Counter()
        problem_counter = Counter()

        if explore:
            outbox.extend(self._yield_sources(spec_template, force,
                                              source_counter))

            if not source_counter:
                raise ValueError(f"{self} produced 0 explorable sources")

        if checkup:
            outbox.extend(self._yield_checkups(spec_template, force, dry_run,
                                               checkup_counter,
                                               problem_counter,
                                               source_counter))

        if not outbox:
            raise ValueError(f"nothing to do for {self}")

        if dry_run:  # Finish early
            return scan_tag.to_json_object()

        self.save()

        # Create a model object to track the status of this scan...
        new_status = ScanStatus.objects.create(
                scanner=self, scan_tag=scan_tag.to_json_object(),
                last_modified=scan_tag.time,
                total_sources=int(source_counter),
                total_objects=int(checkup_counter),
                conversion_queue_tag=conversion_queue_tag,
                conversion_queue_name=spec_template.conversion_queue)

        # Synchronize the 'covered_accounts'-field with accounts, which are
        # about to be scanned.
        self.record_covered_accounts(new_status)

        # Notify workers about the new per-scan queue before sending specs, so
        # they are subscribed and ready before conversion messages start arriving.
        notify_new_conversion_queue(
                scan_status=new_status, tag=conversion_queue_tag)

        # ... and dispatch the scan specifications to the pipeline!
        with PikaPipelineThread(
                write={
                    spec_template.explorer_queue,
                    spec_template.conversion_queue,
                    "os2ds_problems"
                }) as sender:

            for message in outbox:
                match message:
                    case messages.ScanSpecMessage():
                        queue = spec_template.explorer_queue
                    case messages.ConversionMessage():
                        queue = spec_template.conversion_queue
                    case (messages.ProblemMessage()
                          | messages.ContentIrrelevantMessage()):
                        queue = "os2ds_problems"
                    case _:
                        queue = None
                if queue:
                    sender.enqueue_message(queue, message.to_json_object())

            sender.enqueue_stop()
            sender.start()
            sender.join()

        logger.info(
            "Scan submitted",
            scan=self,
            pk=self.pk,
            scan_type=self.get_type(),
            organization=self.organization,
            rules=spec_template.rule.presentation,
        )
        return scan_tag.to_json_object()

    def get_last_successful_run_at(self) -> datetime:
        query = ScanStatus.objects.filter(
                ScanStatus._completed_Q & Q(scanner=self, status_is_error=False))
        last = max(query, key=lambda status: status.start_time, default=None)
        return last.start_time if last else None

    def generate_sources(self) -> Iterator[Source]:
        """Yields one or more engine2 Sources corresponding to the target of
        this Scanner."""
        # (this can't use the @abstractmethod decorator because of metaclass
        # conflicts with Django, but subclasses should override this method!)
        raise NotImplementedError("Scanner.generate_sources")
        yield from []

    def compute_covered_accounts(self):
        """Return all accounts which would be scanned by this scannerjob, if
        run at this moment."""
        from os2datascanner.projects.admin.organizations.models import Position, Account, OrganizationalUnit  # noqa: avoid circular import
        if self.org_units.exists():
            relevant_units = self.org_units.all()
        elif self._supports_account_annotations and self.scan_entire_org:
            relevant_units = OrganizationalUnit.objects.filter(
                    organization=self.organization)
        else:
            # We can't assume that everyone is covered, but we can conclude
            # that we can't know who's covered. (Scan might use a user-list file)
            relevant_units = []
        positions = Position.employees.filter(unit__in=relevant_units)
        return Account.objects.filter(positions__in=positions).distinct()

    def compute_stale_accounts(self):
        """Computes all accounts that have previously been included in this
        scanner job, but which are no longer covered."""
        from os2datascanner.projects.admin.organizations.models import Account  # noqa: avoid circular import

        covered_account_ids = CoveredAccount.objects.filter(scanner=self).values_list("account_id",
                                                                                      flat=True)
        stale_accounts = Account.objects.filter(pk__in=covered_account_ids).exclude(
            pk__in=self.compute_covered_accounts().values_list("pk", flat=True)
        )

        return stale_accounts

    def record_covered_accounts(self, scan_status: ScanStatus):
        """Creates CoveredAccount relations for accounts covered
        by current run of scannerjob.
        I.e. connects a scannerjob, an account and a scanner status
        """
        objects = [
            CoveredAccount(
                    account=account, scanner=self, scan_status=scan_status)
            for account in self.compute_covered_accounts()
        ]
        # ignore_conflicts shouldn't be needed here -- but it's harmless, so
        # let's err on the side of letting the scan actually start
        CoveredAccount.objects.bulk_create(objects, ignore_conflicts=True)

    def get_remediators(self):
        """Returns the accounts with a remediator-alias for this scannerjob.
        Disregards universal remediator aliases."""
        # Avoid circular import
        from ....organizations.models import Account
        from ....organizations.models.aliases import AliasType
        return Account.objects.filter(
            aliases___alias_type=AliasType.REMEDIATOR,
            aliases___value=self.pk)

    def delete(self, **kwargs):
        CleanProblemMessage.send([self.pk], publisher="Scanner.delete()")
        logger.info('CleanProblemMessage published to the events_queue with '
                    f'the scanner: {self.name} ({self.pk})')
        return super().delete(**kwargs)

    def get_analysis_job(self, finished=False):
        """Returns the last analysis job, if any exists."""
        from .analysisscanner import AnalysisJob
        if finished:
            from os2datascanner.projects.admin.core.models.background_job import JobState
            job = AnalysisJob.objects.filter(scanner=self, _exec_state=JobState.FINISHED.value
                                             ).order_by("-created_at"
                                                        ).prefetch_related("types").first()
        else:
            job = AnalysisJob.objects.filter(scanner=self).order_by(
                "-created_at").prefetch_related("types").first()
        return job

    @classmethod
    def get_absolute_url(cls):
        """Get the absolute URL for scanners."""
        return reverse_lazy(f"{cls.get_type()}scanners")

    @classmethod
    def get_create_url(cls):
        return reverse_lazy(f"{cls.get_type()}scanner_add")

    def get_update_url(self):
        return reverse_lazy(f"{self.get_type()}scanner_update", kwargs={"pk": self.pk})

    def get_cleanup_stale_accounts_url(self):
        # Some scanner types do not scan based on accounts, and do not have a view for cleaning
        # up stale accounts. As a result, this method will always throw an exception for those
        # scanner types.
        return reverse_lazy(f"{self.get_type()}scanner_cleanup", kwargs={"pk": self.pk})

    def get_askrun_url(self):
        return reverse_lazy(f"{self.get_type()}scanner_askrun", kwargs={"pk": self.pk})

    def get_copy_url(self):
        return reverse_lazy(f"{self.get_type()}scanner_copy", kwargs={"pk": self.pk})

    def get_remove_url(self):
        return reverse_lazy(f"{self.get_type()}scanner_remove", kwargs={"pk": self.pk})

    def get_delete_url(self):
        return reverse_lazy(f"{self.get_type()}scanner_delete", kwargs={"pk": self.pk})

    @staticmethod
    def enabled():
        """Should be changed on children classes to the relevant installation setting."""
        raise NotImplementedError("Scanner.enabled")

    @property
    def verbose_name(self):
        return self._meta.verbose_name

    class Meta:
        abstract = False
        ordering = ['name']

        permissions = [
            ("can_validate", _("Can validate scannerjobs")),
            ("hide_scanner", _("Can hide scannerjob from scannerjob list")),
            ("unhide_scanner", _("Can unhide scannerjob from the removed scannerjob list")),
            ("view_hidden_scanner", _("Can view hidden scanners in the removed scannerjob list"))
        ]


class ScannerSerializer(serializers.ModelSerializer):
    organization = serializers.PrimaryKeyRelatedField(
        queryset=Organization.objects.all(),
        required=False,
        allow_null=True,
        pk_field=UUIDField(format='hex_verbose')
    )
    org_units = serializers.PrimaryKeyRelatedField(
        queryset=Organization.objects.all(),
        many=True,
        allow_empty=True,
        pk_field=UUIDField(format='hex_verbose')
    )

    class Meta:
        model = Scanner
        fields = [
            "pk",
            "name",
            "organization",
            "org_units",
            "scan_entire_org",
            "only_notify_superadmin",
            "only_notify_remediators",
        ]


Scanner.serializer_class = ScannerSerializer
