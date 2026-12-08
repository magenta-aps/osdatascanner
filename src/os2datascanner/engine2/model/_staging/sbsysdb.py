# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

from collections.abc import Sequence
from datetime import datetime
from io import BytesIO
from typing import Iterable, override
from functools import cached_property
from dateutil import tz
import structlog
from contextlib import contextmanager

from sqlalchemy import select, MetaData, create_engine, URL
from sqlalchemy.sql.expression import func as sql_func, text as sql_text

from os2datascanner.engine2 import settings
from os2datascanner.engine2.model.core import (
        Source, Handle, FileResource, SourceManager)
from os2datascanner.engine2.model.core.resource import TimestampedResource
from os2datascanner.engine2.model.derived import DerivedSource
from os2datascanner.engine2.utilities.i18n import gettext as _
from os2datascanner.engine2.conversions import registry
from os2datascanner.engine2.conversions.types import OutputType
from os2datascanner.engine2.pipeline.messages import ProgressFragment


from .sbsysdb_rule import SBSYSDBRule, SBSYSDBQueryRule  # noqa
from . import sbsysdb_tables
from .sbsysdb_utilities import (
        exec_expr, convert_rule_to_select, resolve_complex_column_names)

from os2datascanner.utils.ref import Counter
# For communication with a document-proxy instance
from os2datascanner.utils.oauth2 import mint_cc_token
from os2datascanner.utils.token_caller import TokenCaller
from os2datascanner.engine2.utilities.backoff import WebRetrier

logger = structlog.get_logger("engine2")


conf = settings.model["sbsysdb"]
dp_url = conf.get("document_proxy")
ignore_alt = conf.get("ignore_alternates")


