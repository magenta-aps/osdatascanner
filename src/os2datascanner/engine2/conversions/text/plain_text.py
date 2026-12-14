# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

import codecs

from ..types import OutputType
from ..registry import conversion


@conversion(OutputType.Text, "text/plain", "text/csv", "application/csv",)
def plain_text_processor(r, **kwargs):
    """Decodes plain text of unknown encoding. Always returns text, with
    undecodable bytes replaced."""
    with r.make_stream() as t:
        raw = t.read()
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        # Notepad's "Unicode" and Excel's "Unicode Text" formats
        return raw.decode("utf-16", errors="replace")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        # Legacy Windows tools (Excel's plain CSV export, older Notepad) write
        # the ANSI code page, which is cp1252 on Danish systems
        return raw.decode("cp1252", errors="replace")
