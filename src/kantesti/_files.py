from __future__ import annotations

import mimetypes
import os
from pathlib import Path
from typing import IO, Sequence, Tuple, Union, cast

__all__ = ["FileInput", "FileInputs", "to_parts"]

FileInput = Union[str, "os.PathLike[str]", bytes, IO[bytes], Tuple[str, Union[bytes, IO[bytes]]]]
"""A path, the bytes, an open binary file, or a ``(filename, content)`` tuple.

A string is a path on this machine: never pass one that came from somebody else.
"""

FileInputs = Union[FileInput, Sequence[FileInput]]

Part = Tuple[str, Tuple[str, bytes, str]]

_SIGNATURES = (
    (b"%PDF", "document.pdf"),
    (b"\x89PNG", "image.png"),
    (b"\xff\xd8\xff", "image.jpg"),
)


def _guess_name(content: bytes) -> str:
    for signature, name in _SIGNATURES:
        if content.startswith(signature):
            return name
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image.webp"
    return "archive.zip" if content.startswith(b"PK\x03\x04") else "upload.txt"


def _read(content: Union[bytes, IO[bytes]]) -> bytes:
    data = content if isinstance(content, (bytes, bytearray)) else content.read()
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("Open the file in binary mode: open(path, 'rb').")
    return bytes(data)


def _part(file: FileInput) -> Part:
    if isinstance(file, tuple):
        if len(file) != 2 or not isinstance(file[0], str) or isinstance(file[1], str):
            raise TypeError("A tuple is (filename, content). Pass several files as a list.")
        name, content = file[0], _read(file[1])
    elif isinstance(file, (str, os.PathLike)):
        path = Path(file)
        name, content = path.name, path.read_bytes()
    else:
        content = _read(file)
        label = getattr(file, "filename", None) or getattr(file, "name", None)
        name = os.path.basename(label) if isinstance(label, str) else ""
    if not os.path.splitext(name)[1]:  # the API goes by the extension
        name = _guess_name(content)
    if not content:
        raise ValueError(f"The file {name!r} is empty.")
    extension = os.path.splitext(name)[1]
    mime = mimetypes.guess_type(f"file{extension}")[0] or "application/octet-stream"
    return "file", (name, content, mime)


def to_parts(files: FileInputs) -> list[Part]:
    """Read the files once, so that a request can be repeated safely."""
    if isinstance(files, Sequence) and not isinstance(files, (str, bytes, bytearray, tuple)):
        parts = [_part(file) for file in files]
    else:
        parts = [_part(cast(FileInput, files))]
    if not parts:
        raise ValueError("At least one file is required.")
    return parts