@Source.register_class
class SBSYSDBSource(Source):
    type_label = "sbsys-db"

    def __init__(
            self, server, port, db, user, password,
            *,
            reflect_tables: tuple[str, ...] | None,
            base_weblink: str | None,
            owner_field: str | None = None):
        self._server = server
        self._port = port
        self._db = db
        self._user = user
        self._password = password
        self._reflect_tables = (
                tuple(reflect_tables) if reflect_tables else None)
        self._base_weblink = base_weblink
        self._owner_field = owner_field

    @property
    def reflect_tables(self) -> Sequence[str]:
        """Returns the table names to be reflected from the database, or the
        default table names if none were given to the constructor.

        The state object produced for this SBSYSDBSource will support at least
        the named tables, and perhaps others too, if prebaked table information
        or foreign key relations are present."""
        return self._reflect_tables or (
                "Sag", "Person", "DokumentRegistrering",
                "SecuritySetSikkerhedsgrupper", "KladdeRegistrering",
                "Kladde")

    def censor(self):
        return SBSYSDBSource(
                self._server, self._port, self._db, None, None,
                reflect_tables=self._reflect_tables,
                base_weblink=self._base_weblink,
                owner_field=self._owner_field)

    def _make_dp_token(self):
        return mint_cc_token(
                f"{dp_url}/sbsys.document/token",
                client_id=(
                    f"{self._user}@{self._server}:{self._port}/{self._db}"),
                client_secret=self._password,

                wrapper=WebRetrier().run,
                post_timeout=settings.utils["oauth2"]["cc_token_timeout"])

    def _make_connection_url(self) -> URL:
        return URL.create(
            "mssql+pymssql",
            username=self._user,
            password=self._password,
            host=self._server,
            port=self._port,
            database=self._db,
        )

    def _generate_state(self, sm: SourceManager):
        engine = create_engine(
                self._make_connection_url(),
                # This Engine gets cached, so make sure it aggressively checks
                # for connection validity
                pool_pre_ping=True)

        if dp_url:
            dp_caller = TokenCaller(
                    self._make_dp_token, f"{dp_url}/sbsys.document")
        else:
            dp_caller = None

        if conf.get("force_reflection") or self._reflect_tables is not None:
            logger.info(
                    "reflecting database tables; this may take a moment",
                    source=self)
            metadata_obj = MetaData()
            metadata_obj.reflect(bind=engine, only=self.reflect_tables)
        else:
            metadata_obj = sbsysdb_tables.metadata

        yield engine, metadata_obj.tables, dp_caller

    def handles(
            self, sm: SourceManager,
            *, rule=None, **kwargs) -> Iterable['SBSYSDBHandles.Case']:
        engine, tables, _ = sm.open(self)
        Sag = tables["Sag"]

        # The return value of exec_expr here is a generator of a single
        # unlabelled 1-tuple, in case you were wondering about that suspicious
        # ,), syntax
        (case_count,), = exec_expr(
                engine, select(sql_func.count("*")).select_from(Sag))

        logger.info(
                "preparing to execute Sag query",
                total_case_count=case_count)

        counter = Counter()
        yield from self.cases(sm, rule, rows=counter)

        logger.info(
                "Sag query execution completed",
                case_count=int(counter))

    def cases(
            self, sm: SourceManager, rule, *filters,
            rows: Counter | None = None) -> Iterable['SBSYSDBHandles.Case']:
        """Yields a Case handle, carrying its database row as its db_row hint,
        for every case that satisfies both rule and the optional extra filters.

        The filters are very handy for SBSYSDBCheckupSources, used to only ask for the
         cases it has checkups for.
        """
        engine, tables, _ = sm.open(self)
        Sag = tables["Sag"]

        join_constraints, columns = resolve_complex_column_names(
                Sag, tables, *SBSYSDBSources.Case.required_columns)
        column_labels = dict(
                zip(SBSYSDBSources.Case.required_columns, columns))
        expr = convert_rule_to_select(
                rule,
                Sag, tables,
                select().where(*join_constraints, *filters),
                column_labels,
                virtual_columns={
                    # Subtracting two datetimes in SQL Server utterly
                    # bafflingly gives you /a third datetime/ (2024-01-01 -
                    # 2020-01-01 = 1904-01-02), so let's not do that. Instead
                    # we use the DATEDIFF() function, which computes the
                    # difference between the start date and the end date in
                    # terms of the unit you request
                    "?Age?": sql_func.datediff(
                            sql_text("day"), Sag.c.LastChanged, sql_func.now())
                })

        for db_row in exec_expr(
                engine, expr, *column_labels.keys(), rows=rows):
            match (self._base_weblink, db_row):
                case (str() as wl, {"ID": cid}):
                    weblink = f"{wl}#/sager/{cid}"
                case _:
                    weblink = None
            row_hint = OutputType.DatabaseRow.encode_json_object(db_row)
            yield SBSYSDBHandles.Case(
                    self,
                    db_row["Nummer"], db_row["Titel"], weblink,
                    db_row.get("Ansaettelsessted.Navn"),
                    hints={"db_row": row_hint})

    def to_json_object(self):
        return super().to_json_object() | {
            "server": self._server,
            "port": self._port,
            "db": self._db,
            "user": self._user,
            "password": self._password,
            "reflect_tables": (
                    list(self._reflect_tables)
                    if self._reflect_tables
                    else None),
            "base_weblink": self._base_weblink,
            "owner_field": self._owner_field,
        }

    @classmethod
    def _get_constructor_kwargs(cls, obj):
        return super()._get_constructor_kwargs(obj) | {
            "server": obj["server"],
            "port": obj["port"],
            "db": obj["db"],
            "user": obj["user"],
            "password": obj["password"],
            "reflect_tables": obj.get("reflect_tables", cls._Suppress),
            "base_weblink": obj.get("base_weblink"),
            "owner_field": obj.get("owner_field"),
        }


