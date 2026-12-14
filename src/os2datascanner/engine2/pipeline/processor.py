# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

from collections.abc import Generator
from typing import Any
import random
import structlog
from urllib.error import HTTPError

from os2datascanner.engine2.model.core.utilities import SourceManager
from .utilities.stage import dispatch
from .. import settings
from ..model.core import Source
from ..utilities import mime
from ..utilities.backoff import TimeoutRetrier
from ..conversions import convert, conversion_exists
from ..conversions.abort import current_abort_check
from ..conversions.types import OutputType, encode_dict
from ..conversions.utilities.navigable import make_navigable
from . import messages
from .utilities import deduplication
logger = structlog.get_logger("processor")


def check(source_manager, handle):
    """
    Runs Resource.check() on the top-level Handle behind a given Handle.
    """

    # In most cases top-level is the >ultimate top-level<, for example a container of files. In
    # cases where the next "layer" up has yields_independent_sources set true, f.e. email
    # accounts, we stop traversing. Thus checking the email's existence and not the mail
    # account's.
    while handle.source.handle:
        if not handle.source.handle.source.yields_independent_sources:
            handle = handle.source.handle
        else:
            break

    # Resource.check() returns False if the object has been deleted, True if it
    # still exists, and raises an exception if something unexpected happened.
    # Instead of trying to interpret that exception, we should let it bubble up
    # and be converted into a ProblemMessage
    return handle.follow(source_manager).check()


def format_exception_message(ex: Exception, conversion: messages.ConversionMessage) -> str:
    '''Utility function for formating exception messages depending on the exception type.'''
    exception_message = "Processing error. {0}: ".format(type(ex).__name__)

    path = str(conversion.handle)

    if ex is HTTPError and ex.code == 400:
        # We have a special case for HTTP 400: Bad Request.
        exception_message += f"Found broken URL: {str(ex.url)} while scanning: {path}"
    else:
        # This just formats generic errors.
        exception_message += ", ".join([str(a) for a in ex.args])

    return exception_message


def message_received(  # noqa: CCR001
        conversion: messages.ConversionMessage,
        sm: SourceManager,
        *,
        _check: bool = True,
        should_abort=None,
        # Coordinate this object's content before converting it, yielding the
        # outcomes in utilities/deduplication.py rather than converting when
        # another worker has the content in hand. Off by default: the outcomes
        # are decisions for the caller rather than pipeline messages, so only a
        # caller that acts on them should ask for them.
        coordinate: bool = False) -> Generator[
            messages.SerialisableMessage | deduplication.OUTCOME]:
    tr = TimeoutRetrier(
        seconds=settings.pipeline["op_timeout"],
        max_tries=settings.pipeline["op_tries"]
    )

    try:
        # The order of operations here matters. We should do whatever checks we can, before we
        # try to communicate with the resource.
        if should_abort and should_abort():
            return

        if conversion.handle not in conversion.scan_spec.source:
            return  # handle points outside original scan_spec source, do nothing.

        if _check and not tr.run(check, sm, conversion.handle):
            yield messages.ContentMissingMessage(
                    scan_tag=conversion.scan_spec.scan_tag,
                    handle=conversion.handle)
            # stop the generator immediately
            return

        fail_percent = settings.pipeline["processor"]["fail_percentage"]
        if (fail_percent and settings.DEBUG
                and (rand := random.randint(0, 100)) <= fail_percent):
            raise ArithmeticError(
                    "conversion failed due to inauspicious numbers:"
                    f" {rand} ≤ {fail_percent}")

        if should_abort and should_abort():
            return

        required = conversion.progress.rule.split()[0].operates_on
        if required is OutputType.AlwaysTrue:
            # Rule.try_match supplies this representation itself, and getting
            # it reads nothing, so skip opening the object trying to find its type etc.
            yield from emit_representation(conversion, True)
            return

        # Make the worker's abort check reachable from deep converters (like OCR)
        # without adding a parameter to every function in between.
        # The callable is wired in by worker.convert(); it returns True when an
        # abort command for this scan_tag has been broadcast and recorded in worker._cancelled_tags.
        token = current_abort_check.set(should_abort)
        try:
            resource = conversion.handle.follow(sm)

            if coordinate:
                match deduplication.plan_conversion(
                        conversion, resource, required):
                    case deduplication.Claimed() as claim:
                        # Before converting, so that the caller holds the lease
                        # for the whole of it and captures what it produces.
                        yield claim
                    case None:
                        pass
                    case outcome:
                        # Stored/Contended
                        # Converted elsewhere already, or being converted now.
                        yield outcome
                        return

            representation = do_conversion(
                    resource, conversion, required, tr, sm)

            yield from emit_representation(conversion, representation)
        finally:
            current_abort_check.reset(token)

    except KeyError:
        yield from handle_conversion_key_error(conversion, sm)
    except Exception as e:
        yield from handle_conversion_exception(conversion, e)


