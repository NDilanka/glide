"""Explicit local text selections. No discovery, globbing, or directory listing."""

import hashlib
import os
import re
import secrets
import stat
import unicodedata
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

from .supervisor import MAX_BYTES, Artifact

_INVALID = "Choose 1–12 distinct, regular UTF-8 text or Markdown files."
_CHANGED = "The selected file changed or is unavailable."
_RESERVED = re.compile(
    r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[0-9]|LPT[0-9])", re.IGNORECASE
)
_UNSAFE = re.compile(r'[<>:"/\\|?*]')


def _selection(path):
    if not isinstance(path, Path) or str(path).startswith(("//", "\\\\")):
        raise ValueError
    if os.name == "nt" and path.anchor and not path.is_absolute():
        raise ValueError  # Drive-relative and current-drive-rooted paths.
    if ".." in path.parts:
        raise ValueError
    path = path.absolute()
    if str(path).startswith(("//", "\\\\")):
        raise ValueError
    for component in path.parts[1:]:
        part = unicodedata.normalize("NFKC", component)
        if (
            part in (".", "..")
            or part.endswith((" ", "."))
            or _UNSAFE.search(part)
            or any(unicodedata.category(c).startswith("C") for c in part)
            or _RESERVED.fullmatch(part.split(".")[0].rstrip())
        ):
            raise ValueError
    name = path.name
    stem = unicodedata.normalize("NFKC", path.stem)
    label = " ".join(stem.replace("_", " ").replace("-", " ").split())
    if (
        name.count(".") != 1
        or path.suffix.lower() not in (".txt", ".md")
        or len(name.encode("utf-8")) > 255
        or name != name.strip()
        or not label
        or not label[0].isalnum()
        or not all(
            c.isalnum() or c in " _-" or unicodedata.category(c).startswith("M")
            for c in stem
        )
    ):
        raise ValueError
    return path, label


def _identity(info):
    if (
        not info.st_ino
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError
    return info.st_dev, info.st_ino


def _file_stamp(info):
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or not 1 <= info.st_size <= MAX_BYTES
    ):
        raise ValueError
    return (*_identity(info), info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _windows_open(path, directory):
    # Open the reparse point itself. Directory handles deny rename during the
    # walk; the leaf also denies writes until this bounded read is finished.
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    create.restype = wintypes.HANDLE
    handle = create(
        str(path),
        0x0081 if directory else 0x80000000,
        3 if directory else 1,
        None,
        3,
        0x00200000 | (0x02000000 if directory else 0),
        None,
    )
    if handle == ctypes.c_void_p(-1).value:
        raise OSError
    try:
        return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except OSError:
        kernel.CloseHandle(wintypes.HANDLE(handle))
        raise


@dataclass(frozen=True)
class _File:
    path: Path
    directories: tuple
    stamp: tuple


def _read_selected(path, previous=None):
    """Open each named component without following links, then recheck the chain."""
    if os.name == "nt":
        import ctypes

        # Reject mapped network drives before even querying the selected path.
        if ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(path.anchor)) not in (
            2,
            3,
            5,
            6,
        ):
            raise ValueError
    with ExitStack() as stack:
        parent = None
        links = []
        directories = []
        for index, entry in enumerate((*reversed(path.parents), path)):
            directory = entry != path
            name = entry.name if parent is not None and os.name != "nt" else entry
            location = (
                {"dir_fd": parent} if parent is not None and os.name != "nt" else {}
            )
            info = os.stat(name, follow_symlinks=False, **location)
            if directory:
                if not stat.S_ISDIR(info.st_mode):
                    raise ValueError
                stamp = _identity(info)
                if previous and previous.directories[index] != stamp:
                    raise ValueError
                directories.append(stamp)
            else:
                stamp = _file_stamp(info)
                if previous and previous.stamp != stamp:
                    raise ValueError

            if os.name == "nt":
                fd = _windows_open(entry, directory)
            else:
                flags = os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY
                if directory:
                    flags |= os.O_DIRECTORY | getattr(os, "O_PATH", os.O_RDONLY)
                fd = os.open(name, flags, **location)
            stack.callback(os.close, fd)
            opened = os.fstat(fd)
            if (_identity(opened) if directory else _file_stamp(opened)) != stamp:
                raise ValueError
            links.append(
                (name, location, _identity if directory else _file_stamp, stamp)
            )
            parent = fd

        chunks = bytearray()
        while len(chunks) <= info.st_size:
            block = os.read(fd, info.st_size + 1 - len(chunks))
            if not block:
                break
            chunks.extend(block)
        if len(chunks) != info.st_size or _file_stamp(os.fstat(fd)) != stamp:
            raise ValueError
        for name, location, identity, expected in reversed(links):
            current = os.stat(name, follow_symlinks=False, **location)
            if identity(current) != expected:
                raise ValueError
        return bytes(chunks), _File(path, tuple(directories), stamp)


class SourceSet:
    """A session's individually selected text files in the supplied order."""

    def __init__(self, paths: list[Path]):
        records = {}
        labels, filenames, identities = set(), set(), set()
        batch = secrets.token_hex(8)
        try:
            if not isinstance(paths, list) or not 1 <= len(paths) <= 12:
                raise ValueError
            for index, source in enumerate(paths, 1):
                path, label = _selection(source)
                name = unicodedata.normalize("NFKC", path.name).casefold()
                if label.casefold() in labels or name in filenames:
                    raise ValueError
                data, record = _read_selected(path)
                if record.stamp[:2] in identities:
                    raise ValueError
                if any(
                    unicodedata.category(c) == "Cc" and c not in "\t\n\r"
                    for c in data.decode("utf-8")
                ):
                    raise ValueError
                labels.add(label.casefold())
                filenames.add(name)
                identities.add(record.stamp[:2])
                row = Artifact(
                    f"selected-{batch}-{index}",
                    label,
                    path.name,
                    hashlib.sha256(data).hexdigest(),
                    len(data),
                )
                records[row] = record
        except (OSError, ValueError, TypeError, OverflowError):
            pass
        else:
            self._records = records
            self.rows: tuple[Artifact, ...] = tuple(records)
            return
        raise ValueError(_INVALID)

    def read(self, row: Artifact) -> bytes:
        if type(row) is not Artifact:
            raise ValueError(_CHANGED)
        try:
            record = self._records[row]
            data, _ = _read_selected(record.path, record)
            if hashlib.sha256(data).hexdigest() == row.sha256:
                return data
        except (KeyError, OSError, TypeError, ValueError, OverflowError):
            pass
        raise ValueError(_CHANGED)

    def unchanged(self, row: Artifact) -> bool:
        try:
            self.read(row)
        except ValueError:
            return False
        return True