@Source.register_class
class SBSYSDBCheckupSource(Source):
    """
    Represents a set of ScheduledCheckups, originally stemming from a SBSYSDBSource.

    Checkups are stored without the db_row hint that a Case can't do without,
    so SBSYS scanners send their checkups through here rather than straight to
    the workers. Each checkup's handle is yielded again with a fresh row on
    its Case, which belongs to the 'wrapped' source, just as after exploration.

    Handles under a case that the query no longer returns, because it was deleted
    or no longer matches the rule (not returned by the DB query) are yielded with
    an SBSYSDBQueryRule with that conclusion."""

    type_label = "sbsys-db-checkup"

    def __init__(self, source: SBSYSDBSource, handles: Iterable[Handle]):
        self._source = source
        # The handles only identify objects; handles() yields them with
        # credentials from the wrapped source, so they're kept without any
        self._handles = tuple(h.censor() for h in handles)

    @property
    @override
    def origin_source(self) -> SBSYSDBSource:
        return self._source

    @override
    def censor(self):
        return SBSYSDBCheckupSource(self._source.censor(), self._handles)

    @override
    def _generate_state(self, sm: SourceManager):
        yield sm.open(self._source)

    @override
    def handles(self, sm: SourceManager, *, rule=None, **kwargs):
        engine, tables, dp = sm.open(self)
        Sag = tables["Sag"]

        by_case: dict[str, list[Handle]] = {}
        for h in self._handles:
            by_case.setdefault(find_case_handle(h).relative_path, []).append(h)

        fresh = {case.relative_path: case
                 for case in self._source.cases(sm, rule, Sag.c.Nummer.in_(sorted(by_case)))}
        unreturned = ProgressFragment(rule=SBSYSDBQueryRule(), matches=[])

        for number in sorted(by_case):
            # We either got the case back fresh - or - we didn't, and will pass on a bare Case that
            # nothing will read anyways when we pass on our Progress that concludes it.
            case = fresh.get(number) or SBSYSDBHandles.Case(self._source, number, None, None)
            for h in by_case[number]:
                match h:
                    case SBSYSDBHandles.Case():
                        h = case
                    case _:
                        # A Field or Document: swap the Case further up its chain
                        h = h.remap({SBSYSDBSources.Case(find_case_handle(h)):
                                     SBSYSDBSources.Case(case)})

                yield h if number in fresh else (h, unreturned)

    @override
    def to_json_object(self):
        return super().to_json_object() | {
            "source": self._source.to_json_object(),
            "handles": [h.to_json_object() for h in self._handles],
        }

    @classmethod
    @override
    def _get_constructor_kwargs(cls, obj):
        return super()._get_constructor_kwargs(obj) | {
            "source": Source.from_json_object(obj["source"]),
            "handles": [Handle.from_json_object(h) for h in obj["handles"]],
        }


def _as_local(value) -> datetime | None:
    """Returns with a time zone, if it's a datetime. SQL Server's
    DATETIME and DATETIME2 types don't encode time zone information, so we
    assume the system's."""
    match value:
        case datetime() if value.tzinfo is None:
            return value.replace(tzinfo=tz.gettz())
        case datetime():
            return value
        case _:
            return None