def message_received_raw(body, channel, source_manager, *, _check=True):
    yield from dispatch(
            message_received(
                    messages.ConversionMessage.from_json_object(body),
                    source_manager, _check=_check),
            (messages.ProblemMessage, ["os2ds_problems", "os2ds_checkups"]),
            (messages.ContentMissingMessage, ["os2ds_checkups", "os2ds_problems"]),
            # (messages.ContentSkippedMessage, ["os2ds_checkups", "os2ds_problems"]),
            (messages.RepresentationMessage, ["os2ds_representations"]),
            (messages.ScanSpecMessage, ["os2ds_scan_specs"]))


def do_conversion(resource, conversion, required, retrier, source_manager):  # noqa, CCR001
    configuration = conversion.scan_spec.configuration
    skip_mime_types = configuration.get("skip_mime_types", [])

    mime_type = resource.compute_type()

    # Check if we're supposed to handle images (OCR)
    if required in (OutputType.Text, OutputType.MRZ) and mime.is_one_of(
            mime_type, skip_mime_types):
        return None  # ... skip conversion

    # If we have an appropriate conversion registered, go ahead.
    if conversion_exists(resource, required):
        return retrier.run(convert, resource, required)

    else:
        # Hm, we didn't have any appropriate conversion at hand.
        # Maybe there's one in the parent hierarchy?
        for handle in conversion.handle.walk_up():
            # Where possible, we collect email headers at exploration time. They're cheap,
            # and we can store them as a hint on the mail handle. This way, we can avoid rewinding
            # and re-downloading the entire mail if we're coming from an image,
            # in a PDF, attached to an email.
            if (required == OutputType.EmailHeaders
                    and (hinted := handle.hint(required.value)) is not None):
                logger.info("Using handle.hint email headers for required output type!")
                # Doesn't really make sense to run this through retrier, so just return something
                # navigable, like convert does anyway.
                return make_navigable(hinted)

            if conversion_exists(resource := handle.follow(source_manager), required):
                logger.info(
                         "hierarchy rewound for conversion",
                         original_handle=conversion.handle,
                         rewound_handle=handle,
                         output_type=required
                )
                return retrier.run(convert, resource, required)

        # Size has no generic converter; a missing size should NOT trigger Source reinterpretation
        if required == OutputType.Size:
            return None

        # There wasn't any in the parent hierarchy. Let it run, raise a KeyError and be handled
        # by the handle_conversion_key_error function. Likely we can reinterpret as a Source.
        return retrier.run(convert, resource, required)


def emit_representation(
        conversion: messages.ConversionMessage, representation: Any):
    required = conversion.progress.rule.split()[0].operates_on

    # If the conversion also produced other values at the same
    # time, then include all of those as well; they might also be
    # useful for the rule engine
    if representation and getattr(representation, "parent", None):
        dv = {
            k.value: v
            for k, v in representation.parent.items()
            if isinstance(k, OutputType)
        }
        dv[required.value] = representation
    else:
        dv = {required.value: representation}

    logger.info(f"Required representation for {conversion.handle} is {required}")
    yield messages.RepresentationMessage(
            scan_spec=conversion.scan_spec,
            handle=conversion.handle,
            progress=conversion.progress,
            representations=encode_dict(dv))


def handle_conversion_key_error(
        conversion: messages.ConversionMessage, source_manager: SourceManager):
    try:
        derived_source = Source.from_handle(conversion.handle, source_manager)
        if derived_source:
            yield messages.replace(conversion.scan_spec,
                                   source=derived_source,
                                   progress=conversion.progress)
        else:
            # If we can't recurse any deeper, then produce an empty conversion
            # so that the matcher stage has something to work with
            # (XXX: is this always the right approach?)
            yield messages.RepresentationMessage(
                    scan_spec=conversion.scan_spec,
                    handle=conversion.handle,
                    progress=conversion.progress,
                    representations={conversion.progress.rule.split()[0].operates_on.value: None})
    except Exception as e:
        yield from handle_conversion_exception(conversion, e)


def handle_conversion_exception(
        conversion: messages.ConversionMessage, exception: Exception):
    exception_message = format_exception_message(exception, conversion)
    logger.warning(exception_message, exc_info=exception)

    yield messages.ProblemMessage(
            scan_tag=conversion.scan_spec.scan_tag,
            source=None,
            handle=conversion.handle,
            message=exception_message)


if __name__ == "__main__":
    from .run_stage import _compatibility_main  # noqa
    _compatibility_main("processor")
