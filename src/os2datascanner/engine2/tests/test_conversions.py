# Part of the OSdatascanner system, copyright © 2014-2026 Magenta ApS.
# This Source Code Form is subject to the terms of the Mozilla Public License,
# v. 2.0. If a copy of the MPL was not distributed with this file, you can
# obtain one at http://mozilla.org/MPL/2.0/.

import codecs
import pytest
import os.path

from os2datascanner.engine2.conversions.abort import current_abort_check
from os2datascanner.engine2.conversions.text.ocr import image_processor, tesseract_pymupdf
from os2datascanner.engine2.model.core import SourceManager
from os2datascanner.engine2.model.file import FilesystemHandle
from os2datascanner.engine2.conversions.types import OutputType
from os2datascanner.engine2.conversions.registry import convert


class TestEngine2Conversion:
    @classmethod
    def setup_method(cls):
        sm = SourceManager()

        here_path = os.path.dirname(__file__)
        image_handle = FilesystemHandle.make_handle(
            os.path.join(here_path, "data/ocr/good/cpr.png")
        )
        html_handle = FilesystemHandle.make_handle(
            os.path.join(here_path, "data/html/simple.html")
        )
        empty_handle = FilesystemHandle.make_handle(
            os.path.join(here_path, "data/empty_file")
        )
        html_handle_w_style_and_scripts = FilesystemHandle.make_handle(
            os.path.join(here_path, "data/html/script_and_style_in_body.html")
        )

        cls._ir = image_handle.follow(sm)
        cls._hr = html_handle.follow(sm)
        cls._er = empty_handle.follow(sm)
        cls._hr_w_style_and_scripts = html_handle_w_style_and_scripts.follow(sm)

    def test_last_modified_image_handle_not_none(self):
        # Arrange -> setup_method

        # Act
        converted = convert(self._ir, OutputType.LastModified)

        # Assert
        assert converted is not None

    def test_image_dimensions(self):
        # Arrange -> setup_method

        # Act
        converted = convert(self._ir, OutputType.ImageDimensions)

        # Assert
        assert converted == (896, 896)

    def test_fallback(self):
        # Arrange -> setup_method

        # Act
        converted = convert(self._ir, OutputType.AlwaysTrue)

        # Assert
        assert converted

    def test_dummy(self):
        with pytest.raises(KeyError):
            convert(self._ir, OutputType.NoConversions)

    def test_html(self):
        # Arrange -> setup_method

        # Act
        converted = convert(self._hr, OutputType.Text)

        # Assert
        assert converted == ("\n"
                             "        \n"
                             "            This is only a test."
                             "\n"
                             "        "
                             "\n"
                             "\n            "
                             "\n                "
                             "There's one paragraph,"
                             "\n                "
                             "and then there's the other"
                             "\n                "
                             "paragraph."
                             "\n        "
                             "\n"
                             "\n "
                             "\n"
                             "    ")

    def test_empty_html(self):
        # Arrange -> setup_method

        # Act
        converted = convert(self._er, OutputType.Text, mime_override="text/html")

        # Assert
        assert converted is None

    def test_html_with_script_and_styles_in_body(self):
        converted = convert(self._hr_w_style_and_scripts, OutputType.Text,
                            mime_override="text/html")

        # Should be there
        assert "Welcome to the Test Page" in converted
        assert "I'm a red paragraph" in converted
        assert "Another paragraph that remains" in converted

        # Shouldn't be there
        assert "script" not in converted  # script tag
        assert ".highlight" not in converted  # style tag
        assert "template tag" not in converted  # template tag
        assert "JavaScript is disabled" not in converted  # noscript tag


class TestAbortableOCR:
    def test_tesseract_pymupdf_returns_none_when_aborted_before_start(self, monkeypatch):
        """tesseract_pymupdf() must return None without spawning the OCR
        subprocess when the abort check fires."""
        def _no_run(*a, **kw):
            raise SystemExit("OCR subprocess should not be spawned when aborting")
        monkeypatch.setattr(
            "os2datascanner.engine2.conversions.text.ocr.run_custom",
            _no_run)

        token = current_abort_check.set(lambda: True)
        try:
            result = tesseract_pymupdf(b"anything", filetype="png")
            assert result is None
        finally:
            current_abort_check.reset(token)

    def test_image_processor_returns_none_when_aborted(self):
        """image_processor() must return None without reading the stream when
        the abort check is set.

        This is when cancellation happens just before the image is passed to tesseract.
        """
        token = current_abort_check.set(lambda: True)
        try:
            class _NeverReadResource:
                handle = type("handle", (), {"name": "test.png"})()

                def make_stream(self):
                    raise AssertionError("make_stream should not be called on abort")

            result = image_processor(_NeverReadResource())
            assert result is None
        finally:
            current_abort_check.reset(token)


class TestPlainTextConversion:
    DANISH_CSV = "Navn;CPR\nSøren Æblegård;111111-1118\n"

    @pytest.mark.parametrize("raw", [
        pytest.param(DANISH_CSV.encode("utf-8"), id="utf-8"),
        pytest.param(codecs.BOM_UTF8 + DANISH_CSV.encode("utf-8"), id="utf-8-bom"),
        pytest.param(DANISH_CSV.encode("cp1252"), id="cp1252"),
        pytest.param(codecs.BOM_UTF16_LE + DANISH_CSV.encode("utf-16-le"), id="utf-16-le-bom"),
        pytest.param(codecs.BOM_UTF16_BE + DANISH_CSV.encode("utf-16-be"), id="utf-16-be-bom"),
    ])
    def test_plain_text_decodes_non_utf8_csv(self, tmp_path, raw):
        path = tmp_path / "export.csv"
        path.write_bytes(raw)

        with SourceManager() as sm:
            resource = FilesystemHandle.make_handle(str(path)).follow(sm)
            assert convert(resource, OutputType.Text) == self.DANISH_CSV

    def test_plain_text_never_fails_on_undecodable_bytes(self, tmp_path):
        # 0x81 is undefined in cp1252, the last fallback
        path = tmp_path / "junk.txt"
        path.write_bytes(b"111111-1118 \x81\xff")

        with SourceManager() as sm:
            resource = FilesystemHandle.make_handle(str(path)).follow(sm)
            assert convert(resource, OutputType.Text) == "111111-1118 \ufffd\xff"
