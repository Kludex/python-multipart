import ntpath
import os
from pathlib import Path

import pytest

from python_multipart.exceptions import FileError
from python_multipart.multipart import File


def test_upload_dir_with_leading_slash_in_filename(tmp_path: Path) -> None:
    upload_dir = tmp_path / "upload"
    upload_dir.mkdir()

    # When the file_name provided has a leading slash, we should only use the basename.
    # This is to avoid directory traversal.
    to_upload = tmp_path / "foo.txt"

    file = File(
        bytes(to_upload),
        config={
            "UPLOAD_DIR": bytes(upload_dir),
            "UPLOAD_KEEP_FILENAME": True,
            "UPLOAD_KEEP_EXTENSIONS": True,
            "MAX_MEMORY_FILE_SIZE": 10,
        },
    )
    file.write(b"123456789012")
    assert not file.in_memory
    assert Path(upload_dir / "foo.txt").exists()
    assert Path(upload_dir / "foo.txt").read_bytes() == b"123456789012"


def test_str_upload_dir_with_keep_filename(tmp_path: Path) -> None:
    file = File(
        b"foo.txt",
        config={
            "UPLOAD_DIR": str(tmp_path),
            "UPLOAD_KEEP_FILENAME": True,
            "UPLOAD_KEEP_EXTENSIONS": True,
            "MAX_MEMORY_FILE_SIZE": 10,
        },
    )
    file.write(b"123456789012")
    file.close()

    assert not file.in_memory
    assert file.actual_file_name == b"foo.txt"
    assert (tmp_path / "foo.txt").read_bytes() == b"123456789012"


def test_keep_extensions_without_filename() -> None:
    # An application/octet-stream upload has no filename; keeping the
    # extension must not fail when the file moves to disk.
    file = File(None, config={"UPLOAD_KEEP_EXTENSIONS": True, "MAX_MEMORY_FILE_SIZE": 10})
    file.write(b"123456789012")
    assert not file.in_memory
    assert file.actual_file_name is not None


def test_keep_filename_without_filename(tmp_path: Path) -> None:
    # Without a filename to keep, the file goes to a temporary name in UPLOAD_DIR.
    file = File(
        None,
        config={
            "UPLOAD_DIR": bytes(tmp_path),
            "UPLOAD_KEEP_FILENAME": True,
            "UPLOAD_KEEP_EXTENSIONS": True,
            "UPLOAD_DELETE_TMP": False,
            "MAX_MEMORY_FILE_SIZE": 10,
        },
    )
    file.write(b"123456789012")
    file.close()
    assert not file.in_memory
    assert file.actual_file_name is not None
    assert Path(file.actual_file_name.decode()).parent == tmp_path
    assert Path(file.actual_file_name.decode()).read_bytes() == b"123456789012"


@pytest.mark.parametrize(
    "raw_name,expected_name",
    [
        (b"x:D:evil.txt", b"evil.txt"),
        (b"x/C:poc_marker.txt", b"poc_marker.txt"),
        (b"C:D:E:nested.txt", b"nested.txt"),
        (b"\\\\server\\share\\D:unc.txt", b"unc.txt"),
        (b"C:" * 2000 + b"many.txt", b"many.txt"),
    ],
)
def test_windows_drive_prefixes_stripped_from_filename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw_name: bytes, expected_name: bytes
) -> None:
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    with monkeypatch.context() as ctx:
        ctx.setattr(os, "path", ntpath)
        file = File(
            raw_name,
            config={
                "UPLOAD_DIR": bytes(upload_dir),
                "UPLOAD_KEEP_FILENAME": True,
                "UPLOAD_KEEP_EXTENSIONS": True,
                "MAX_MEMORY_FILE_SIZE": 10,
            },
        )

    file.write(b"123456789012")
    file.close()

    assert not file.in_memory
    assert file.actual_file_name == expected_name
    assert (upload_dir / expected_name.decode()).read_bytes() == b"123456789012"


@pytest.mark.parametrize(
    "raw_name,keep_extensions",
    [
        (b"..:stream", True),
        (b"..:stream", False),
        (b"x:..:stream", True),
        (b"x:..:stream", False),
        (b"name:stream.txt", True),
        (b"name:stream.txt", False),
        (b"report.txt:hidden", True),
        (b"CON.txt", True),
        (b"CON.txt", False),
        (b"NUL", True),
        (b"NUL", False),
        (b"NUL:", True),
        (b"NUL:", False),
        (b"COM\xc2\xb9.txt", True),
        (b"COM\xc2\xb9.txt", False),
        (b"config.txt.", True),
        (b"config.txt ", True),
        (b"config ", False),
    ],
)
def test_windows_reserved_filenames_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw_name: bytes, keep_extensions: bool
) -> None:
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    with monkeypatch.context() as ctx:
        ctx.setattr(os, "path", ntpath)
        file = File(
            raw_name,
            config={
                "UPLOAD_DIR": bytes(upload_dir),
                "UPLOAD_KEEP_FILENAME": True,
                "UPLOAD_KEEP_EXTENSIONS": keep_extensions,
                "MAX_MEMORY_FILE_SIZE": 10,
            },
        )
        with pytest.raises(FileError, match="Invalid filename"):
            file.write(b"123456789012")


@pytest.mark.parametrize("raw_name", [b"foo.:stream", b"foo.txt:", b"foo.txt.", b"foo.txt "])
def test_windows_reserved_extensions_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw_name: bytes) -> None:
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    with monkeypatch.context() as ctx:
        ctx.setattr(os, "path", ntpath)
        file = File(
            raw_name,
            config={
                "UPLOAD_DIR": bytes(upload_dir),
                "UPLOAD_KEEP_FILENAME": False,
                "UPLOAD_KEEP_EXTENSIONS": True,
                "MAX_MEMORY_FILE_SIZE": 10,
            },
        )
        with pytest.raises(FileError, match="Invalid filename extension"):
            file.write(b"123456789012")


@pytest.mark.skipif(os.name == "nt", reason="Colons are reserved on Windows")
def test_colon_in_filename_allowed_on_posix(tmp_path: Path) -> None:
    file = File(
        b"2026-01-01T12:00:00.log",
        config={
            "UPLOAD_DIR": bytes(tmp_path),
            "UPLOAD_KEEP_FILENAME": True,
            "UPLOAD_KEEP_EXTENSIONS": True,
            "MAX_MEMORY_FILE_SIZE": 10,
        },
    )
    file.write(b"123456789012")
    file.close()

    assert file.actual_file_name == b"2026-01-01T12:00:00.log"
    assert (tmp_path / "2026-01-01T12:00:00.log").read_bytes() == b"123456789012"