class SBSYSDBHandles:
    class Case(Handle):
        _DUMMY_MIME = "application/vnd.magenta.osds.sbsys-case"

        class _Resource(TimestampedResource):
            @override
            def check(self):
                return True

            @override
            def get_last_modified(self):
                row = registry.convert(self, OutputType.DatabaseRow) or {}
                # An unknown time counts as a change
                return (_as_local(row.get("LastChanged"))
                        or super().get_last_modified())

            @override
            def _generate_metadata(self):
                row = registry.convert(self, OutputType.DatabaseRow) or {}
                if lm := _as_local(row.get("LastChanged")):
                    yield ("last-modified",
                           OutputType.LastModified.encode_json_object(lm))

                if lm := _as_local(row.get("Created")):
                    # Borrowing the OutputType for serialization.
                    yield ("datasource-creation-time",
                           OutputType.LastModified.encode_json_object(lm))

                match self.handle.source._owner_field:
                    case "SID":
                        if sid := row.get("Behandler.ObjectSid"):
                            yield ("sbsys-caseworker-sid", sid)
                    case "logon":
                        if logon := row.get("Behandler.LogonID"):
                            yield ("windows-domain-user", logon)
                    case _:  # "upn" or None (backward compat)
                        if upn := row.get("Behandler.UserPrincipalName"):
                            yield ("user-principal-name", upn)

            def compute_type(self):
                return SBSYSDBHandles.Case._DUMMY_MIME

        resource_type = _Resource
        type_label = "sbsys-db-case"
        censor_hints = ("db_row",)

        def __init__(
                self,
                source: SBSYSDBSource,
                number: str,
                title: str | None,
                weblink: str | None,
                department: str | None = None,
                **kwargs):
            super().__init__(source, number, **kwargs)
            self._title = title
            self._weblink = weblink
            self._department = department

        @property
        def department(self):
            return self._department

        @property
        def title(self):
            return self._title

        def guess_type(self):
            return self._DUMMY_MIME

        @property
        def presentation_url(self):
            return self._weblink

        @property
        def presentation_name(self):
            if not self._title:
                return _("untitled case").format(casenr=self.relative_path)
            else:
                return _("case \"{title}\"").format(
                        title=self._title, casenr=self.relative_path)

        @property
        def presentation_place(self):
            return "SBSYS"

        def to_json_object(self):
            return super().to_json_object() | {
                "title": self._title,
                "weblink": self._weblink,
                "department": self._department,
            }

        @staticmethod
        @Handle.json_handler(type_label)
        def from_json_object(obj):
            return SBSYSDBHandles.Case(
                    Source.from_json_object(obj["source"]),
                    obj["path"], obj["title"],
                    obj.get("weblink"),
                    obj.get("department"),
                    hints=obj["hints"])

    @Handle.stock_json_handler("sbsys-db-case-field")
    class Field(Handle):
        class _Resource(FileResource):
            def check(self):
                return True

            @override
            def get_last_modified(self):
                # A field's value lives in its parent's row
                return self.handle.source.handle.follow(
                        self._sm).get_last_modified()

            @cached_property
            def _val(self):
                return str(self.handle.source.fetch(self._sm)[
                        self.handle.relative_path]).encode()

            def _generate_metadata(self):
                yield from ()

            @contextmanager
            def make_stream(self):
                yield BytesIO(self._val)

            def get_size(self):
                return len(self._val)

            def compute_type(self):
                return "text/plain"

        type_label = "sbsys-db-case-field"
        resource_type = _Resource

        @property
        def presentation_name(self):
            return _("field \"{field}\" of {case}").format(
                    field=self.relative_path,
                    case=str(self.source.handle.presentation_name))

        @property
        def presentation_place(self):
            return str(self.source.handle.presentation_place)

    class Document(Handle):
        class _Resource(FileResource):
            def _head(self):
                _, _, dp = self._get_cookie()
                return dp.head(self.handle.relative_path)

            def check(self):
                return self._head().status_code not in (404, 410,)

            def compute_type(self):
                return self._head().headers.get(
                        "content-type", "application/octet-stream")

            def get_size(self):
                return self._head().headers["content-length"]

            @contextmanager
            def make_stream(self):
                _, _, dp = self._get_cookie()
                response = dp.get(self.handle.relative_path + "/$value")
                with BytesIO(response.content) as io:
                    yield io

        type_label = "sbsys-db-document"
        resource_type = _Resource

        def __init__(self, source, relative_path, name, draft=False, **kwargs):
            super().__init__(source, relative_path, **kwargs)
            self._name = name
            self._draft = draft

        @property
        def name(self):
            return self._name

        @property
        def draft(self):
            return self._draft

        def to_json_object(self):
            return super().to_json_object() | {
                "name": self._name,
                "draft": self._draft,
            }

        @staticmethod
        @Handle.json_handler(type_label)
        def from_json_object(obj):
            return SBSYSDBHandles.Document(
                    SBSYSDBSources.Case.from_json_object(obj["source"]),
                    obj["path"],
                    name=obj["name"],
                    draft=obj.get("draft", False)
            )

        @property
        def presentation_name(self):
            fmt = (_("draft document \"{name}\" (attached to {handle})") if self._draft
                   else _("document \"{name}\" (attached to {handle})"))
            return fmt.format(name=self._name, handle=str(self.source.handle))

        @property
        def presentation_place(self):
            return str(self.source.handle.presentation_place)

        def guess_type(self):
            if (type_hint := self.hint("file_info", {}).get("mime_type")):
                return type_hint
            else:
                return super().guess_type()


def find_case_handle(handle: Handle) -> "SBSYSDBHandles.Case | None":
    """Walks up from @handle to find the SBSYSDBHandles.Case it belongs to,
    if any -- @handle can be the Case handle itself, or any Document/Field
    handle beneath it. Returns None if @handle isn't part of the SBSYS
    handle hierarchy at all."""
    for h in handle.walk_up():
        if isinstance(h, SBSYSDBHandles.Case):
            return h
    return None


