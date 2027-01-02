from __future__ import annotations

import os
import random
import sys
import tempfile
import unittest
from io import BytesIO
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest
import yaml

from python_multipart.decoders import Base64Decoder, QuotedPrintableDecoder
from python_multipart.exceptions import (
    DecodeError,
    FileError,
    FormParserError,
    MultipartParseError,
    QuerystringParseError,
)
from python_multipart.multipart import (
    END,
    FIELD_DATA,
    BaseParser,
    Field,
    File,
    FormParser,
    MultipartParser,
    MultipartState,
    OctetStreamParser,
    QuerystringParser,
    QuerystringState,
    create_form_parser,
    parse_form,
    parse_options_header,
)

from .compat import parametrize, parametrize_class

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from typing import Any, TypedDict

    from python_multipart.multipart import FileConfig, MultipartCallbacks

    class TestParams(TypedDict):
        name: str
        test: bytes
        result: Any


# Get the current directory for our later test cases.
curr_dir = os.path.abspath(os.path.dirname(__file__))


def force_bytes(val: str | bytes) -> bytes:
    if isinstance(val, str):
        val = val.encode(sys.getfilesystemencoding())

    return val


class TestField(unittest.TestCase):
    def setUp(self) -> None:
        self.f = Field(b"foo")

    def test_name(self) -> None:
        self.assertEqual(self.f.field_name, b"foo")

    def test_data(self) -> None:
        self.f.write(b"test123")
        self.assertEqual(self.f.value, b"test123")

    def test_cache_expiration(self) -> None:
        self.f.write(b"test")
        self.assertEqual(self.f.value, b"test")
        self.f.write(b"123")
        self.assertEqual(self.f.value, b"test123")

    def test_finalize(self) -> None:
        self.f.write(b"test123")
        self.f.finalize()
        self.assertEqual(self.f.value, b"test123")

    def test_close(self) -> None:
        self.f.write(b"test123")
        self.f.close()
        self.assertEqual(self.f.value, b"test123")

    def test_from_value(self) -> None:
        f = Field.from_value(b"name", b"value")
        self.assertEqual(f.field_name, b"name")
        self.assertEqual(f.value, b"value")

        f2 = Field.from_value(b"name", None)
        self.assertEqual(f2.value, None)

    def test_equality(self) -> None:
        f1 = Field.from_value(b"name", b"value")
        f2 = Field.from_value(b"name", b"value")

        self.assertEqual(f1, f2)

    def test_equality_with_other(self) -> None:
        f = Field.from_value(b"foo", b"bar")
        self.assertFalse(f == b"foo")
        self.assertFalse(b"foo" == f)

    def test_set_none(self) -> None:
        f = Field(b"foo")
        self.assertEqual(f.value, b"")

        f.set_none()
        self.assertEqual(f.value, None)


class TestFile(unittest.TestCase):
    def setUp(self) -> None:
        self.c: FileConfig = {}
        self.d = force_bytes(tempfile.mkdtemp())
        self.f = File(b"foo.txt", config=self.c)

    def assert_data(self, data: bytes) -> None:
        f = self.f.file_object
        f.seek(0)
        self.assertEqual(f.read(), data)
        f.seek(0)
        f.truncate()

    def assert_exists(self) -> None:
        assert self.f.actual_file_name is not None
        full_path = os.path.join(self.d, self.f.actual_file_name)
        self.assertTrue(os.path.exists(full_path))

    def test_simple(self) -> None:
        self.f.write(b"foobar")
        self.assert_data(b"foobar")

    def test_invalid_write(self) -> None:
        m = Mock()
        m.write.return_value = 5
        self.f._fileobj = m
        v = self.f.write(b"foobar")
        self.assertEqual(v, 5)

    def test_file_fallback(self) -> None:
        self.c["MAX_MEMORY_FILE_SIZE"] = 1

        self.f.write(b"1")
        self.assertTrue(self.f.in_memory)
        self.assert_data(b"1")

        self.f.write(b"123")
        self.assertFalse(self.f.in_memory)
        self.assert_data(b"123")

        # Test flushing too.
        old_obj = self.f.file_object
        self.f.flush_to_disk()
        self.assertFalse(self.f.in_memory)
        self.assertIs(self.f.file_object, old_obj)

    def test_file_fallback_with_data(self) -> None:
        self.c["MAX_MEMORY_FILE_SIZE"] = 10

        self.f.write(b"1" * 10)
        self.assertTrue(self.f.in_memory)

        self.f.write(b"2" * 10)
        self.assertFalse(self.f.in_memory)

        self.assert_data(b"11111111112222222222")

    def test_file_name(self) -> None:
        # Write to this dir.
        self.c["UPLOAD_DIR"] = self.d
        self.c["MAX_MEMORY_FILE_SIZE"] = 10

        # Write.
        self.f.write(b"12345678901")
        self.assertFalse(self.f.in_memory)

        # Assert that the file exists
        self.assertIsNotNone(self.f.actual_file_name)
        self.assert_exists()

    def test_file_full_name(self) -> None:
        # Write to this dir.
        self.c["UPLOAD_DIR"] = self.d
        self.c["UPLOAD_KEEP_FILENAME"] = True
        self.c["MAX_MEMORY_FILE_SIZE"] = 10

        # Write.
        self.f.write(b"12345678901")
        self.assertFalse(self.f.in_memory)

        # Assert that the file exists
        self.assertEqual(self.f.actual_file_name, b"foo")
        self.assert_exists()

    def test_file_full_name_with_ext(self) -> None:
        self.c["UPLOAD_DIR"] = self.d
        self.c["UPLOAD_KEEP_FILENAME"] = True
        self.c["UPLOAD_KEEP_EXTENSIONS"] = True
        self.c["MAX_MEMORY_FILE_SIZE"] = 10

        # Write.
        self.f.write(b"12345678901")
        self.assertFalse(self.f.in_memory)

        # Assert that the file exists
        self.assertEqual(self.f.actual_file_name, b"foo.txt")
        self.assert_exists()

    def test_no_dir_with_extension(self) -> None:
        self.c["UPLOAD_KEEP_EXTENSIONS"] = True
        self.c["MAX_MEMORY_FILE_SIZE"] = 10

        # Write.
        self.f.write(b"12345678901")
        self.assertFalse(self.f.in_memory)

        # Assert that the file exists
        assert self.f.actual_file_name is not None
        ext = os.path.splitext(self.f.actual_file_name)[1]
        self.assertEqual(ext, b".txt")
        self.assert_exists()

    def test_invalid_dir_with_name(self) -> None:
        # Write to this dir.
        self.c["UPLOAD_DIR"] = force_bytes(os.path.join("/", "tmp", "notexisting"))
        self.c["UPLOAD_KEEP_FILENAME"] = True
        self.c["MAX_MEMORY_FILE_SIZE"] = 5

        # Write.
        with self.assertRaises(FileError):
            self.f.write(b"1234567890")

    def test_invalid_dir_no_name(self) -> None:
        # Write to this dir.
        self.c["UPLOAD_DIR"] = force_bytes(os.path.join("/", "tmp", "notexisting"))
        self.c["UPLOAD_KEEP_FILENAME"] = False
        self.c["MAX_MEMORY_FILE_SIZE"] = 5

        # Write.
        with self.assertRaises(FileError):
            self.f.write(b"1234567890")

    # TODO: test uploading two files with the same name.


class TestParseOptionsHeader(unittest.TestCase):
    def test_simple(self) -> None:
        t, p = parse_options_header("application/json")
        self.assertEqual(t, b"application/json")
        self.assertEqual(p, {})

    def test_blank(self) -> None:
        t, p = parse_options_header("")
        self.assertEqual(t, b"")
        self.assertEqual(p, {})

    def test_single_param(self) -> None:
        t, p = parse_options_header("application/json;par=val")
        self.assertEqual(t, b"application/json")
        self.assertEqual(p, {b"par": b"val"})

    def test_single_param_with_spaces(self) -> None:
        t, p = parse_options_header(b"application/json;     par=val")
        self.assertEqual(t, b"application/json")
        self.assertEqual(p, {b"par": b"val"})

    def test_tabs_around_param_are_trimmed(self) -> None:
        _, p = parse_options_header(b"application/json;\t par \t=\t val\t")
        self.assertEqual(p, {b"par": b"val"})

    def test_non_breaking_space_is_not_trimmed(self) -> None:
        _, p = parse_options_header(b"form-data; name=voil\xc3\xa0")
        self.assertEqual(p, {b"name": b"voil\xc3\xa0"})

    def test_multiple_params(self) -> None:
        t, p = parse_options_header(b"application/json;par=val;asdf=foo")
        self.assertEqual(t, b"application/json")
        self.assertEqual(p, {b"par": b"val", b"asdf": b"foo"})

    def test_content_type_with_parameters_is_normalized(self) -> None:
        t, p = parse_options_header(b"Multipart/Form-Data; boundary=abc")
        self.assertEqual(t, b"multipart/form-data")
        self.assertEqual(p, {b"boundary": b"abc"})

    def test_quoted_param(self) -> None:
        t, p = parse_options_header(b'application/json;param="quoted"')
        self.assertEqual(t, b"application/json")
        self.assertEqual(p, {b"param": b"quoted"})

    def test_quoted_param_with_semicolon(self) -> None:
        t, p = parse_options_header(b'application/json;param="quoted;with;semicolons"')
        self.assertEqual(p[b"param"], b"quoted;with;semicolons")

    def test_quoted_param_with_escapes(self) -> None:
        t, p = parse_options_header(b'application/json;param="This \\" is \\" a \\" quote"')
        self.assertEqual(p[b"param"], b'This " is " a " quote')

    def test_handles_ie6_bug(self) -> None:
        t, p = parse_options_header(b'text/plain; filename="C:\\this\\is\\a\\path\\file.txt"')

        self.assertEqual(p[b"filename"], b"file.txt")

    def test_redos_attack_header(self) -> None:
        t, p = parse_options_header(
            b'application/x-www-form-urlencoded; !="'
            b"\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\\"
        )
        # If vulnerable, this test wouldn't finish, the line above would hang
        self.assertIn(b'"\\', p[b"!"])

    def test_ignores_rfc_2231_extended_param(self) -> None:
        # RFC 7578 §4.2 forbids the RFC 5987/2231 extended syntax, so the
        # decoded `param*` value is not exposed under `param`.
        t, p = parse_options_header(b"text/plain; param*=us-ascii'en-us'encoded%20message")

        self.assertEqual(t, b"text/plain")
        self.assertEqual(p, {})

    def test_plain_param_authoritative_over_extended(self) -> None:
        # When both plain and extended forms are present, the plain one wins
        # and the extended one is ignored.
        _, p = parse_options_header(b"form-data; name=\"comment\"; name*=utf-8''other")

        self.assertEqual(p, {b"name": b"comment"})

    def test_ignores_rfc_2231_continuation_filename(self) -> None:
        _, p = parse_options_header(b'form-data; name="f"; filename*0="a"; filename*1="b.txt"')

        self.assertEqual(p, {b"name": b"f"})

    def test_ignores_oversized_rfc_2231_index(self) -> None:
        t, p = parse_options_header("text/plain; filename*" + ("1" * 4301) + "*=utf-8''x")

        self.assertEqual(t, b"text/plain")
        self.assertEqual(p, {})

    def test_ignores_mixed_rfc_2231_continuations(self) -> None:
        t, p = parse_options_header("text/plain; filename*=utf-8''a; filename*0*=utf-8''b")

        self.assertEqual(t, b"text/plain")
        self.assertEqual(p, {})

    def test_ignores_extended_param_case_insensitively(self) -> None:
        _, p = parse_options_header(b"text/plain; UPPER*=utf-8''X")

        self.assertEqual(p, {})

    def test_preserves_quoted_semicolons_and_escapes(self) -> None:
        _, p = parse_options_header(b'text/plain; a="x;y"; b="esc \\" quote"')

        self.assertEqual(p, {b"a": b"x;y", b"b": b'esc " quote'})

    def test_preserves_backslash_unquoting_order(self) -> None:
        _, p = parse_options_header(b'text/plain; q="a\\\\b"')

        self.assertEqual(p, {b"q": b"a\\b"})

    def test_quoted_pairs_do_not_change_parameter_boundaries(self) -> None:
        _, p = parse_options_header(b'form-data; name="safe\\\\"; filename="x;name=role;z"')
        self.assertEqual(p, {b"name": b"safe\\", b"filename": b"x;name=role;z"})

        _, p = parse_options_header(b'form-data; ignored\\"; name="role"')
        self.assertNotIn(b"name", p)

        _, p = parse_options_header(b'form-data; x="a\\\\"; name="comment"; y="; name=is_admin; z="')
        self.assertEqual(p.get(b"name"), b"comment")


