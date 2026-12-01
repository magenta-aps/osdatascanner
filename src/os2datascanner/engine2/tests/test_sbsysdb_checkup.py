# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

from datetime import datetime
import json

import pytest
from sqlalchemy import (
        Column, DateTime, ForeignKey, Integer, MetaData, String, Table,
        create_engine, delete, insert, update)

from os2datascanner.engine2.model.core import Source, SourceManager
from os2datascanner.engine2.model._staging.sbsysdb import (
        SBSYSDBCheckupSource, SBSYSDBHandles, SBSYSDBSource, SBSYSDBSources)
from os2datascanner.engine2.model._staging.sbsysdb_rule import (
        SBSYSDBQueryRule, SBSYSDBRule)
from os2datascanner.engine2.pipeline import explorer, matcher, messages, processor
from os2datascanner.engine2.rules.regex import RegexRule
from os2datascanner.utils.system_utilities import time_now


class SBSYSDatabase:
    """Minimalistic SBSYS database for testing purposes. """

    CASEWORKER = dict(
            ID=10, UserPrincipalName="bruce@kungfu.org",
            ObjectSid="S-1-5-21-1-2-3-1000", LogonID="BRUCE")
    DEPARTMENT = dict(ID=20, Navn="Kung Fu-afdelingen")
    CASES = [
            dict(ID=1, Nummer="1-2-3", Titel="A perfectly ordinary case",
                 Kommentar="Nothing to see here",
                 LastChanged=datetime(2026, 4, 13, 14, 13, 57),
                 Created=datetime(2020, 1, 1),
                 BehandlerID=10, AnsaettelsesstedID=20),
            dict(ID=2, Nummer="7-8-9", Titel="Another case",
                 BehandlerID=10, AnsaettelsesstedID=20)]

    def __init__(self):
        metadata = MetaData()
        self._Bruger = Table(
                "Bruger", metadata,
                Column("ID", Integer, primary_key=True),
                Column("UserPrincipalName", String),
                Column("ObjectSid", String),
                Column("LogonID", String))
        Ansaettelsessted = Table(
                "Ansaettelsessted", metadata,
                Column("ID", Integer, primary_key=True),
                Column("Navn", String))
        self._Sag = Table(
                "Sag", metadata,
                Column("ID", Integer, primary_key=True),
                Column("Nummer", String),
                Column("Titel", String),
                Column("Kommentar", String),
                Column("LastChanged", DateTime),
                Column("Created", DateTime),
                Column("BehandlerID", Integer, ForeignKey("Bruger.ID")),
                Column("AnsaettelsesstedID", Integer,
                       ForeignKey("Ansaettelsessted.ID")))
        self._tables = metadata.tables

        self._engine = create_engine("sqlite:///:memory:")
        metadata.create_all(self._engine)
        with self._engine.begin() as conn:
            conn.execute(insert(self._Bruger).values(self.CASEWORKER))
            conn.execute(insert(Ansaettelsessted).values(self.DEPARTMENT))
            for case in self.CASES:
                conn.execute(insert(self._Sag).values(case))

    def update_case(self, number, **values):
        self._execute(
                update(self._Sag).where(self._Sag.c.Nummer == number)
                .values(**values))

    def delete_case(self, number):
        self._execute(delete(self._Sag).where(self._Sag.c.Nummer == number))

    def _execute(self, statement):
        with self._engine.begin() as conn:
            conn.execute(statement)

    def _generate_state(self, sm):
        yield self._engine, self._tables, None


@pytest.fixture
def sbsys_database(monkeypatch):
    """An SBSYSDatabase that every SBSYSDBSource reads from during test."""
    database = SBSYSDatabase()
    monkeypatch.setattr(
            SBSYSDBSource, "_generate_state",
            lambda source, sm: database._generate_state(sm))
    return database


@pytest.fixture
def sbsys_cases(sbsys_database, sbsys_source) -> dict[str, SBSYSDBHandles.Case]:
    """The cases that exploring sbsys_source finds before the test changes
    anything, by case number."""
    with SourceManager() as sm:
        return {case.relative_path: case for case in sbsys_source.handles(sm)}


def _scan(source, sm):
    """Runs source through the explorer and the processor, returning the
    explorer's conversions and what the processor made of them."""
    spec = messages.ScanSpecMessage(
            scan_tag=messages.ScanTagFragment.make_dummy(),
            source=source,
            rule=RegexRule("dummy"),
            configuration={},
            progress=None,
            filter_rule=None)
    conversions = [
            m for m in explorer.message_received(spec, sm)
            if isinstance(m, messages.ConversionMessage)]
    outputs = [m for c in conversions for m in processor.message_received(c, sm)]
    return conversions, outputs