@registry.conversion(OutputType.DatabaseRow, SBSYSDBHandles.Case._DUMMY_MIME)
def get_database_row(r):
    if row_hint := r.handle.hint("db_row"):
        return OutputType.DatabaseRow.decode_json_object(row_hint)
    else:
        return None


class SBSYSDBSources:
    @Source.mime_handler(SBSYSDBHandles.Case._DUMMY_MIME)
    class Case(DerivedSource):
        type_label = "sbsys-db-case"
        derived_from = SBSYSDBHandles.Case

        def fetch(self, sm: SourceManager):
            engine, tables, dp = sm.open(self)
            Sag = tables["Sag"]

            row_hints = OutputType.DatabaseRow.decode_json_object(
                    self.handle.hint("db_row", {}))

            columns_to_select = [
                    getattr(Sag.c, col)
                    for col in self.required_columns
                    if col not in row_hints]

            db_row = None
            if columns_to_select:
                expr = select().add_columns(columns_to_select).where(
                        Sag.c.Nummer == self.handle.relative_path)

                db_row, = exec_expr(engine, expr, *columns_to_select)

            return {col: row_hints[col]
                    if col in row_hints
                    else db_row[col] for col in self.required_columns}

        required_columns = (
                "ID", "Nummer", "Titel", "Kommentar",
                "Behandler.UserPrincipalName", "Behandler.ObjectSid",
                "Behandler.LogonID", "LastChanged", "Created",
                "Ansaettelsessted.Navn",)

        def _generate_state(self, sm: SourceManager):
            yield sm.open(self.handle.source)

        def handles(self, sm: SourceManager, **kwargs):  # noqa, CCR001 cognitive complexity
            values = self.fetch(sm)

            engine, tables, dp = sm.open(self)
            yield SBSYSDBHandles.Field(self, "Kommentar")
            yield SBSYSDBHandles.Field(self, "Titel")

            logger.info(
                    "preparing to execute DokumentRegistrering query",
                    case_id=self.handle.relative_path)

            DokReg = tables["DokumentRegistrering"]
            DraftReg = tables["KladdeRegistrering"]
            Draft = tables["Kladde"]

            doc_expr = select(DokReg.c.DokumentID).where(
                    DokReg.c.SagID == values["ID"])

            draft_expr = select(Draft.c.ID).select_from(
                Draft.join(
                    DraftReg,
                    Draft.c.ID == DraftReg.c.KladdeID
                )
            ).where(
                DraftReg.c.SagID == values["ID"]
            )

            # (Document expression, draft)
            doc_sources = [
                (doc_expr, False),
                (draft_expr, True),
            ]

            document_counter = Counter()
            # TODO 68433: should we do something with the IsCheckedOut flag?
            for expr, is_draft in doc_sources:
                for document_id, in exec_expr(
                        engine, expr, rows=document_counter):
                    url_path = f"draft/{document_id}" if is_draft else f"{document_id}"
                    r = dp.get(url_path)
                    for file_info in r.json()["values"]:
                        if (file_info["alternate_of"] is not None
                                and ignore_alt):
                            continue

                        if file_info["is_deleted"]:
                            continue

                        document_handle = SBSYSDBHandles.Document(
                                self, file_info["path"], file_info["name"],
                                draft=is_draft,
                                hints={"file_info": file_info})
                        yield document_handle
                        yield from SBSYSDBSources.DocumentSource(document_handle).handles(sm)

            logger.info(
                    "DokumentRegistrering query execution completed",
                    case_id=self.handle.relative_path,
                    registration_count=int(document_counter))

    @Source.mime_handler(SBSYSDBHandles.Document.type_label)
    class DocumentSource(DerivedSource):
        type_label = "sbsys-db-document-source"
        derived_from = SBSYSDBHandles.Document

        def _generate_state(self, sm: SourceManager):
            yield from sm.open(self.handle.source)

        def fetch(self, sm: SourceManager):
            return {"Navn": self.handle._name}

        def handles(self, sm: SourceManager, **kwargs):
            if self.handle._name:
                # Yield the document name as a field
                yield SBSYSDBHandles.Field(self, "Navn")
