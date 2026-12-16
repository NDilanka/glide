"""Authorize and publish one verified artifact from an offline queue."""

import hashlib
import os
import re
import secrets
import stat
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from threading import Lock

MAX_BYTES = 256 * 1024


@dataclass(frozen=True, slots=True)
class Artifact:
    key: str
    label: str
    filename: str
    sha256: str
    size: int


@dataclass(frozen=True, slots=True)
class Proposal:
    generation: int
    artifact: Artifact
    destination: str


def _valid(artifact):
    if not isinstance(artifact, Artifact):
        return False
    name = artifact.filename
    return (
        isinstance(artifact.key, str)
        and bool(artifact.key.strip())
        and isinstance(artifact.label, str)
        and bool(artifact.label.strip())
        and isinstance(name, str)
        and 0 < len(name) <= 255
        and not any(unicodedata.category(c) == "Cs" for c in name)
        and len(name.encode("utf-8")) <= 255
        and not name.endswith((" ", "."))
        and not re.search(r'[\x00-\x1f<>:"/\\|?*]', name)
        and not PureWindowsPath(name).is_reserved()
        and isinstance(artifact.sha256, str)
        and re.fullmatch("[a-fA-F0-9]{64}", artifact.sha256) is not None
        and type(artifact.size) is int
        and 0 <= artifact.size <= MAX_BYTES
    )


def _label_key(label):
    return " ".join(unicodedata.normalize("NFKC", label).casefold().split())


def _present(artifact, current):
    if not isinstance(current, tuple) or any(
        not isinstance(row, Artifact)
        or not isinstance(row.key, str)
        or not isinstance(row.label, str)
        for row in current
    ):
        return False
    if not _valid(artifact):
        return False
    label = _label_key(artifact.label)
    matches = [
        row
        for row in current
        if row.key == artifact.key or _label_key(row.label) == label
    ]
    return len(matches) == 1 and _valid(matches[0]) and matches[0] == artifact


@dataclass(frozen=True)
class _Destination:
    selected: Path
    path: Path
    identity: os.stat_result

    def unchanged(self):
        return os.path.samestat(self.identity, self.path.stat()) and (
            self.path == self.selected
            or os.path.samestat(self.identity, self.selected.stat())
        )