class TestSBSYSDBCheckupSource:
    def test_objects_under_a_case_can_be_read(self, sbsys_source, sbsys_cases):
        """A checkup of a field of a case yields that field, and the field
        can be read through the row attached to its case."""
        # Arrange
        checkup_source = SBSYSDBCheckupSource(sbsys_source, [SBSYSDBHandles.Field(
                SBSYSDBSources.Case(sbsys_cases["1-2-3"]), "Kommentar")])

        # Act
        with SourceManager() as sm:
            [handle] = checkup_source.handles(sm)
            with handle.follow(sm).make_stream() as fp:
                content = fp.read()

        # Assert
        assert handle.relative_path == "Kommentar"
        assert handle in sbsys_source
        assert content == b"Nothing to see here"

    def test_applies_the_rule_like_exploration(self, sbsys_source, sbsys_cases):
        """Cases are filtered by the rule in the database, exactly as when
        the whole source is explored, and a case the rule excludes comes with
        the conclusion that it no longer matches."""
        # Arrange
        checkup_source = SBSYSDBCheckupSource(sbsys_source, sbsys_cases.values())
        rule = SBSYSDBRule("Titel", "eq", "Another case")

        # Act
        with SourceManager() as sm:
            (excluded, conclusion), kept = checkup_source.handles(sm, rule=rule)

        # Assert
        assert excluded.relative_path == "1-2-3"
        assert conclusion == messages.ProgressFragment(
                rule=SBSYSDBQueryRule(), matches=[])
        assert kept.relative_path == "7-8-9"
        assert kept.hint("db_row")

    def test_later_stages_see_the_sbsys_source(self, sbsys_source, sbsys_cases):
        """Messages after the explorer carry the SBSYSDBSource that the
        checkups belong to, not the checkup source with every other checkup in
        it, so the processor accepts the handles as its own."""
        # Arrange
        checkup_source = SBSYSDBCheckupSource(sbsys_source, sbsys_cases.values())

        # Act
        with SourceManager() as sm:
            conversions, outputs = _scan(checkup_source, sm)

        # Assert
        assert [c.scan_spec.source for c in conversions] == [
                sbsys_source, sbsys_source]
        # The processor silently drops a handle that isn't in its scan spec's
        # source, so getting something back for both proves it accepted them
        assert len(outputs) == 2

    @pytest.mark.parametrize("change", [
            pytest.param(
                    lambda db, number: db.delete_case(number), id="deleted"),
            pytest.param(
                    lambda db, number: db.update_case(number, BehandlerID=None),
                    id="no-longer-explored"),
    ])
    def test_case_outside_the_query_no_longer_matches(
            self, sbsys_database, sbsys_source, sbsys_cases, change):
        """A case that was deleted, or that exploration would no longer
        return, comes out of the matcher as not matching along with everything
        under it, so each of its checkups gets cleaned up. """
        # Arrange
        case = SBSYSDBSources.Case(sbsys_cases["7-8-9"])
        checkup_source = SBSYSDBCheckupSource(sbsys_source, [
                case.handle,
                SBSYSDBHandles.Field(case, "Titel"),
                SBSYSDBHandles.Document(case, "1001", "Document.pdf")])
        change(sbsys_database, "7-8-9")

        # Act
        with SourceManager() as sm:
            _, outputs = _scan(checkup_source, sm)
            results = [
                    m for o in outputs
                    for m in (matcher.message_received(o, sm)
                              if isinstance(o, messages.RepresentationMessage)
                              else [o])]

        # Assert
        assert sorted(m.handle.relative_path for m in results) == [
                "1001", "7-8-9", "Titel"]
        assert all(isinstance(m, messages.MatchesMessage) and not m.matched
                   for m in results)
        assert all(m.matches[-1].rule == SBSYSDBQueryRule() for m in results)

    def test_censoring_leaves_no_credentials(self, sbsys_source, sbsys_cases):
        """A censored checkup source holds no credentials."""
        # Arrange
        checkup_source = SBSYSDBCheckupSource(sbsys_source, sbsys_cases.values())

        # Act
        censored = checkup_source.censor()

        # Assert
        assert "hunter2" not in json.dumps(censored.to_json_object())

    def test_json_round_trip(self, sbsys_source, sbsys_cases):
        """A checkup source survives the trip to the explorer unchanged."""
        # Arrange
        case = sbsys_cases["7-8-9"]
        checkup_source = SBSYSDBCheckupSource(sbsys_source, [
                case, SBSYSDBHandles.Field(SBSYSDBSources.Case(case), "Titel")])

        # Act
        restored = Source.from_json_object(checkup_source.to_json_object())

        # Assert
        assert restored == checkup_source


def _last_modified(handle):
    with SourceManager() as sm:
        return handle.follow(sm).get_last_modified()


class TestSBSYSDBLastModified:
    def test_case_is_as_new_as_its_row(self, sbsys_cases):
        """A case's modification time is its row's LastChanged, with the
        system time zone (that SQL Server leaves out)"""
        # Act
        lm = _last_modified(sbsys_cases["1-2-3"])

        # Assert
        assert lm.tzinfo is not None
        assert lm.replace(tzinfo=None) == datetime(2026, 4, 13, 14, 13, 57)

    def test_case_without_a_last_change_counts_as_changed(self, sbsys_cases):
        """A case with no LastChanged must count as changed since any cutoff,
        so its checkup is rescanned rather than skipped."""
        # Arrange
        cutoff = time_now()

        # Act
        lm = _last_modified(sbsys_cases["7-8-9"])

        # Assert
        assert lm >= cutoff

    def test_field_is_as_new_as_its_case(self, sbsys_cases):
        # Arrange
        case = sbsys_cases["1-2-3"]
        field = SBSYSDBHandles.Field(SBSYSDBSources.Case(case), "Kommentar")

        # Act
        field_lm = _last_modified(field)

        # Assert
        assert field_lm == _last_modified(case)
