"""A file sent from the console's form (screen 1), without a multipart library.

The console has no script (lot L6-a): the file comes from an HTML form,
``multipart/form-data``. The body is written as it arrives to a private
file under ``SILENE_HOME/tmp`` (0600), bounded by the file limit of the
imports (200 MiB, ``413 payload_too_large`` beyond), then split: the
short text fields (the CSRF token, the format, the confirmation) are
read, the file part is copied to a file of its own, and the body is
removed. Nothing of the file is ever kept in memory whole, logged or
shown.
"""

from __future__ import annotations

import mmap
import os
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path

from app.errors import AppError

# Windows opens a descriptor in text mode unless asked: bytes would be
# rewritten (LF to CRLF), breaking digests and archives.
_O_BINARY = getattr(os, "O_BINARY", 0)

# Room for the form's text fields and the part headers around the file.
ENVELOPE_BYTES = 64 * 1024
FIELD_BYTES = 4 * 1024
_BOUNDARY = re.compile(r'boundary="?([^";]{1,200})"?', re.IGNORECASE)
_PARAM = re.compile(r'(\w+)="([^"]*)"')
_COPY_CHUNK = 1024 * 1024


@dataclass
class Received:
    """The form's text fields, and the file part written apart (if any)."""

    fields: dict[str, str] = field(default_factory=dict)
    file: Path | None = None
    filename: str = ""

    def discard(self) -> None:
        if self.file is not None:
            self.file.unlink(missing_ok=True)
            self.file = None


def _invalid(message: str) -> AppError:
    return AppError("invalid_parameter", message, {"field": "file"}, status_code=400)


def boundary_of(content_type: str | None) -> bytes:
    """The multipart boundary of ``content_type``; ``400`` for any other body."""
    value = content_type or ""
    if not value.lower().startswith("multipart/form-data"):
        raise _invalid("Send the file with the form")
    match = _BOUNDARY.search(value)
    if match is None:
        raise _invalid("Send the file with the form")
    return match.group(1).encode("latin-1")


def _private_file(directory: Path, prefix: str) -> tuple[int, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{prefix}-{uuid.uuid4().hex}"
    return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, 0o600), path


def _leading_fields(prefix: bytes, boundary: bytes) -> dict[str, str]:
    """The text fields that come, whole, before the file part in ``prefix``."""
    fields: dict[str, str] = {}
    first = b"--" + boundary
    delimiter = b"\r\n--" + boundary
    if not prefix.startswith(first):
        return fields
    position = len(first)
    while prefix[position : position + 2] == b"\r\n":
        head_end = prefix.find(b"\r\n\r\n", position + 2)
        if head_end < 0:
            break
        headers = _headers(prefix[position + 2 : head_end])
        params = dict(_PARAM.findall(headers.get("content-disposition", "")))
        if "filename" in params:
            break
        start = head_end + 4
        end = prefix.find(delimiter, start)
        if end < 0:
            break
        name = params.get("name", "")
        if name and end - start <= FIELD_BYTES:
            fields.setdefault(name, prefix[start:end].decode("utf-8", errors="replace"))
        position = end + len(delimiter)
    return fields


async def leading_fields(
    chunks: AsyncIterator[bytes], boundary: bytes
) -> tuple[bytes, dict[str, str]]:
    """Read the body up to its file part: ``(what was read, the text fields before it)``.

    The console's form puts its CSRF token before the file: it is checked
    before a byte of the file is written (lot L6 review). At most
    :data:`ENVELOPE_BYTES` (and the chunk that crosses it) are held.
    """
    prefix = bytearray()
    while b"filename=" not in prefix and len(prefix) < ENVELOPE_BYTES:
        try:
            chunk = await chunks.__anext__()
        except StopAsyncIteration:
            break
        prefix += chunk
    return bytes(prefix), _leading_fields(bytes(prefix), boundary)


async def write_body(
    chunks: AsyncIterator[bytes], directory: Path, limit: int, *, prefix: bytes = b""
) -> Path:
    """Write the body (``prefix``, already read, then ``chunks``) to a private file.

    At most ``limit`` bytes of file.
    """
    fd, path = _private_file(directory, "form")
    size = 0

    async def body() -> AsyncIterator[bytes]:
        if prefix:
            yield prefix
        async for chunk in chunks:
            yield chunk

    try:
        with os.fdopen(fd, "wb") as out:
            async for chunk in body():
                size += len(chunk)
                if size > limit + ENVELOPE_BYTES:
                    raise AppError(
                        "payload_too_large",
                        "The file is larger than 200 MiB",
                        {"max_bytes": limit},
                        status_code=413,
                    )
                out.write(chunk)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


def _headers(raw: bytes) -> dict[str, str]:
    headers: dict[str, str] = {}
    for line in raw.decode("utf-8", errors="replace").split("\r\n"):
        name, _, value = line.partition(":")
        if name.strip():
            headers[name.strip().lower()] = value.strip()
    return headers


def _copy(view: mmap.mmap, start: int, end: int, directory: Path) -> Path:
    fd, path = _private_file(directory, "file")
    try:
        with os.fdopen(fd, "wb") as out:
            position = start
            while position < end:
                stop = min(end, position + _COPY_CHUNK)
                out.write(view[position:stop])
                position = stop
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


def _delimiter(view: mmap.mmap, delimiter: bytes, start: int) -> int:
    """Where the next delimiter starts: one followed by CRLF or ``--`` (RFC 2046)."""
    position = view.find(delimiter, start)
    while position >= 0:
        after = view[position + len(delimiter) : position + len(delimiter) + 2]
        if after in (b"\r\n", b"--"):
            return position
        position = view.find(delimiter, position + 1)
    raise _invalid("Send the file with the form")


def split(body: Path, boundary: bytes, directory: Path) -> Received:
    """The fields and the file of the multipart ``body`` (removed after)."""
    received = Received()
    delimiter = b"\r\n--" + boundary
    try:
        if body.stat().st_size == 0:
            raise _invalid("Send the file with the form")
        with (
            body.open("rb") as handle,
            mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as view,
        ):
            first = b"--" + boundary
            if view[: len(first)] != first:
                raise _invalid("Send the file with the form")
            position = len(first)
            while True:
                if view[position : position + 2] == b"--":
                    break  # the closing delimiter
                if view[position : position + 2] != b"\r\n":
                    raise _invalid("Send the file with the form")
                head_end = view.find(b"\r\n\r\n", position + 2)
                if head_end < 0 or head_end - position > ENVELOPE_BYTES:
                    raise _invalid("Send the file with the form")
                headers = _headers(view[position + 2 : head_end])
                start = head_end + 4
                end = _delimiter(view, delimiter, start)
                params = dict(_PARAM.findall(headers.get("content-disposition", "")))
                name = params.get("name", "")
                if "filename" in params:
                    if received.file is None and name == "file" and end > start:
                        received.file = _copy(view, start, end, directory)
                        received.filename = params["filename"][:255]
                elif name and end - start <= FIELD_BYTES:
                    received.fields.setdefault(
                        name, view[start:end].decode("utf-8", errors="replace")
                    )
                position = end + len(delimiter)
    except BaseException:
        received.discard()
        raise
    finally:
        body.unlink(missing_ok=True)
    return received
