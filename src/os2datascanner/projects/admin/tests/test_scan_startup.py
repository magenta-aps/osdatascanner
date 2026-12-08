# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

from datetime import timedelta

import pytest

from os2datascanner.projects.admin.adminapp.models.scannerjobs.scanner_helpers import (
        ScheduledCheckup)


from os2datascanner.engine2.rules.regex import RegexRule
from os2datascanner.engine2.rules.last_modified import LastModifiedRule
from os2datascanner.engine2.model import http
from os2datascanner.engine2.model._staging.sbsysdb import (
        SBSYSDBHandles, SBSYSDBSource, SBSYSDBSources)
from os2datascanner.engine2.model._staging.sbsysdb_rule import SBSYSDBRule
from os2datascanner.projects.admin.adminapp.models.scannerjobs import scanner as scanner_module
from os2datascanner.engine2.pipeline import messages

from os2datascanner.projects.admin.adminapp.models.scannerjobs.webscanner import WebScanner
from os2datascanner.engine2.rules.logical import AndRule
from os2datascanner.utils.ref import Counter
from os2datascanner.utils.system_utilities import time_now


@pytest.mark.django_db
class TestScanStartup:
    def test_simple_scan_startup(self, web_scanner):
        assert (messages.ScanTagFragment.from_json_object(
                        web_scanner.run(dry_run=True))
                is not None)

    def test_webscan_source(
            self, *,
            web_scanner):
        template = web_scanner._construct_scan_spec_template(None, True)

        match list(web_scanner._yield_sources(template, True)):
            case [messages.ScanSpecMessage(
                    source=http.WebSource(url="http://www.example.com"))]:
                pass
            case c:
                pytest.fail(f"expected a list of one scan spec, but got {c}")

    def test_webscan_checkup_rule(
            self, *,
            web_scanner,
            web_scanner_execution,
            ws_page_1):
        template = web_scanner._construct_scan_spec_template(None, False)

        checkup, = web_scanner._yield_checkups(template, False, False)
        assert isinstance(checkup, messages.ConversionMessage)
        assert checkup.handle == ws_page_1.handle

        match checkup.progress.rule:
            case AndRule([LastModifiedRule(after=ws_page_1.interested_after),
                          RegexRule()]):
                pass
            case c:
                pytest.fail(
                        "expected one LastModifiedRule and a dummy,"
                        f" but got {c}")

    def test_webscan_checkups(
            self, *,
            web_scanner: WebScanner,
            ws_page_1, ws_page_2, ws_page_3):
        template = web_scanner._construct_scan_spec_template(None, True)

        match list(web_scanner._yield_checkups(template, True, False)):
            case [messages.ConversionMessage(handle=ws_page_1.handle),
                  messages.ConversionMessage(handle=ws_page_2.handle),
                  messages.ConversionMessage(handle=ws_page_3.handle)]:
                pass
            case c:
                pytest.fail(
                        f"expected a list of three conversions, but got {c}")

    def test_webscan_checkups_irrelevant(
            self, *,
            web_scanner,
            ws_page_1, ws_irrelevant_page):
        template = web_scanner._construct_scan_spec_template(None, True)

        match list(web_scanner._yield_checkups(template, True, False)):
            case [messages.ContentIrrelevantMessage(handle=ws_irrelevant_page.handle),
                  messages.ConversionMessage(handle=ws_page_1.handle)]:
                pass
            case c:
                pytest.fail(
                        "expected a list of one conversion and one problem,"
                        f" but got {c}")

        with pytest.raises(ScheduledCheckup.DoesNotExist):
            ws_irrelevant_page.refresh_from_db()

    def test_sbsys_checkups_are_grouped_by_cutoff(
            self, *, sbsysdb_scanner_with_grant):
        """SBSYS checkups become one exploration per distinct cutoff,
        each with the LastModifiedRule that every checkup in it would have had on its own."""

        # Arrange
        source, = sbsysdb_scanner_with_grant.generate_sources()

        earlier = time_now() - timedelta(days=7)
        later = time_now()

        old_case = SBSYSDBHandles.Case(source.censor(), "1-2-3", "Title", None)
        old_field = SBSYSDBHandles.Field(SBSYSDBSources.Case(old_case), "Titel")
        new_case = SBSYSDBHandles.Case(source.censor(), "4-5-6", "Title", None)
        problem_case = SBSYSDBHandles.Case(source.censor(), "7-8-9", "Title", None)

        # Checkups: Two different timestamps and one (problem) with None.
        _make_sbsys_checkup(sbsysdb_scanner_with_grant, old_case, earlier)
        _make_sbsys_checkup(sbsysdb_scanner_with_grant, old_field, earlier)

        _make_sbsys_checkup(sbsysdb_scanner_with_grant, new_case, later)

        _make_sbsys_checkup(sbsysdb_scanner_with_grant, problem_case, None)

        template = sbsysdb_scanner_with_grant._construct_scan_spec_template(user=None, force=False)
        base_rule = sbsysdb_scanner_with_grant._construct_rule(force=False)
        source_counter = Counter()
        checkup_counter = Counter()

        # Act
        specs = list(sbsysdb_scanner_with_grant._yield_checkups(
                template, False, False,
                checkup_counter=checkup_counter,
                source_counter=source_counter))

        # Assert
        earlier_rule = AndRule.make(LastModifiedRule(earlier), base_rule)
        later_rule = AndRule.make(LastModifiedRule(later), base_rule)
        by_rule = {spec.rule: spec for spec in specs}

        # One exploration per distinct cutoff
        assert len(specs) == 3
        assert by_rule.keys() == {earlier_rule, later_rule, base_rule}

        # Each exploration carries exactly the checkups that share its cutoff
        assert {h.censor().crunch() for h in by_rule[earlier_rule].source._handles} == {
                old_case.crunch(), old_field.crunch()}
        assert {h.censor().crunch() for h in by_rule[later_rule].source._handles} == {
                new_case.crunch()}
        # A problem checkup has no cutoff, so it gets the bare rule
        assert {h.censor().crunch() for h in by_rule[base_rule].source._handles} == {
                problem_case.crunch()}

        # Later stages see the real SBSYS source, not the checkup wrapper
        assert all(spec.source.origin_source == source for spec in specs)

        # Each batch counts as a source. That goes to the explorer
        assert int(source_counter) == 3
        # Not as "checkup"s in this case. (That'd be directed at worker)
        assert int(checkup_counter) == 0

    def test_sbsys_forced_checkups_ignore_cutoffs(
            self, *, sbsysdb_scanner_with_grant):
        """A forced scan rescans every checkup unconditionally, in one
        exploration."""

        # Arrange
        source, = sbsysdb_scanner_with_grant.generate_sources()
        case = SBSYSDBHandles.Case(source.censor(), "1-2-3", "Title", None)

        # Checkups, one with time, one with none.
        _make_sbsys_checkup(sbsysdb_scanner_with_grant, case, time_now())
        _make_sbsys_checkup(
                sbsysdb_scanner_with_grant,
                SBSYSDBHandles.Field(SBSYSDBSources.Case(case), "Titel"),
                None)

        template = sbsysdb_scanner_with_grant._construct_scan_spec_template(None, force=True)

        # Act
        # Unpacking with "," - so implicitly asserting there's only one spec.
        spec, = sbsysdb_scanner_with_grant._yield_checkups(template, force=True, dry_run=False)

        # Assert
        assert sorted(h.relative_path
                      for h in spec.source._handles) == [
                "1-2-3", "Titel"]
        assert spec.rule == sbsysdb_scanner_with_grant._construct_rule(force=True)

    def test_sbsys_irrelevant_checkups_are_removed(
            self, *, sbsysdb_scanner_with_grant):
        """A checkup from a database (source) the scanner no longer covers is reported
        irrelevant and deleted"""

        # Arrange
        elsewhere = SBSYSDBSource(
                "elsewhere", 1433, "SbSysNetDrift", None, None,
                reflect_tables=None, base_weblink=None)

        checkup = _make_sbsys_checkup(
            sbsysdb_scanner_with_grant,
            SBSYSDBHandles.Case(elsewhere, "1-2-3", "Title", None),
            None)

        template = sbsysdb_scanner_with_grant._construct_scan_spec_template(None, False)

        # Act
        messages_out = list(
                sbsysdb_scanner_with_grant._yield_checkups(template, False, False))

        # Assert
        assert [type(m) for m in messages_out] == [
                messages.ContentIrrelevantMessage]
        with pytest.raises(ScheduledCheckup.DoesNotExist):
            checkup.refresh_from_db()

    def test_sbsys_checkups_keep_the_caseworker_filter(
            self, *, sbsysdb_scanner_with_grant, nisserne, fritz_upn_alias):
        """A scoped scanner's checkups only ask for cases of the caseworkers it
        covers, just like its exploration, so a case handed to someone else
        resolves instead of moving to them."""

        # Arrange
        scanner = sbsysdb_scanner_with_grant
        scanner.scan_entire_org = False
        scanner.save()
        scanner.org_units.add(nisserne)

        source, = scanner.generate_sources()
        cutoff = time_now()
        _make_sbsys_checkup(
                scanner, SBSYSDBHandles.Case(source.censor(), "1-2-3", "Title", None), cutoff)

        template = scanner._construct_scan_spec_template(None, False)

        # Act
        spec, = scanner._yield_checkups(template, False, False)

        # Assert
        assert spec.rule == AndRule.make(
                AndRule.make(LastModifiedRule(cutoff), scanner._construct_rule(force=True)),
                SBSYSDBRule(
                        "Behandler.UserPrincipalName", "iin",
                        [fritz_upn_alias._value], synthetic=True))

    def test_sbsys_checkups_are_batched(
            self, *, sbsysdb_scanner_with_grant, monkeypatch):
        """Checkups that share a cutoff are still split into batches, so no
        single ScanSpec or database query grows without bound."""

        # Arrange
        monkeypatch.setattr(scanner_module, "CHECKUP_BATCH_SIZE", 1)
        source, = sbsysdb_scanner_with_grant.generate_sources()
        cutoff = time_now()
        for number in ("1-2-3", "4-5-6"):
            _make_sbsys_checkup(
                    sbsysdb_scanner_with_grant,
                    SBSYSDBHandles.Case(source.censor(), number, "Title", None),
                    cutoff)

        template = sbsysdb_scanner_with_grant._construct_scan_spec_template(None, False)
        source_counter = Counter()

        # Act
        specs = list(sbsysdb_scanner_with_grant._yield_checkups(
                template, False, False, source_counter=source_counter))

        # Assert
        assert sorted(h.relative_path for spec in specs for h in spec.source._handles) == [
                "1-2-3", "4-5-6"]
        assert len(specs) == int(source_counter) == 2


def _make_sbsys_checkup(scanner, handle, interested_after):
    return ScheduledCheckup.objects.create(
            handle_representation=handle.to_json_object(),
            interested_after=interested_after,
            scanner=scanner,
            path=handle.crunch(hash=True))