class TestBaseParser(unittest.TestCase):
    def setUp(self) -> None:
        self.b = BaseParser()
        self.b.callbacks = {}

    def test_callbacks(self) -> None:
        called = 0

        def on_foo() -> None:
            nonlocal called
            called += 1

        def on_data(data: bytes, start: int, end: int) -> None:
            nonlocal called
            called += 1

        self.b.set_callback("foo", on_foo)  # ty: ignore[invalid-argument-type]
        self.b.callback("foo")  # ty: ignore[invalid-argument-type]
        self.assertEqual(called, 1)

        self.b.set_callback("foo", None)  # ty: ignore[invalid-argument-type]
        self.b.callback("foo")  # ty: ignore[invalid-argument-type]
        self.assertEqual(called, 1)

        self.b.set_callback("data", on_data)
        self.b.callback("data", b"", 0, 0)
        self.assertEqual(called, 1)
        self.b.callback("data", b"x", 0, 1)
        self.assertEqual(called, 2)


class TestQuerystringParser(unittest.TestCase):
    def assert_fields(self, *args: tuple[bytes, bytes], **kwargs: Any) -> None:
        if kwargs.pop("finalize", True):
            self.p.finalize()

        self.assertEqual(self.f, list(args))
        if kwargs.get("reset", True):
            self.f: list[tuple[bytes, bytes]] = []

    def setUp(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.f = []

        name_buffer: list[bytes] = []
        data_buffer: list[bytes] = []

        def on_field_name(data: bytes, start: int, end: int) -> None:
            name_buffer.append(data[start:end])

        def on_field_data(data: bytes, start: int, end: int) -> None:
            data_buffer.append(data[start:end])

        def on_field_end() -> None:
            self.f.append((b"".join(name_buffer), b"".join(data_buffer)))

            del name_buffer[:]
            del data_buffer[:]

        self.p = QuerystringParser(
            callbacks={"on_field_name": on_field_name, "on_field_data": on_field_data, "on_field_end": on_field_end}
        )

    def test_simple_querystring(self) -> None:
        self.p.write(b"foo=bar")

        self.assert_fields((b"foo", b"bar"))

    def test_no_callbacks(self) -> None:
        parser = QuerystringParser()

        self.assertEqual(parser.write(b"foo=bar"), 7)
        parser.finalize()

    def test_none_callbacks(self) -> None:
        callbacks: Any = {
            "on_field_start": None,
            "on_field_name": None,
            "on_field_data": None,
            "on_field_end": None,
            "on_end": None,
        }
        parser = QuerystringParser(callbacks)

        self.assertEqual(parser.write(b"foo=bar"), 7)
        parser.finalize()

    def test_querystring_blank_beginning(self) -> None:
        self.p.write(b"&foo=bar")

        self.assert_fields((b"foo", b"bar"))

    def test_querystring_blank_end(self) -> None:
        self.p.write(b"foo=bar&")

        self.assert_fields((b"foo", b"bar"))

    def test_querystring_trailing_bare_field_name(self) -> None:
        # A trailing bare field name (no '=') must still emit field_end on
        # finalize - otherwise the field is silently dropped.
        self.p.write(b"foo=bar&baz")

        self.assert_fields((b"foo", b"bar"), (b"baz", b""))

    def test_querystring_only_bare_field_name(self) -> None:
        self.p.write(b"foo")

        self.assert_fields((b"foo", b""))

    def test_multiple_querystring(self) -> None:
        self.p.write(b"foo=bar&asdf=baz")

        self.assert_fields((b"foo", b"bar"), (b"asdf", b"baz"))

    def test_field_start_events_across_chunks(self) -> None:
        data = b"a=1&b=&&c&=2&d=x=y&"
        chunkings = [[data[:split], data[split:]] for split in range(len(data) + 1)]
        chunkings.append([data[i : i + 1] for i in range(len(data))])
        for chunks in chunkings:
            self.reset()
            starts: list[int] = []
            self.p.set_callback("field_start", lambda: starts.append(len(self.f)))
            for chunk in chunks:
                self.assertEqual(self.p.write(chunk), len(chunk))
            self.assert_fields((b"a", b"1"), (b"b", b""), (b"c", b""), (b"", b"2"), (b"d", b"x=y"))
            self.assertEqual(starts, [0, 1, 2, 3, 4])

    def test_streaming_simple(self) -> None:
        self.p.write(b"foo=bar&")
        self.assert_fields((b"foo", b"bar"), finalize=False)

        self.p.write(b"asdf=baz")
        self.assert_fields((b"asdf", b"baz"))

    def test_streaming_break(self) -> None:
        self.p.write(b"foo=one")
        self.assert_fields(finalize=False)

        self.p.write(b"two")
        self.assert_fields(finalize=False)

        self.p.write(b"three")
        self.assert_fields(finalize=False)

        self.p.write(b"&asd")
        self.assert_fields((b"foo", b"onetwothree"), finalize=False)

        self.p.write(b"f=baz")
        self.assert_fields((b"asdf", b"baz"))

    def test_semicolon_is_data_not_a_field_separator(self) -> None:
        self.p.write(b"role=user&x=;role=admin")

        self.assert_fields((b"role", b"user"), (b"x", b";role=admin"))

    def test_too_large_field(self) -> None:
        self.p.max_size = 15

        # Note: len = 8
        self.p.write(b"foo=bar&")
        self.assert_fields((b"foo", b"bar"), finalize=False)

        # Note: len = 8, only 7 bytes processed
        self.p.write(b"a=123456")
        self.assert_fields((b"a", b"12345"))

    def test_max_size_truncates_after_separator(self) -> None:
        self.p.max_size = 4
        self.assertEqual(self.p.write(b"a=1&b=2"), 4)
        self.assert_fields((b"a", b"1"))

    def test_invalid_max_size(self) -> None:
        with self.assertRaises(ValueError):
            p = QuerystringParser(max_size=-100)

    def test_strict_parsing_pass(self) -> None:
        data = b"foo=bar&another=asdf"
        for first, last in split_all(data):
            self.reset()
            self.p.strict_parsing = True

            print(f"{first!r} / {last!r}")

            self.p.write(first)
            self.p.write(last)
            self.assert_fields((b"foo", b"bar"), (b"another", b"asdf"))

    def test_strict_parsing_fail_double_sep(self) -> None:
        data = b"foo=bar&&another=asdf"
        for first, last in split_all(data):
            self.reset()
            self.p.strict_parsing = True

            cnt = 0
            with self.assertRaises(QuerystringParseError) as cm:
                cnt += self.p.write(first)
                cnt += self.p.write(last)
                self.p.finalize()

            # The offset should occur at 8 bytes into the data (as a whole),
            # so we calculate the offset into the chunk.
            if cm is not None:
                self.assertEqual(cm.exception.offset, 8 - cnt)

    def test_double_sep(self) -> None:
        data = b"foo=bar&&another=asdf"
        for first, last in split_all(data):
            print(f" {first!r} / {last!r} ")
            self.reset()

            cnt = 0
            cnt += self.p.write(first)
            cnt += self.p.write(last)

            self.assert_fields((b"foo", b"bar"), (b"another", b"asdf"))

    def test_multiple_duplicate_separators_splits(self) -> None:
        data = b"&&&foo=bar&&&&another=asdf&&&"
        for first, last in split_all(data):
            self.reset()
            self.p.write(first)
            self.p.write(last)
            self.assert_fields((b"foo", b"bar"), (b"another", b"asdf"))

        self.reset()
        for idx in range(len(data)):
            self.p.write(data[idx : idx + 1])
        self.assert_fields((b"foo", b"bar"), (b"another", b"asdf"))

    def test_strict_parsing_fail_no_value(self) -> None:
        self.p.strict_parsing = True
        with self.assertRaises(QuerystringParseError) as cm:
            self.p.write(b"foo=bar&blank&another=asdf")

        if cm is not None:
            self.assertEqual(cm.exception.offset, 8)

    def test_success_no_value(self) -> None:
        self.p.write(b"foo=bar&blank&another=asdf")
        self.assert_fields((b"foo", b"bar"), (b"blank", b""), (b"another", b"asdf"))

    def test_repr(self) -> None:
        # Issue #29; verify we don't assert on repr()
        _ignored = repr(self.p)


class TestOctetStreamParser(unittest.TestCase):
    def setUp(self) -> None:
        self.d: list[bytes] = []
        self.started = 0
        self.finished = 0

        def on_start() -> None:
            self.started += 1

        def on_data(data: bytes, start: int, end: int) -> None:
            self.d.append(data[start:end])

        def on_end() -> None:
            self.finished += 1

        self.p = OctetStreamParser(callbacks={"on_start": on_start, "on_data": on_data, "on_end": on_end})

    def assert_data(self, data: bytes, finalize: bool = True) -> None:
        self.assertEqual(b"".join(self.d), data)
        self.d = []

    def assert_started(self, val: bool = True) -> None:
        if val:
            self.assertEqual(self.started, 1)
        else:
            self.assertEqual(self.started, 0)

    def assert_finished(self, val: bool = True) -> None:
        if val:
            self.assertEqual(self.finished, 1)
        else:
            self.assertEqual(self.finished, 0)

    def test_simple(self) -> None:
        # Assert is not started
        self.assert_started(False)

        # Write something, it should then be started + have data
        self.p.write(b"foobar")
        self.assert_started()
        self.assert_data(b"foobar")

        # Finalize, and check
        self.assert_finished(False)
        self.p.finalize()
        self.assert_finished()

    def test_multiple_chunks(self) -> None:
        self.p.write(b"foo")
        self.p.write(b"bar")
        self.p.write(b"baz")
        self.p.finalize()

        self.assert_data(b"foobarbaz")
        self.assert_finished()

    def test_max_size(self) -> None:
        self.p.max_size = 5

        self.p.write(b"0123456789")
        self.p.finalize()

        self.assert_data(b"01234")
        self.assert_finished()

    def test_invalid_max_size(self) -> None:
        with self.assertRaises(ValueError):
            q = OctetStreamParser(max_size="foo")  # ty: ignore[invalid-argument-type]


class TestBase64Decoder(unittest.TestCase):
    # Note: base64('foobar') == 'Zm9vYmFy'
    def setUp(self) -> None:
        self.f = BytesIO()
        self.d = Base64Decoder(self.f)

    def assert_data(self, data: bytes, finalize: bool = True) -> None:
        if finalize:
            self.d.finalize()

        self.f.seek(0)
        self.assertEqual(self.f.read(), data)
        self.f.seek(0)
        self.f.truncate()

    def test_simple(self) -> None:
        self.d.write(b"Zm9vYmFy")
        self.assert_data(b"foobar")

    def test_bad(self) -> None:
        with self.assertRaises(DecodeError):
            self.d.write(b"Zm9v!mFy")

    def test_split_properly(self) -> None:
        self.d.write(b"Zm9v")
        self.d.write(b"YmFy")
        self.assert_data(b"foobar")

    def test_bad_split(self) -> None:
        buff = b"Zm9v"
        for i in range(1, 4):
            first, second = buff[:i], buff[i:]

            self.setUp()
            self.d.write(first)
            self.d.write(second)
            self.assert_data(b"foo")

    def test_long_bad_split(self) -> None:
        buff = b"Zm9vYmFy"
        for i in range(5, 8):
            first, second = buff[:i], buff[i:]

            self.setUp()
            self.d.write(first)
            self.d.write(second)
            self.assert_data(b"foobar")

    def test_close_and_finalize(self) -> None:
        parser = Mock()
        f = Base64Decoder(parser)

        f.finalize()
        parser.finalize.assert_called_once_with()

        f.close()
        parser.close.assert_called_once_with()

    def test_bad_length(self) -> None:
        self.d.write(b"Zm9vYmF")  # missing ending 'y'

        with self.assertRaises(DecodeError):
            self.d.finalize()


class TestQuotedPrintableDecoder(unittest.TestCase):
    def setUp(self) -> None:
        self.f = BytesIO()
        self.d = QuotedPrintableDecoder(self.f)

    def assert_data(self, data: bytes, finalize: bool = True) -> None:
        if finalize:
            self.d.finalize()

        self.f.seek(0)
        self.assertEqual(self.f.read(), data)
        self.f.seek(0)
        self.f.truncate()

    def test_simple(self) -> None:
        self.d.write(b"foobar")
        self.assert_data(b"foobar")

    def test_with_escape(self) -> None:
        self.d.write(b"foo=3Dbar")
        self.assert_data(b"foo=bar")

    def test_with_newline_escape(self) -> None:
        self.d.write(b"foo=\r\nbar")
        self.assert_data(b"foobar")

    def test_with_only_newline_escape(self) -> None:
        self.d.write(b"foo=\nbar")
        self.assert_data(b"foobar")

    def test_with_split_escape(self) -> None:
        self.d.write(b"foo=3")
        self.d.write(b"Dbar")
        self.assert_data(b"foo=bar")

    def test_with_split_newline_escape_1(self) -> None:
        self.d.write(b"foo=\r")
        self.d.write(b"\nbar")
        self.assert_data(b"foobar")

    def test_with_split_newline_escape_2(self) -> None:
        self.d.write(b"foo=")
        self.d.write(b"\r\nbar")
        self.assert_data(b"foobar")

    def test_with_escape_before_split_escape(self) -> None:
        self.d.write(b"=41=")
        self.d.write(b"42")
        self.assert_data(b"AB")

    def test_with_trailing_double_equals(self) -> None:
        self.d.write(b"==")
        self.assert_data(b"=")

    def test_close_and_finalize(self) -> None:
        parser = Mock()
        f = QuotedPrintableDecoder(parser)

        f.finalize()
        parser.finalize.assert_called_once_with()

        f.close()
        parser.close.assert_called_once_with()

    def test_not_aligned(self) -> None:
        """
        https://github.com/andrew-d/python-multipart/issues/6
        """
        self.d.write(b"=3AX")
        self.assert_data(b":X")

        # Additional offset tests
        self.d.write(b"=3")
        self.d.write(b"AX")
        self.assert_data(b":X")

        self.d.write(b"q=3AX")
        self.assert_data(b"q:X")


# Load our list of HTTP test cases.
http_tests_dir = os.path.join(curr_dir, "test_data", "http")

# Read in all test cases and load them.
NON_PARAMETRIZED_TESTS = {"single_field_blocks"}
http_tests: list[TestParams] = []
for f in os.listdir(http_tests_dir):
    # Only load the HTTP test cases.
    fname, ext = os.path.splitext(f)
    if fname in NON_PARAMETRIZED_TESTS:
        continue

    if ext == ".http":
        # Get the YAML file and load it too.
        yaml_file = os.path.join(http_tests_dir, fname + ".yaml")

        # Load both.
        with open(os.path.join(http_tests_dir, f), "rb") as fh:
            test_data = fh.read()

        with open(yaml_file, "rb") as fy:
            yaml_data = yaml.safe_load(fy)

        http_tests.append({"name": fname, "test": test_data, "result": yaml_data})

# Datasets used for single-byte writing test.
single_byte_tests = [
    "almost_match_boundary",
    "almost_match_boundary_without_CR",
    "almost_match_boundary_without_LF",
    "almost_match_boundary_without_final_hyphen",
    "single_field_single_file",
    "preamble",
    "preamble_mime_headers",
    "crlf_dense_part_data",
    "boundary_padding",
]

EPILOGUE_TEST_HEAD = (
    "--boundary\r\n"
    'Content-Disposition: form-data; name="file"; filename="filename.txt"\r\n'
    "Content-Type: text/plain\r\n\r\n"
    "hello\r\n"
    "--boundary--"
).encode("latin-1")


def split_all(val: bytes) -> Iterator[tuple[bytes, bytes]]:
    """
    This function will split an array all possible ways.  For example:
        split_all([1,2,3,4])
    will give:
        ([1], [2,3,4]), ([1,2], [3,4]), ([1,2,3], [4])
    """
    for i in range(1, len(val)):
        yield (val[:i], val[i:])


@pytest.mark.parametrize("content_transfer_encoding", [b"base64", b"BASE64", b"Base64"])
def test_content_transfer_encoding_is_case_insensitive(content_transfer_encoding: bytes) -> None:
    data = (
        b'----boundary\r\nContent-Disposition: form-data; name="file"; filename="test.txt"\r\n'
        b"Content-Type: text/plain\r\n"
        b"Content-Transfer-Encoding: " + content_transfer_encoding + b"\r\n\r\nVGVzdA==\r\n----boundary--\r\n"
    )
    files: list[File] = []

    f = FormParser("multipart/form-data", None, files.append, boundary="--boundary")

    f.write(data)
    f.finalize()

    file = files[0]
    file.file_object.seek(0)
    assert file.file_object.read() == b"Test"


def test_finalizes_transfer_encoding_before_callback() -> None:
    data = (
        b'--b\r\nContent-Disposition: form-data; name="f"\r\n'
        b"Content-Transfer-Encoding: quoted-printable\r\n\r\n=4\r\n--b--\r\n"
    )
    values: list[bytes | None] = []
    parser = FormParser("multipart/form-data", lambda field: values.append(field.value), None, boundary=b"b")

    parser.write(data)
    parser.finalize()

    assert values == [b"=4"]


def test_parser_states_remain_enum_members() -> None:
    multipart_parser = MultipartParser(b"boundary")
    multipart_parser.write(b"--boundary--\r\n")
    multipart_parser.finalize()
    assert multipart_parser.state is MultipartState.END is END

    querystring_parser = QuerystringParser()
    querystring_parser.write(b"field=value")
    querystring_parser.finalize()
    assert querystring_parser.state is QuerystringState.FIELD_DATA is FIELD_DATA


def test_multipart_opening_boundary_max_size() -> None:
    data = b"--boundary\r\n\r\nvalue\r\n--boundary--"
    max_size = 9
    events: list[str] = []
    parser = MultipartParser(
        b"boundary",
        {"on_part_begin": lambda: events.append("begin"), "on_end": lambda: events.append("end")},
        max_size=max_size,
    )
    assert parser.write(data) == max_size
    parser.max_size = len(data)
    assert parser.write(data[max_size:]) == len(data) - max_size
    parser.finalize()
    assert events == ["begin", "end"]


def test_multipart_near_delimiter_and_padding_callbacks_and_max_size() -> None:
    payload = b"x\r\n--bX\r\n--b\rX\r\n--b-X\r\n--b\r"
    data = b"--b\r\n\r\n" + payload + b"\r\n--b \t  \r\n\r\nsecond\r\n--b--\r\n"

    def parse(chunks: list[bytes], *, max_size: int | None = None) -> list[tuple[str, bytes]]:
        events: list[tuple[str, bytes]] = []
        callbacks: MultipartCallbacks = {
            "on_part_begin": lambda: events.append(("part_begin", b"")),
            "on_part_data": lambda d, s, e: events.append(("part_data", d[s:e])),
            "on_part_end": lambda: events.append(("part_end", b"")),
            "on_headers_finished": lambda: events.append(("headers_finished", b"")),
            "on_end": lambda: events.append(("end", b"")),
        }
        parser = MultipartParser(b"b", callbacks, max_size=float("inf") if max_size is None else max_size)
        if max_size is not None:
            assert len(chunks) == 1
            assert parser.write(chunks[0]) == max_size
            parser.max_size = len(chunks[0])
            assert parser.write(chunks[0][max_size:]) == len(chunks[0]) - max_size
        else:
            for chunk in chunks:
                parser.write(chunk)
        parser.finalize()
        merged: list[tuple[str, bytes]] = []
        for name, value in events:
            if merged and value and merged[-1][0] == name:
                merged[-1] = (name, merged[-1][1] + value)
            else:
                merged.append((name, value))
        return merged

    expected = [
        ("part_begin", b""),
        ("headers_finished", b""),
        ("part_data", payload),
        ("part_end", b""),
        ("part_begin", b""),
        ("headers_finished", b""),
        ("part_data", b"second"),
        ("part_end", b""),
        ("end", b""),
    ]
    assert parse([data]) == expected
    for first, last in split_all(data):
        assert parse([first, last]) == expected
    assert parse([data[i : i + 1] for i in range(len(data))]) == expected

    # Truncate via max_size inside near-delimiter data and inside boundary padding.
    for cut in (len(b"--b\r\n\r\nx\r\n--bX\r\n--b"), len(b"--b\r\n\r\n" + payload + b"\r\n--b \t")):
        assert parse([data], max_size=cut) == expected


def test_multipart_header_value_leading_spaces_splits() -> None:
    body = (
        b"--b\r\nContent-Disposition:"
        + b" " * 50
        + b'form-data; name="a"\r\n'
        + b"X-Single: val\r\n"
        + b"X-Pad:"
        + b" " * 50
        + b"v\r\n"
        + b"X-Empty:"
        + b" " * 10
        + b"\r\n\r\nfirst\r\n--b--\r\n"
    )

    def parse(chunks: list[bytes]) -> list[tuple[bytes, bytes]]:
        headers: list[tuple[bytes, bytes]] = []
        field: list[bytes] = []
        value: list[bytes] = []

        def on_header_end() -> None:
            headers.append((b"".join(field), b"".join(value)))
            field.clear()
            value.clear()

        callbacks: MultipartCallbacks = {
            "on_header_field": lambda d, s, e: field.append(d[s:e]),
            "on_header_value": lambda d, s, e: value.append(d[s:e]),
            "on_header_end": on_header_end,
        }
        parser = MultipartParser(b"b", callbacks)
        for chunk in chunks:
            parser.write(chunk)
        parser.finalize()
        return headers

    expected = [
        (b"Content-Disposition", b'form-data; name="a"'),
        (b"X-Single", b"val"),
        (b"X-Pad", b"v"),
        (b"X-Empty", b""),
    ]
    assert parse([body]) == expected
    for first, last in split_all(body):
        assert parse([first, last]) == expected
    assert parse([body[i : i + 1] for i in range(len(body))]) == expected

    parser = MultipartParser(b"b", {})
    with pytest.raises(MultipartParseError, match="Maximum header size exceeded"):
        parser.write(b"--b\r\nX-Pad:" + b" " * 5000 + b"v\r\n\r\nx\r\n--b--\r\n")


def test_multipart_events_do_not_depend_on_chunk_boundaries() -> None:
    data = (
        b"--boundary\r\n"
        b'Content-Disposition: form-data; name="a"\r\n'
        b"X-Empty:\r\n"
        b"\r\n"
        b"first\r\n"
        b"--boundary\r\n"
        b"\r\n"
        b"second\r\n"
        b"--boundary--\r\n"
    )

    def parse(chunks: list[bytes]) -> list[tuple[str, bytes]]:
        events: list[tuple[str, bytes]] = []

        def on_data(name: str) -> Callable[[bytes, int, int], None]:
            return lambda data, start, end: events.append((name, data[start:end]))

        def on_event(name: str) -> Callable[[], None]:
            return lambda: events.append((name, b""))

        callbacks: MultipartCallbacks = {
            "on_part_begin": on_event("part_begin"),
            "on_part_data": on_data("part_data"),
            "on_part_end": on_event("part_end"),
            "on_header_begin": on_event("header_begin"),
            "on_header_field": on_data("header_field"),
            "on_header_value": on_data("header_value"),
            "on_header_end": on_event("header_end"),
            "on_headers_finished": on_event("headers_finished"),
            "on_end": on_event("end"),
        }
        parser = MultipartParser(b"boundary", callbacks)
        for chunk in chunks:
            parser.write(chunk)
        parser.finalize()

        # Merge adjacent data events, since a split can break one value into several callbacks.
        merged: list[tuple[str, bytes]] = []
        for name, value in events:
            if merged and value and merged[-1][0] == name:
                merged[-1] = (name, merged[-1][1] + value)
            else:
                merged.append((name, value))
        return merged

    expected = parse([data])
    assert expected == [
        ("part_begin", b""),
        ("header_begin", b""),
        ("header_field", b"Content-Disposition"),
        ("header_value", b'form-data; name="a"'),
        ("header_end", b""),
        ("header_begin", b""),
        ("header_field", b"X-Empty"),
        ("header_end", b""),
        ("headers_finished", b""),
        ("part_data", b"first"),
        ("part_end", b""),
        ("part_begin", b""),
        ("headers_finished", b""),
        ("part_data", b"second"),
        ("part_end", b""),
        ("end", b""),
    ]
    for i in range(1, len(data)):
        assert parse([data[:i], data[i:]]) == expected
    assert parse([data[i : i + 1] for i in range(len(data))]) == expected


@pytest.mark.parametrize(
    "config,first,second,message",
    [
        ({"MAX_FIELDS": 1}, b"a=1&", b"b=2", "Too many fields"),
        ({"MAX_FIELD_SIZE": 3}, b"lo", b"ng=1", "Field exceeded maximum size of 3 bytes"),
        ({"MAX_FIELD_SIZE": 3}, b"a=l", b"ong", "Field exceeded maximum size of 3 bytes"),
    ],
)
def test_urlencoded_field_limits(config: dict[str, int], first: bytes, second: bytes, message: str) -> None:
    parser = FormParser("application/x-www-form-urlencoded", None, None, config=config)
    parser.write(first)
    with pytest.raises(FormParserError, match=message):
        parser.write(second)


def test_urlencoded_field_limits_accept_exact_boundaries() -> None:
    fields: list[Field] = []
    parser = FormParser(
        "application/x-www-form-urlencoded", fields.append, None, config={"MAX_FIELDS": 2, "MAX_FIELD_SIZE": 3}
    )
    parser.write(b"a=12&b")
    parser.write(b"c=4")
    parser.finalize()
    assert [(field.field_name, field.value) for field in fields] == [(b"a", b"12"), (b"bc", b"4")]


def test_invalid_urlencoded_field_limit() -> None:
    with pytest.raises(ValueError, match="MAX_FIELDS must be a non-negative number"):
        FormParser("application/x-www-form-urlencoded", None, None, config={"MAX_FIELDS": -1})


@pytest.mark.parametrize(
    "config,first,second,message",
    [
        (
            {"MAX_FIELDS": 1},
            b'--b\r\nContent-Disposition: form-data; name="a"\r\n\r\n1\r\n',
            b'--b\r\nContent-Disposition: form-data; name="b"\r\n\r\n2\r\n--b--\r\n',
            "Too many fields",
        ),
        (
            {"MAX_FIELD_SIZE": 3},
            b'--b\r\nContent-Disposition: form-data; name="long"\r\n',
            b"\r\n1\r\n--b--\r\n",
            "Field exceeded maximum size of 3 bytes",
        ),
        (
            {"MAX_FIELD_SIZE": 3},
            b'--b\r\nContent-Disposition: form-data; name="a"\r\n\r\nlo',
            b"ng\r\n--b--\r\n",
            "Field exceeded maximum size of 3 bytes",
        ),
    ],
)
def test_multipart_field_limits(config: dict[str, int], first: bytes, second: bytes, message: str) -> None:
    parser = FormParser("multipart/form-data", None, None, boundary=b"b", config=config)
    parser.write(first)
    with pytest.raises(FormParserError, match=message):
        parser.write(second)


def test_multipart_field_limits_accept_exact_boundaries_and_do_not_limit_files() -> None:
    fields: list[Field] = []
    files: list[File] = []
    parser = FormParser(
        "multipart/form-data", fields.append, files.append, boundary=b"b", config={"MAX_FIELDS": 2, "MAX_FIELD_SIZE": 3}
    )
    body = (
        b'--b\r\nContent-Disposition: form-data; name="a"\r\n\r\n12\r\n'
        b'--b\r\nContent-Disposition: form-data; name="bc"\r\n\r\n4\r\n'
        b'--b\r\nContent-Disposition: form-data; name="upload"; filename="f.txt"\r\n\r\n0123456789\r\n'
        b"--b--\r\n"
    )
    parser.write(body)
    parser.finalize()
    assert [(field.field_name, field.value) for field in fields] == [(b"a", b"12"), (b"bc", b"4")]
    assert len(files) == 1
    files[0].file_object.seek(0)
    assert files[0].file_object.read() == b"0123456789"
    files[0].close()


def test_invalid_multipart_field_limit() -> None:
    with pytest.raises(ValueError, match="MAX_FIELD_SIZE must be a non-negative number"):
        FormParser("multipart/form-data", None, None, boundary=b"b", config={"MAX_FIELD_SIZE": -1})


@parametrize_class
class TestFormParser(unittest.TestCase):
    def make(self, boundary: str | bytes, config: dict[str, Any] = {}) -> None:
        self.ended = False
        self.files: list[File] = []
        self.fields: list[Field] = []

        def on_field(f: Field) -> None:
            self.fields.append(f)

        def on_file(f: File) -> None:
            self.files.append(f)

        def on_end() -> None:
            self.ended = True

        # Get a form-parser instance.
        self.f = FormParser("multipart/form-data", on_field, on_file, on_end, boundary=boundary, config=config)

    def assert_file_data(self, f: File, data: bytes) -> None:
        o = f.file_object
        o.seek(0)
        file_data = o.read()
        self.assertEqual(file_data, data)

    def assert_file(self, field_name: bytes, file_name: bytes, content_type: str | None, data: bytes) -> None:
        # Find this file.
        found = None
        for f in self.files:
            if f.field_name == field_name:
                found = f
                break

        # Assert that we found it.
        self.assertIsNotNone(found)
        assert found is not None

        self.assertEqual(found.content_type, content_type)

        try:
            # Assert about this file.
            self.assert_file_data(found, data)
            self.assertEqual(found.file_name, file_name)

            # Remove it from our list.
            self.files.remove(found)
        finally:
            # Close our file
            found.close()

    def assert_field(self, name: bytes, value: bytes) -> None:
        # Find this field in our fields list.
        found = None
        for f in self.fields:
            if f.field_name == name:
                found = f
                break

        # Assert that it exists and matches.
        self.assertIsNotNone(found)
        assert found is not None  # typing
        self.assertEqual(value, found.value)

        # Remove it for future iterations.
        self.fields.remove(found)

    @parametrize("param", http_tests)
    def test_http(self, param: TestParams) -> None:
        # Firstly, create our parser with the given boundary.
        boundary = param["result"]["boundary"]
        if isinstance(boundary, str):
            boundary = boundary.encode("latin-1")
        self.make(boundary)

        # Now, we feed the parser with data.
        exc = None
        try:
            processed = self.f.write(param["test"])
            self.f.finalize()
        except MultipartParseError as err:
            processed = 0
            exc = err

        # print(repr(param))
        # print("")
        # print(repr(self.fields))
        # print(repr(self.files))

        # Do we expect an error?
        if "error" in param["result"]["expected"]:
            self.assertIsNotNone(exc)
            assert exc is not None
            self.assertEqual(param["result"]["expected"]["error"], exc.offset)
            return

        # No error!
        self.assertEqual(processed, len(param["test"]), param["name"])

        # Assert that the parser gave us the appropriate fields/files.
        for e in param["result"]["expected"]:
            # Get our type and name.
            type = e["type"]
            name = e["name"].encode("latin-1")

            if type == "field":
                self.assert_field(name, e["data"])

            elif type == "file":
                self.assert_file(name, e["file_name"].encode("latin-1"), e["content_type"], e["data"])

            else:
                assert False

    def test_random_splitting(self) -> None:
        """
        This test runs a simple multipart body with one field and one file
        through every possible split.
        """
        # Load test data.
        test_file = "single_field_single_file.http"
        with open(os.path.join(http_tests_dir, test_file), "rb") as f:
            test_data = f.read()

        # We split the file through all cases.
        for first, last in split_all(test_data):
            # Create form parser.
            self.make("boundary")

            # Feed with data in 2 chunks.
            i = 0
            i += self.f.write(first)
            i += self.f.write(last)
            self.f.finalize()

            # Assert we processed everything.
            self.assertEqual(i, len(test_data))

            # Assert that our file and field are here.
            self.assert_field(b"field", b"test1")
            self.assert_file(b"file", b"file.txt", "text/plain", b"test2")

    def test_upload_delete_tmp_config(self) -> None:
        with tempfile.TemporaryDirectory() as upload_dir:
            self.make(
                "----WebKitFormBoundary5BZGOJCWtXGYC9HW",
                config={"UPLOAD_DIR": upload_dir, "UPLOAD_DELETE_TMP": False, "MAX_MEMORY_FILE_SIZE": 1},
            )

            test_file = "single_file.http"
            with open(os.path.join(http_tests_dir, test_file), "rb") as f:
                test_data = f.read()

            self.f.write(test_data)
            self.f.finalize()

            self.assertEqual(len(self.files), 1)
            uploaded_file = self.files[0]
            assert uploaded_file.actual_file_name is not None
            actual_file_name = uploaded_file.actual_file_name.decode(sys.getfilesystemencoding())
            uploaded_file.close()

            try:
                self.assertTrue(os.path.exists(actual_file_name))
            finally:
                os.unlink(actual_file_name)

    @parametrize("param", [t for t in http_tests if t["name"] in single_byte_tests])
    def test_feed_single_bytes(self, param: TestParams) -> None:
        """
        This test parses multipart bodies 1 byte at a time.
        """
        # Load test data.
        test_file = param["name"] + ".http"
        boundary = param["result"]["boundary"]
        with open(os.path.join(http_tests_dir, test_file), "rb") as f:
            test_data = f.read()

        # Create form parser.
        self.make(boundary)

        # Write all bytes.
        # NOTE: Can't simply do `for b in test_data`, since that gives
        # an integer when iterating over a bytes object on Python 3.
        i = 0
        for x in range(len(test_data)):
            b = test_data[x : x + 1]
            i += self.f.write(b)

        self.f.finalize()

        # Assert we processed everything.
        self.assertEqual(i, len(test_data))

        # Assert that the parser gave us the appropriate fields/files.
        for e in param["result"]["expected"]:
            # Get our type and name.
            type = e["type"]
            name = e["name"].encode("latin-1")

            if type == "field":
                self.assert_field(name, e["data"])

            elif type == "file":
                self.assert_file(name, e["file_name"].encode("latin-1"), e["content_type"], e["data"])

            else:
                assert False

    def test_feed_blocks(self) -> None:
        """
        This test parses a simple multipart body 1 byte at a time.
        """
        # Load test data.
        test_file = "single_field_blocks.http"
        with open(os.path.join(http_tests_dir, test_file), "rb") as f:
            test_data = f.read()

        for c in range(1, len(test_data) + 1):
            # Skip first `d` bytes - not interesting
            for d in range(c):
                # Create form parser.
                self.make("boundary")
                # Skip
                i = 0
                self.f.write(test_data[:d])
                i += d
                for x in range(d, len(test_data), c):
                    # Write a chunk to achieve condition
                    #     `i == data_length - 1`
                    # in boundary search loop (multipatr.py:1302)
                    b = test_data[x : x + c]
                    i += self.f.write(b)

                self.f.finalize()

                # Assert we processed everything.
                self.assertEqual(i, len(test_data))

                # Assert that our field is here.
                self.assert_field(b"field", b"0123456789ABCDEFGHIJ0123456789ABCDEFGHIJ")

    def test_file_content_type_header(self) -> None:
        """
        This test checks the content-type for a file part is passed on.
        """
        # Load test data.
        test_file = "header_with_number.http"
        with open(os.path.join(http_tests_dir, test_file), "rb") as f:
            test_data = f.read()

        expected_content_type = "text/plain; charset=utf-8"

        # Create form parser.
        self.make(boundary="b8825ae386be4fdc9644d87e392caad3")
        self.f.write(test_data)
        self.f.finalize()

        # Assert that our field is here.
        self.assertEqual(1, len(self.files))
        actual_content_type = self.files[0].content_type
        self.assertEqual(actual_content_type, expected_content_type)

    def test_field_content_type_header(self) -> None:
        """
        This test checks content-tpye for a field part are read and passed.
        """
        # Load test data.
        test_file = "single_field.http"
        with open(os.path.join(http_tests_dir, test_file), "rb") as f:
            test_data = f.read()

        expected_content_type = None

        # Create form parser.
        self.make(boundary="----WebKitFormBoundaryTkr3kCBQlBe1nrhc")
        self.f.write(test_data)
        self.f.finalize()

        # Assert that our field is here.
        self.assertEqual(1, len(self.fields))
        actual_content_type = self.fields[0].content_type
        self.assertEqual(actual_content_type, expected_content_type)

    def test_request_body_fuzz(self) -> None:
        """
        This test randomly fuzzes the request body to ensure that no strange
        exceptions are raised and we don't end up in a strange state.  The
        fuzzing consists of randomly doing one of the following:
            - Adding a random byte at a random offset
            - Randomly deleting a single byte
            - Randomly swapping two bytes
        """
        # Load test data.
        test_file = "single_field_single_file.http"
        with open(os.path.join(http_tests_dir, test_file), "rb") as f:
            test_data = f.read()

        iterations = 1000
        successes = 0
        failures = 0
        exceptions = 0

        print("Running %d iterations of fuzz testing:" % (iterations,))
        for i in range(iterations):
            # Create a bytearray to mutate.
            fuzz_data = bytearray(test_data)

            # Pick what we're supposed to do.
            choice = random.choice([1, 2, 3])
            if choice == 1:
                # Add a random byte.
                i = random.randrange(len(test_data))
                b = random.randrange(256)

                fuzz_data.insert(i, b)
                msg = "Inserting byte %r at offset %d" % (b, i)

            elif choice == 2:
                # Remove a random byte.
                i = random.randrange(len(test_data))
                del fuzz_data[i]

                msg = "Deleting byte at offset %d" % (i,)

            elif choice == 3:
                # Swap two bytes.
                i = random.randrange(len(test_data) - 1)
                fuzz_data[i], fuzz_data[i + 1] = fuzz_data[i + 1], fuzz_data[i]

                msg = "Swapping bytes %d and %d" % (i, i + 1)

            # Print message, so if this crashes, we can inspect the output.
            print("  " + msg)

            # Create form parser.
            self.make("boundary")

            # Feed with data, and ignore form parser exceptions.
            i = 0
            try:
                i = self.f.write(bytes(fuzz_data))
                self.f.finalize()
            except FormParserError:
                exceptions += 1
            else:
                if i == len(fuzz_data):
                    successes += 1
                else:
                    failures += 1

        print("--------------------------------------------------")
        print("Successes:  %d" % (successes,))
        print("Failures:   %d" % (failures,))
        print("Exceptions: %d" % (exceptions,))

    def test_request_body_fuzz_random_data(self) -> None:
        """
        This test will fuzz the multipart parser with some number of iterations
        of randomly-generated data.
        """
        iterations = 1000
        successes = 0
        failures = 0
        exceptions = 0

        print("Running %d iterations of fuzz testing:" % (iterations,))
        for i in range(iterations):
            data_size = random.randrange(100, 4096)
            data = os.urandom(data_size)
            print("  Testing with %d random bytes..." % (data_size,))

            # Create form parser.
            self.make("boundary")

            # Feed with data, and ignore form parser exceptions.
            i = 0
            try:
                i = self.f.write(bytes(data))
                self.f.finalize()
            except FormParserError:
                exceptions += 1
            else:
                if i == len(data):
                    successes += 1
                else:
                    failures += 1

        print("--------------------------------------------------")
        print("Successes:  %d" % (successes,))
        print("Failures:   %d" % (failures,))
        print("Exceptions: %d" % (exceptions,))

    def test_bad_start_boundary(self) -> None:
        self.make("boundary")
        data = b"--boundary\rfoobar"
        with self.assertRaises(MultipartParseError):
            self.f.write(data)

        self.make("boundary")
        data = b"--boundaryfoobar"
        with self.assertRaises(MultipartParseError):
            self.f.write(data)

        self.make("boundary")
        data = b"--Boundary\r\nfoobar"
        with self.assertRaisesRegex(
            MultipartParseError, "Expected boundary character {!r}, got {!r}".format(b"b"[0], b"B"[0])
        ):
            self.f.write(data)

    def test_preamble_is_ignored(self) -> None:
        self.make("boundary")
        data = (
            b"MIME-Version: 1.0\r\n"
            b'Content-Type: multipart/form-data; boundary="boundary"\r\n'
            b"\r\n"
            b"--boundary\r\n"
            b'Content-Disposition: form-data; name="field"\r\n'
            b"\r\n"
            b"value\r\n"
            b"--boundary--\r\n"
        )
        self.f.write(data)
        self.f.finalize()
        self.assert_field(b"field", b"value")

    def test_preamble_split_across_writes(self) -> None:
        self.make("boundary")
        data = (
            b"preamble text\r\n"
            b"--boundary\r\n"
            b'Content-Disposition: form-data; name="field"\r\n'
            b"\r\n"
            b"value\r\n"
            b"--boundary--\r\n"
        )
        for b in data:
            self.f.write(bytes([b]))
        self.f.finalize()
        self.assert_field(b"field", b"value")

    def test_finalize_raises_when_no_boundary_found(self) -> None:
        self.make("boundary")
        self.f.write(b"this is not a multipart body at all")
        with self.assertRaises(MultipartParseError):
            self.f.finalize()

    def test_preamble_skips_boundary_false_positive(self) -> None:
        self.make("boundary")
        data = (
            b"preamble line one\r\n"
            b"--boundaryX is not a real delimiter\r\n"
            b"--boundary\r\n"
            b'Content-Disposition: form-data; name="field"\r\n'
            b"\r\n"
            b"value\r\n"
            b"--boundary--\r\n"
        )
        self.f.write(data)
        self.f.finalize()
        self.assert_field(b"field", b"value")

    def test_preamble_skips_cr_without_lf_false_positive(self) -> None:
        self.make("boundary")
        data = (
            b"preamble\r\n"
            b"--boundary\rfoo\r\n"
            b"--boundary\r\n"
            b'Content-Disposition: form-data; name="field"\r\n'
            b"\r\n"
            b"value\r\n"
            b"--boundary--\r\n"
        )
        self.f.write(data)
        self.f.finalize()
        self.assert_field(b"field", b"value")

    def test_preamble_skips_hyphen_without_hyphen_false_positive(self) -> None:
        self.make("boundary")
        data = (
            b"preamble\r\n"
            b"--boundary-X\r\n"
            b"--boundary\r\n"
            b'Content-Disposition: form-data; name="field"\r\n'
            b"\r\n"
            b"value\r\n"
            b"--boundary--\r\n"
        )
        self.f.write(data)
        self.f.finalize()
        self.assert_field(b"field", b"value")

    def test_preamble_false_positive_before_real_delimiter(self) -> None:
        for trailer in (b"X", b"\rX", b"-X", b"\r", b"-"):
            with self.subTest(trailer=trailer):
                data = (
                    b"preamble\r\n--boundary" + trailer + b"\r\n--boundary\r\n"
                    b'Content-Disposition: form-data; name="field"\r\n'
                    b"\r\n"
                    b"value\r\n"
                    b"--boundary--\r\n"
                )
                self.make("boundary")
                self.f.write(data)
                self.f.finalize()
                self.assert_field(b"field", b"value")

                self.make("boundary")
                for idx in range(len(data)):
                    self.f.write(data[idx : idx + 1])
                self.f.finalize()
                self.assert_field(b"field", b"value")

    def test_preamble_followed_by_close_boundary(self) -> None:
        events: list[str] = []
        parser = MultipartParser(
            b"boundary",
            {
                "on_part_begin": lambda: events.append("part_begin"),
                "on_part_end": lambda: events.append("part_end"),
                "on_end": lambda: events.append("end"),
            },
        )
        parser.write(b"preamble text\r\n--boundary--\r\n")
        parser.finalize()
        self.assertEqual(events, ["end"])

    def test_opening_boundary_transport_padding(self) -> None:
        for data in (
            b'--b \t \r\nContent-Disposition: form-data; name="field"\r\n\r\nvalue\r\n--b--\r\n',
            b'info\r\n--b \tX\r\n--b \t \r\nContent-Disposition: form-data; name="field"\r\n\r\nvalue\r\n--b--\r\n',
        ):
            with self.subTest(data=data):
                self.make("b")
                self.f.write(data)
                self.f.finalize()
                self.assert_field(b"field", b"value")

                for first, last in split_all(data):
                    self.make("b")
                    self.f.write(first)
                    self.f.write(last)
                    self.f.finalize()
                    self.assert_field(b"field", b"value")

                self.make("b")
                for idx in range(len(data)):
                    self.f.write(data[idx : idx + 1])
                self.f.finalize()
                self.assert_field(b"field", b"value")

        self.make("b")
        with self.assertRaisesRegex(MultipartParseError, "after boundary padding"):
            self.f.write(b"--b x\r\n")

    def test_header_only_multipart_part_does_not_swallow_next_part(self) -> None:
        bodies = [
            (
                b"--XX\r\n"
                b'Content-Disposition: form-data; name="avatar"; filename="avatar.gif"\r\n'
                b"\r\n"
                b"--XX\r\n"
                b'Content-Disposition: form-data; name="bio"\r\n'
                b"\r\n"
                b"<?php x ?>\r\n"
                b"--XX--\r\n",
                [(b"bio", b"<?php x ?>")],
                [(b"avatar", b"avatar.gif", b"")],
            ),
            (
                b"--XX\r\n"
                b'Content-Disposition: form-data; name="a"\r\n'
                b"\r\n"
                b"--XX \t\r\n"
                b'Content-Disposition: form-data; name="b"\r\n'
                b"\r\n"
                b"hi\r\n"
                b"--XX--\r\n",
                [(b"a", b""), (b"b", b"hi")],
                [],
            ),
            (b'--XX\r\nContent-Disposition: form-data; name="only"\r\n\r\n--XX--\r\n', [(b"only", b"")], []),
        ]
        for body, expected_fields, expected_files in bodies:
            for chunks in (
                [body],
                *([first, last] for first, last in split_all(body)),
                [body[i : i + 1] for i in range(len(body))],
            ):
                self.make("XX")
                for chunk in chunks:
                    self.f.write(chunk)
                self.f.finalize()
                for name, value in expected_fields:
                    self.assert_field(name, value)
                for field_name, file_name, data in expected_files:
                    self.assert_file(field_name, file_name, None, data)
                self.assertEqual(self.fields, [])
                self.assertEqual(self.files, [])

    def test_part_data_starting_with_near_delimiter_is_preserved(self) -> None:
        for payload in (b"-hello", b"--Xfoo", b"--XXfoo", b"--XX\rfoo", b"--XX-foo", b"--XX\r"):
            body = b'--XX\r\nContent-Disposition: form-data; name="note"\r\n\r\n' + payload + b"\r\n--XX--\r\n"
            for chunks in (
                [body],
                *([first, last] for first, last in split_all(body)),
                [body[i : i + 1] for i in range(len(body))],
            ):
                self.make("XX")
                for chunk in chunks:
                    self.f.write(chunk)
                self.f.finalize()
                self.assert_field(b"note", payload)
                self.assertEqual(self.fields, [])

    def test_preamble_after_leading_crlf_ignores_midline_hyphens_and_delimiters(self) -> None:
        data = (
            b"\r\n"
            b"MIME-Version: 1.0\r\n"
            b"x--b\r\n"
            b'Content-Disposition: form-data; name="evil"\r\n\r\nEVIL\r\n'
            b"x--b--\r\n"
            b"--b\r\n"
            b'Content-Disposition: form-data; name="safe"\r\n\r\nSAFE\r\n'
            b"--b--\r\n"
        )
        self.make("b")
        self.f.write(data)
        self.f.finalize()
        self.assert_field(b"safe", b"SAFE")
        self.assertEqual(self.fields, [])

        for first, last in split_all(data):
            self.make("b")
            self.f.write(first)
            self.f.write(last)
            self.f.finalize()
            self.assert_field(b"safe", b"SAFE")
            self.assertEqual(self.fields, [])

        self.make("b")
        for idx in range(len(data)):
            self.f.write(data[idx : idx + 1])
        self.f.finalize()
        self.assert_field(b"safe", b"SAFE")
        self.assertEqual(self.fields, [])

    def test_multipart_header_count_limit(self) -> None:
        self.make("poc")
        payload = b'--poc\r\nContent-Disposition: form-data; name="x"\r\n' + (b"X-A: 1\r\n" * 8)
        with self.assertRaisesRegex(MultipartParseError, "Maximum header count exceeded"):
            self.f.write(payload)

    def test_multipart_header_size_limit(self) -> None:
        self.make("poc")
        payload = b'--poc\r\nContent-Disposition: form-data; name="x"\r\n' + b"X-A: " + (b"a" * (4096 + 124))
        with self.assertRaisesRegex(MultipartParseError, "Maximum header size exceeded"):
            self.f.write(payload)

    def test_multipart_bare_lf_in_header_value(self) -> None:
        body = (
            b"--b\r\n"
            b'Content-Disposition: form-data; name="safe"\n'
            b'Content-Disposition: form-data; name="role"\r\n'
            b"\r\n"
            b"admin\r\n"
            b"--b--\r\n"
        )
        lf_offset = body.index(b"\n", body.index(b"Content-Disposition"))

        self.make("b")
        with self.assertRaisesRegex(MultipartParseError, "Found bare LF in header value") as cm:
            self.f.write(body)
        self.assertEqual(cm.exception.offset, lf_offset)

        for first, last in split_all(body):
            self.make("b")
            with self.assertRaisesRegex(MultipartParseError, "Found bare LF in header value"):
                self.f.write(first)
                self.f.write(last)

        self.make("b")
        with self.assertRaisesRegex(MultipartParseError, "Found bare LF in header value"):
            for idx in range(len(body)):
                self.f.write(body[idx : idx + 1])

        self.make("b")
        with self.assertRaisesRegex(MultipartParseError, "Found bare LF in header value"):
            self.f.write(b"--b\r\nContent-Disposition:\nform-data\r\n\r\nx\r\n--b--\r\n")

    @parametrize("rest", [b"x", b"\rx", b"   \tx"])
    def test_multipart_boundary_padding_without_crlf(self, rest: bytes) -> None:
        self.make("poc")
        prefix = b'--poc\r\nContent-Disposition: form-data; name="a"\r\n\r\nfirst\r\n--poc '
        with self.assertRaisesRegex(MultipartParseError, "after boundary padding") as cm:
            self.f.write(prefix + rest)
        self.assertEqual(cm.exception.offset, len(prefix) + rest.index(b"x"))

    def test_multipart_boundary_padding_splits(self) -> None:
        body = (
            b'--b\r\nContent-Disposition: form-data; name="a"\r\n\r\nfirst\r\n'
            b'--b \t  \t\r\nContent-Disposition: form-data; name="b"\r\n\r\nsecond\r\n--b--\r\n'
        )
        for first, last in split_all(body):
            self.make("b")
            self.f.write(first)
            self.f.write(last)
            self.f.finalize()
            self.assert_field(b"a", b"first")
            self.assert_field(b"b", b"second")

        self.make("b")
        for idx in range(len(body)):
            self.f.write(body[idx : idx + 1])
        self.f.finalize()
        self.assert_field(b"a", b"first")
        self.assert_field(b"b", b"second")

    def test_multipart_near_delimiter_part_data_splits(self) -> None:
        payload = b"start\r\n--bX\r\n--b\rX\r\n--b-X\r\n--b\r"
        body = (
            b'--b\r\nContent-Disposition: form-data; name="a"\r\n\r\n'
            + payload
            + b'\r\n--b\r\nContent-Disposition: form-data; name="c"\r\n\r\n'
            + b"\r\n--bX\r\n--b-X"
            + b"\r\n--b--\r\n"
        )
        for first, last in split_all(body):
            self.make("b")
            self.f.write(first)
            self.f.write(last)
            self.f.finalize()
            self.assert_field(b"a", payload)
            self.assert_field(b"c", b"\r\n--bX\r\n--b-X")

        self.make("b")
        for idx in range(len(body)):
            self.f.write(body[idx : idx + 1])
        self.f.finalize()
        self.assert_field(b"a", payload)
        self.assert_field(b"c", b"\r\n--bX\r\n--b-X")

    def test_octet_stream(self) -> None:
        files: list[File] = []

        def on_file(f: File) -> None:
            files.append(f)

        on_field = Mock()
        on_end = Mock()

        f = FormParser("application/octet-stream", on_field, on_file, on_end=on_end, file_name=b"foo.txt")
        self.assertTrue(isinstance(f.parser, OctetStreamParser))

        f.write(b"test")
        f.write(b"1234")
        f.finalize()

        # Assert that we only received a single file, with the right data, and that we're done.
        self.assertFalse(on_field.called)
        self.assertEqual(len(files), 1)
        self.assert_file_data(files[0], b"test1234")
        self.assertTrue(on_end.called)

    def test_querystring(self) -> None:
        fields: list[Field] = []

        def on_field(f: Field) -> None:
            fields.append(f)

        on_file = Mock()
        on_end = Mock()

        def simple_test(f: FormParser) -> None:
            # Reset tracking.
            del fields[:]
            on_file.reset_mock()
            on_end.reset_mock()

            # Write test data.
            f.write(b"foo=bar")
            f.write(b"&test=asdf")
            f.finalize()

            # Assert we only received 2 fields...
            self.assertFalse(on_file.called)
            self.assertEqual(len(fields), 2)

            # ...assert that we have the correct data...
            self.assertEqual(fields[0].field_name, b"foo")
            self.assertEqual(fields[0].value, b"bar")

            self.assertEqual(fields[1].field_name, b"test")
            self.assertEqual(fields[1].value, b"asdf")

            # ... and assert that we've finished.
            self.assertTrue(on_end.called)

        f = FormParser("application/x-www-form-urlencoded", on_field, on_file, on_end=on_end)
        self.assertTrue(isinstance(f.parser, QuerystringParser))
        simple_test(f)

        f = FormParser("application/x-url-encoded", on_field, on_file, on_end=on_end)
        self.assertTrue(isinstance(f.parser, QuerystringParser))
        simple_test(f)

    def test_close_methods(self) -> None:
        parser = Mock()
        f = FormParser("application/x-url-encoded", None, None)
        f.parser = parser

        f.finalize()
        parser.finalize.assert_called_once_with()

        f.close()
        parser.close.assert_called_once_with()

    def test_bad_content_type(self) -> None:
        # We should raise a ValueError for a bad Content-Type
        with self.assertRaises(ValueError):
            f = FormParser("application/bad", None, None)

    def test_no_boundary_given(self) -> None:
        # We should raise a FormParserError when parsing a multipart message
        # without a boundary.
        with self.assertRaises(FormParserError):
            f = FormParser("multipart/form-data", None, None)

    def test_bad_content_transfer_encoding(self) -> None:
        data = (
            b'----boundary\r\nContent-Disposition: form-data; name="file"; filename="test.txt"\r\n'
            b"Content-Type: text/plain\r\n"
            b"Content-Transfer-Encoding: badstuff\r\n\r\n"
            b"Test\r\n----boundary--\r\n"
        )

        files: list[File] = []

        def on_file(f: File) -> None:
            files.append(f)

        on_field = Mock()
        on_end = Mock()

        # Test with erroring.
        config = {"UPLOAD_ERROR_ON_BAD_CTE": True}
        f = FormParser("multipart/form-data", on_field, on_file, on_end=on_end, boundary="--boundary", config=config)

        with self.assertRaises(FormParserError):
            f.write(data)
            f.finalize()

        # Test without erroring.
        config = {"UPLOAD_ERROR_ON_BAD_CTE": False}
        f = FormParser("multipart/form-data", on_field, on_file, on_end=on_end, boundary="--boundary", config=config)

        f.write(data)
        f.finalize()
        self.assert_file_data(files[0], b"Test")

    def test_bad_content_disposition(self) -> None:
        # Field name is required per RFC 7578 §4.2.
        data = (
            b"----boundary\r\n"
            b"Content-Disposition: form-data;\r\n"
            b"Content-Type: text/plain\r\n"
            b"\r\n"
            b"Test\r\n"
            b"----boundary--\r\n"
        )

        on_field = Mock()
        on_file = Mock()

        f = FormParser("multipart/form-data", on_field, on_file, boundary="--boundary")

        with self.assertRaisesRegex(FormParserError, "Field name not found in Content-Disposition"):
            f.write(data)
            f.finalize()

    def test_handles_None_fields(self) -> None:
        fields: list[Field] = []

        def on_field(f: Field) -> None:
            fields.append(f)

        on_file = Mock()
        on_end = Mock()

        f = FormParser("application/x-www-form-urlencoded", on_field, on_file, on_end=on_end)
        f.write(b"foo=bar&another&baz=asdf")
        f.finalize()

        self.assertEqual(fields[0].field_name, b"foo")
        self.assertEqual(fields[0].value, b"bar")

        self.assertEqual(fields[1].field_name, b"another")
        self.assertEqual(fields[1].value, None)

        self.assertEqual(fields[2].field_name, b"baz")
        self.assertEqual(fields[2].value, b"asdf")

    @parametrize(
        "chunks",
        [
            [
                b"\r\nignored preamble\r\n"
                + (
                    b"--boundary\r\n"
                    b'Content-Disposition: form-data; name="file"; filename="filename.txt"\r\n'
                    b"Content-Type: text/plain\r\n\r\n"
                    b"hello\r\n"
                    b"--boundary--"
                )
            ],
            [
                b"\r\n" * 5_000_000
                + (
                    b"--boundary\r\n"
                    b'Content-Disposition: form-data; name="file"; filename="filename.txt"\r\n'
                    b"Content-Type: text/plain\r\n\r\n"
                    b"hello\r\n"
                    b"--boundary--"
                )
            ],
            [
                b"\r\n" * 5_000_000,
                (
                    b"--boundary\r\n"
                    b'Content-Disposition: form-data; name="file"; filename="filename.txt"\r\n'
                    b"Content-Type: text/plain\r\n\r\n"
                    b"hello\r\n"
                    b"--boundary--"
                ),
            ],
        ],
    )
    def test_multipart_parser_preamble_before_first_boundary(self, chunks: list[bytes]) -> None:
        """Parser must not hang or blow up on a preamble before the first boundary."""

        files: list[File] = []

        def on_file(f: File) -> None:
            files.append(f)

        f = FormParser("multipart/form-data", on_field=Mock(), on_file=on_file, boundary="boundary")
        for chunk in chunks:
            f.write(chunk)

        assert len(files) == 1
        self.assert_file_data(files[0], b"hello")

    def test_multipart_parser_data_after_last_boundary(self) -> None:
        """Parser must short-circuit on arbitrary epilogue data after the closing boundary (no O(N) scan)."""
        num = 50_000_000
        data = (
            "--boundary\r\n"
            'Content-Disposition: form-data; name="file"; filename="filename.txt"\r\n'
            "Content-Type: text/plain\r\n\r\n"
            "hello\r\n"
            "--boundary--" + "-" * num + "\r\n"
        )

        files: list[File] = []

        def on_file(f: File) -> None:
            files.append(f)

        f = FormParser("multipart/form-data", on_field=Mock(), on_file=on_file, boundary="boundary")
        f.write(data.encode("latin-1"))

    @parametrize(
        "chunks",
        [
            [EPILOGUE_TEST_HEAD + b"\r\n"],
            [EPILOGUE_TEST_HEAD + b"\r", b"\n"],
            [EPILOGUE_TEST_HEAD, b"\r\n"],
            [EPILOGUE_TEST_HEAD + b"\r\n--boundary\r\nthis is not a valid header\r\n\r\nnot a real part"],
        ],
    )
    def test_multipart_parser_ignores_epilogue(self, chunks: list[bytes]) -> None:
        """Epilogue data after the closing boundary must be ignored.

        Covers both the single-chunk case and the case where trailing CRLF is split across `write()` calls.
        The final case asserts that epilogue bytes are not parsed or validated.
        """
        files: list[File] = []

        def on_file(f: File) -> None:
            files.append(f)

        f = FormParser("multipart/form-data", on_field=Mock(), on_file=on_file, boundary="boundary")
        for chunk in chunks:
            f.write(chunk)

        assert len(files) == 1
        self.assert_file_data(files[0], b"hello")

    def test_max_size_multipart(self) -> None:
        # Load test data.
        test_file = "single_field_single_file.http"
        with open(os.path.join(http_tests_dir, test_file), "rb") as f:
            test_data = f.read()

        # Create form parser.
        self.make("boundary")

        # Set the maximum length that we can process to be halfway through the
        # given data.
        assert self.f.parser is not None
        self.f.parser.max_size = float(len(test_data)) / 2

        i = self.f.write(test_data)
        self.f.finalize()

        # Assert we processed the correct amount.
        self.assertEqual(i, len(test_data) / 2)

    def test_max_size_form_parser(self) -> None:
        # Load test data.
        test_file = "single_field_single_file.http"
        with open(os.path.join(http_tests_dir, test_file), "rb") as f:
            test_data = f.read()

        # Create form parser setting the maximum length that we can process to
        # be halfway through the given data.
        size = len(test_data) / 2
        self.make("boundary", config={"MAX_BODY_SIZE": size})

        i = self.f.write(test_data)
        self.f.finalize()

        # Assert we processed the correct amount.
        self.assertEqual(i, len(test_data) / 2)

    def test_octet_stream_max_size(self) -> None:
        files: list[File] = []

        def on_file(f: File) -> None:
            files.append(f)

        on_field = Mock()
        on_end = Mock()

        f = FormParser(
            "application/octet-stream",
            on_field,
            on_file,
            on_end=on_end,
            file_name=b"foo.txt",
            config={"MAX_BODY_SIZE": 10},
        )

        f.write(b"0123456789012345689")
        f.finalize()

        self.assert_file_data(files[0], b"0123456789")

    def test_invalid_max_size_multipart(self) -> None:
        with self.assertRaises(ValueError):
            MultipartParser(b"bound", max_size="foo")  # ty: ignore[invalid-argument-type]

    def test_boundary_too_long(self) -> None:
        with self.assertRaisesRegex(FormParserError, "Boundary length 257 exceeds maximum of 256"):
            MultipartParser(b"x" * 257)
        # 256 should be accepted.
        MultipartParser(b"x" * 256)

    def test_boundary_with_crlf_rejected(self) -> None:
        for bad_boundary in (b"a\r", b"a\n", b"a\r\nb", "a\r", "a\n"):
            with self.assertRaisesRegex(FormParserError, "Boundary must not contain CR or LF"):
                MultipartParser(bad_boundary)
            with self.assertRaisesRegex(FormParserError, "Boundary must not contain CR or LF"):
                FormParser("multipart/form-data", None, None, boundary=bad_boundary)

    def test_header_begin_callback(self) -> None:
        """
        This test verifies we call the `on_header_begin` callback.
        See GitHub issue #23
        """
        # Load test data.
        test_file = "single_field_single_file.http"
        with open(os.path.join(http_tests_dir, test_file), "rb") as f:
            test_data = f.read()

        calls = 0

        def on_header_begin() -> None:
            nonlocal calls
            calls += 1

        parser = MultipartParser("boundary", callbacks={"on_header_begin": on_header_begin}, max_size=1000)

        # Create multipart parser and feed it
        i = parser.write(test_data)
        parser.finalize()

        # Assert we processed everything.
        self.assertEqual(i, len(test_data))

        # Assert that we called our 'header_begin' callback three times; once
        # for each header in the multipart message.
        self.assertEqual(calls, 3)


@parametrize_class
class TestHelperFunctions(unittest.TestCase):
    def test_create_form_parser(self) -> None:
        r = create_form_parser({"Content-Type": b"application/octet-stream"}, None, None)
        self.assertTrue(isinstance(r, FormParser))

    def test_create_form_parser_accepts_mixed_case_content_type(self) -> None:
        r = create_form_parser({"Content-Type": b"Multipart/Form-Data; boundary=abc"}, None, None)
        self.assertTrue(isinstance(r, FormParser))

    def test_create_form_parser_error(self) -> None:
        headers: dict[str, bytes] = {}
        with self.assertRaises(ValueError):
            create_form_parser(headers, None, None)

    def test_parse_form(self) -> None:
        on_field = Mock()
        on_file = Mock()

        parse_form({"Content-Type": b"application/octet-stream"}, BytesIO(b"123456789012345"), on_field, on_file)

        assert on_file.call_count == 1

        # Assert that the first argument of the call (a File object) has size
        # 15 - i.e. all data is written.
        self.assertEqual(on_file.call_args[0][0].size, 15)

    def test_parse_form_content_length(self) -> None:
        files: list[File] = []

        def on_field(field: Field) -> None:
            pass

        def on_file(file: File) -> None:
            files.append(file)

        parse_form(
            {"Content-Type": b"application/octet-stream", "Content-Length": b"10"},
            BytesIO(b"123456789012345"),
            on_field,
            on_file,
        )

        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].size, 10)

    def test_parse_form_invalid_chunk_size(self) -> None:
        with self.assertRaisesRegex(ValueError, "chunk_size must be a positive number, not 0"):
            parse_form(
                {"Content-Type": b"application/octet-stream"},
                BytesIO(b"123456789012345"),
                lambda _: None,
                lambda _: None,
                chunk_size=0,
            )

    def test_parse_form_negative_content_length(self) -> None:
        with self.assertRaisesRegex(ValueError, "Content-Length must be non-negative"):
            parse_form(
                {"Content-Type": b"application/octet-stream", "Content-Length": b"-1"},
                BytesIO(b"123456789012345"),
                lambda _: None,
                lambda _: None,
            )


