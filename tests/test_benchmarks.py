from __future__ import annotations

import string
from typing import TYPE_CHECKING

import pytest

from python_multipart import MultipartParser, QuerystringParser

if TYPE_CHECKING:
    from python_multipart.multipart import MultipartCallbacks, QuerystringCallbacks

pytestmark = pytest.mark.benchmark

BOUNDARY = b"------------------------WqclBHaXe8KIsoSum4zfZ6"
SHORT_BOUNDARY = b"b"
CHUNK_SIZE = 64 * 1024


def on_event() -> None:
    pass


def on_data(_data: bytes, _start: int, _end: int) -> None:
    pass


MULTIPART_CALLBACKS: MultipartCallbacks = {
    "on_part_begin": on_event,
    "on_part_data": on_data,
    "on_part_end": on_event,
    "on_header_field": on_data,
    "on_header_value": on_data,
    "on_header_end": on_event,
    "on_headers_finished": on_event,
    "on_end": on_event,
}

QUERYSTRING_CALLBACKS: QuerystringCallbacks = {
    "on_field_start": on_event,
    "on_field_name": on_data,
    "on_field_data": on_data,
    "on_field_end": on_event,
    "on_end": on_event,
}


def pattern(pat: bytes, size: int) -> bytes:
    return (pat * (size // len(pat) + 1))[:size]


def build_part(name: bytes, body: bytes, *, filename: bytes | None = None) -> bytes:
    disposition = b'form-data; name="' + name + b'"'
    if filename is not None:
        disposition += b'; filename="' + filename + b'"'
    headers = b"Content-Disposition: " + disposition + b"\r\n"
    if filename is not None:
        headers += b"Content-Type: application/octet-stream\r\n"
    return b"--" + BOUNDARY + b"\r\n" + headers + b"\r\n" + body


def build_form(parts: list[bytes]) -> bytes:
    return b"\r\n".join(parts) + b"\r\n--" + BOUNDARY + b"--\r\n"


def split(data: bytes, chunk_size: int = CHUNK_SIZE) -> list[bytes]:
    return [data[i : i + chunk_size] for i in range(0, len(data), chunk_size)]


PRINTABLE = string.printable.encode("ascii")

SIMPLE_FORM = build_form(
    [build_part(b"email", pattern(PRINTABLE, 24)), build_part(b"password", pattern(PRINTABLE, 16))]
)
LARGE_FORM = build_form([build_part(f"field{i}".encode(), pattern(PRINTABLE, i)) for i in range(100)])
FILE_UPLOAD = build_form([build_part(b"file", pattern(PRINTABLE, 8 * 1024 * 1024), filename=b"file.bin")])
FILE_UPLOAD_CHUNKS = split(FILE_UPLOAD)
WORSTCASE_BCHAR = build_form([build_part(b"file", pattern(b"\r\n", 1024 * 1024), filename=b"file.bin")])
WORSTCASE_BCHAR_CHUNKS = split(WORSTCASE_BCHAR)
BOUNDARY_PADDING = (
    b"--"
    + SHORT_BOUNDARY
    + b'\r\nContent-Disposition: form-data; name="note"\r\n\r\nhi\r\n--'
    + SHORT_BOUNDARY
    + b"\t" * (256 * 1024)
    + b'\r\nContent-Disposition: form-data; name="file"; filename="file.bin"\r\n\r\nx\r\n--'
    + SHORT_BOUNDARY
    + b"--\r\n"
)
BOUNDARY_PADDING_CHUNKS = split(BOUNDARY_PADDING)
NEAR_DELIMITER = (
    b"--"
    + SHORT_BOUNDARY
    + b'\r\nContent-Disposition: form-data; name="file"; filename="file.bin"\r\n\r\n'
    + pattern(b"\r\n--" + SHORT_BOUNDARY + b"X", 256 * 1024)
    + b"\r\n--"
    + SHORT_BOUNDARY
    + b"--\r\n"
)
NEAR_DELIMITER_CHUNKS = split(NEAR_DELIMITER)
HEADER_SPACE_PADDING = (
    (
        b"--"
        + SHORT_BOUNDARY
        + b"\r\nContent-Disposition:"
        + b" " * 4000
        + b'form-data; name="f"\r\n'
        + b"".join(f"X-{n}:".encode() + b" " * 4000 + b"v\r\n" for n in range(7))
        + b"\r\nx\r\n"
    )
    * 8
    + b"--"
    + SHORT_BOUNDARY
    + b"--\r\n"
)
HEADER_SPACE_PADDING_CHUNKS = split(HEADER_SPACE_PADDING)

URLENCODED_LARGE = b"&".join(f"field{i}={'v' * 64}".encode() for i in range(100))
URLENCODED_DUPLICATE_SEPARATORS = b"a=b" + b"&" * (256 * 1024)


def make_multipart_parser(boundary: bytes = BOUNDARY) -> MultipartParser:
    return MultipartParser(boundary, MULTIPART_CALLBACKS)


def make_querystring_parser() -> QuerystringParser:
    return QuerystringParser(QUERYSTRING_CALLBACKS)


def test_parse_multipart_simple_form() -> None:
    parser = make_multipart_parser()
    parser.write(SIMPLE_FORM)
    parser.finalize()


def test_parse_multipart_large_form() -> None:
    parser = make_multipart_parser()
    parser.write(LARGE_FORM)
    parser.finalize()


def test_parse_multipart_file_upload() -> None:
    parser = make_multipart_parser()
    for chunk in FILE_UPLOAD_CHUNKS:
        parser.write(chunk)
    parser.finalize()


def test_parse_multipart_worstcase_boundary_chars() -> None:
    parser = make_multipart_parser()
    for chunk in WORSTCASE_BCHAR_CHUNKS:
        parser.write(chunk)
    parser.finalize()


def test_parse_multipart_boundary_padding() -> None:
    parser = make_multipart_parser(SHORT_BOUNDARY)
    for chunk in BOUNDARY_PADDING_CHUNKS:
        parser.write(chunk)
    parser.finalize()


def test_parse_multipart_near_delimiter() -> None:
    parser = make_multipart_parser(SHORT_BOUNDARY)
    for chunk in NEAR_DELIMITER_CHUNKS:
        parser.write(chunk)
    parser.finalize()


def test_parse_multipart_header_space_padding() -> None:
    parser = make_multipart_parser(SHORT_BOUNDARY)
    for chunk in HEADER_SPACE_PADDING_CHUNKS:
        parser.write(chunk)
    parser.finalize()


def test_parse_querystring_large_form() -> None:
    parser = make_querystring_parser()
    parser.write(URLENCODED_LARGE)
    parser.finalize()


def test_parse_querystring_duplicate_separators() -> None:
    parser = make_querystring_parser()
    parser.write(URLENCODED_DUPLICATE_SEPARATORS)
    parser.finalize()