@contextmanager
def _pin_directory(root: _Destination):
    if os.name == "nt":
        # Windows has no dir_fd-relative link. A directory handle without
        # FILE_SHARE_DELETE prevents renaming or deleting it during the save.
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        open_dir = kernel.CreateFileW
        open_dir.argtypes = (
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        )
        open_dir.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.CloseHandle.restype = wintypes.BOOL
        handle = open_dir(
            str(root.path),
            # Attribute-only opens do not participate in sharing checks.
            # FILE_LIST_DIRECTORY pins the name without reading any entries.
            0x0001,
            3,  # FILE_SHARE_READ | FILE_SHARE_WRITE
            None,
            3,  # OPEN_EXISTING
            0x02000000,  # FILE_FLAG_BACKUP_SEMANTICS permits opening a directory
            None,
        )
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not root.unchanged():
                raise OSError("Destination changed")
            yield None
        finally:
            kernel.CloseHandle(handle)
    else:
        directory = os.open(root.path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            if not os.path.samestat(root.identity, os.fstat(directory)):
                raise OSError("Destination changed")
            yield directory
        finally:
            os.close(directory)


@contextmanager
def _staged(
    root: _Destination, filename: str, data: bytes
) -> Iterator[Callable[[], os.stat_result | None]]:
    # Relative operations keep a POSIX staging file and its cleanup anchored
    # to the same directory even if its pathname is replaced during the save.
    with _pin_directory(root) as directory:
        staging = ".glide-" + secrets.token_hex(16) + ".tmp"
        source = staging if directory is not None else root.path / staging
        target = filename if directory is not None else root.path / filename
        options = {"dir_fd": directory} if directory is not None else {}
        fd = os.open(
            source,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
            0o600,
            **options,
        )
        remove_staging = True
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                created = os.fstat(stream.fileno())
            # Windows may only finalize a write timestamp when the handle closes.
            if os.name == "nt":
                created = os.lstat(source)

            def commit():
                nonlocal remove_staging
                if not root.unchanged():
                    raise OSError("Destination changed")
                staged = os.lstat(source, **options)
                if not (
                    stat.S_ISREG(staged.st_mode)
                    and os.path.samestat(created, staged)
                    and staged.st_size == len(data)
                    and (created.st_mtime_ns, created.st_ctime_ns)
                    == (staged.st_mtime_ns, staged.st_ctime_ns)
                ):
                    raise OSError("Staged file changed")
                link_options = (
                    {"src_dir_fd": directory, "dst_dir_fd": directory}
                    if directory is not None
                    else {}
                )
                # The link either creates a complete new file or fails. In
                # particular, an existing file or symlink is never replaced.
                os.link(source, target, **link_options)
                try:
                    os.unlink(source, **options)
                    remove_staging = False
                    # Both link operations can advance ctime. Record the
                    # final file's identity only once its link count settles.
                    saved = os.lstat(target, **options)
                    if (
                        os.path.samestat(staged, saved)
                        and saved.st_size == len(data)
                        and saved.st_mtime_ns == staged.st_mtime_ns
                    ):
                        return saved
                except OSError:
                    pass
                # The file was published but is ineligible as a source.
                return None

            yield commit
        finally:
            if remove_staging:
                os.unlink(source, **options)


class Supervisor:
    """One local approval at a time. A replacement retires all prior callbacks."""

    def __init__(self, destinations: dict[str, Path], *, sources=None):
        self._sources = sources
        self._destinations = {}
        for key, value in destinations.items():
            selected = Path(value).absolute()
            path = selected.resolve(strict=True)
            identity = path.stat()
            if not stat.S_ISDIR(identity.st_mode):
                raise NotADirectoryError(path)
            self._destinations[key] = _Destination(selected, path, identity)
        self._lock = Lock()
        self._generation = 0
        self._current = None
        self._published = None
        self._phase = "idle"

    def _unchanged(self, proposal):
        if not self._published or self._published[0] is not proposal:
            return False
        original = self._published[1]
        root = self._destinations[proposal.destination]
        try:
            if not root.unchanged():
                return False
            path = root.path / proposal.artifact.filename

            def matches(current):
                return (
                    stat.S_ISREG(current.st_mode)
                    and os.path.samestat(original, current)
                    and original.st_size == current.st_size == proposal.artifact.size
                    and original.st_mtime_ns == current.st_mtime_ns
                    and original.st_ctime_ns == current.st_ctime_ns
                )

            if not matches(path.lstat()):
                return False
            # Coarse timestamps can hide a same-length edit. Read at most the
            # expected size plus one, only after checking the opened file itself.
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
            flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            with os.fdopen(os.open(path, flags), "rb", buffering=0) as stream:
                if not matches(os.fstat(stream.fileno())):
                    return False
                digest = hashlib.sha256(stream.read(original.st_size + 1)).hexdigest()
                return (
                    digest == proposal.artifact.sha256.lower()
                    and matches(path.lstat())
                    and root.unchanged()
                )
        except OSError:
            return False

    def still_saved(self, proposal):
        """Recheck identity and content of only this session's last saved sample."""
        with self._lock:
            return self._unchanged(proposal)

    def propose(self, artifact: Artifact, destination: str) -> Proposal:
        with self._lock:
            self._generation += 1
            self._current = Proposal(self._generation, artifact, destination)
            self._phase = "pending"
            return self._current

    def cancel(self) -> None:
        with self._lock:
            self._current = None
            self._phase = "idle"

    def approve(
        self, proposal: Proposal, current_artifacts: tuple[Artifact, ...]
    ) -> bool:
        with self._lock:
            if self._current is not proposal or self._phase != "pending":
                return False
            root = (
                self._destinations.get(proposal.destination)
                if isinstance(proposal.destination, str)
                else None
            )
            try:
                if (
                    root
                    and root.unchanged()
                    and _present(proposal.artifact, current_artifacts)
                ):
                    self._phase = "approved"
                    return True
            except OSError:
                pass
            self._current = None
            self._phase = "idle"
            return False

    def publish(
        self,
        proposal: Proposal,
        filename: str,
        payload: bytes,
        current_artifacts: tuple[Artifact, ...],
        *,
        from_saved: Proposal | None = None,
    ) -> bool:
        """Consume this approval for one publication attempt, including a refusal."""
        with self._lock:
            if self._current is not proposal or self._phase != "approved":
                return False
            self._phase = "publishing"
            root = self._destinations[proposal.destination]
        published = False
        try:
            artifact = proposal.artifact
            if (
                type(payload) is not bytes
                or type(filename) is not str
                or filename != artifact.filename
                or len(payload) != artifact.size
                or not _present(artifact, current_artifacts)
                or not root.unchanged()
                or hashlib.sha256(payload).hexdigest() != artifact.sha256.lower()
                or (self._sources is not None and not self._sources.unchanged(artifact))
            ):
                return False
            # Stage outside the review lock. At the commit boundary recheck
            # the bounded original, if present, and this proposal's identity.
            with _staged(root, filename, payload) as commit, self._lock:
                if self._current is not proposal:
                    return False
                if from_saved is not None and (
                    not self._unchanged(from_saved)
                    or from_saved.destination != proposal.destination
                ):
                    return False
                if self._sources is not None and not self._sources.unchanged(artifact):
                    return False
                created = commit()
                published = True
                self._published = (proposal, created) if created is not None else None
            return True
        except OSError:
            # Report the committed result even if a later cleanup fails.
            return published
        finally:
            with self._lock:
                if self._current is proposal:
                    self._current = None
                    self._phase = "idle"