def suite() -> unittest.TestSuite:
    suite = unittest.TestSuite()
    suite.addTest(unittest.defaultTestLoader.loadTestsFromTestCase(TestFile))
    suite.addTest(unittest.defaultTestLoader.loadTestsFromTestCase(TestParseOptionsHeader))
    suite.addTest(unittest.defaultTestLoader.loadTestsFromTestCase(TestBaseParser))
    suite.addTest(unittest.defaultTestLoader.loadTestsFromTestCase(TestQuerystringParser))
    suite.addTest(unittest.defaultTestLoader.loadTestsFromTestCase(TestOctetStreamParser))
    suite.addTest(unittest.defaultTestLoader.loadTestsFromTestCase(TestBase64Decoder))
    suite.addTest(unittest.defaultTestLoader.loadTestsFromTestCase(TestQuotedPrintableDecoder))
    suite.addTest(unittest.defaultTestLoader.loadTestsFromTestCase(TestFormParser))
    suite.addTest(unittest.defaultTestLoader.loadTestsFromTestCase(TestHelperFunctions))

    return suite


@pytest.mark.parametrize("make_parser", [lambda: MultipartParser(b"boundary"), QuerystringParser, OctetStreamParser])
def test_default_callbacks_are_not_shared_between_parsers(make_parser: Any) -> None:
    first, second = make_parser(), make_parser()
    on_end = Mock()
    first.set_callback("end", on_end)

    second.callback("end")

    on_end.assert_not_called()
