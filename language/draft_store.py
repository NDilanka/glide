"""Opt-in storage for named instruction text on this machine."""

import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

APP_ID = 0x474C4944  # GLID
VERSION = 1


class DraftError(ValueError):
    pass


class DraftExists(DraftError):
    pass


def default_path():
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "Glide" / "saved-drafts.sqlite3"
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "glide" / "saved-drafts.sqlite3"


def _name(value):
    name = value.strip() if isinstance(value, str) else ""
    if not 1 <= len(name) <= 80 or not name.isprintable():
        raise DraftError("Enter a draft name of 1–80 printable characters.")
    return name


class DraftStore:
    def __init__(self, path=None):
        self.path = (Path(path) if path is not None else default_path()).absolute()

    @contextmanager
    def _database(self, *, write=False, create=False):
        try:
            if not os.path.lexists(self.path):
                if not create:
                    yield None
                    return
                self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
                try:
                    os.close(
                        os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                    )
                except FileExistsError:
                    pass
            if (
                self.path.is_symlink()
                or self.path.is_junction()
                or not self.path.is_file()
            ):
                raise DraftError(
                    "The saved drafts path must be a regular database file."
                )
            mode = "rw" if write else "ro"
            with (
                closing(
                    sqlite3.connect(
                        f"{self.path.as_uri()}?mode={mode}", uri=True, timeout=3
                    )
                ) as db,
                db,
            ):
                db.execute("PRAGMA trusted_schema=OFF")
                if write:
                    db.execute("PRAGMA secure_delete=ON")
                    db.execute("BEGIN IMMEDIATE")
                app = db.execute("PRAGMA application_id").fetchone()[0]
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if (
                    create
                    and (app, version) == (0, 0)
                    and not db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone()
                ):
                    db.execute(
                        "CREATE TABLE drafts (name_key TEXT PRIMARY KEY, name TEXT NOT NULL, instruction TEXT NOT NULL)"
                    )
                    db.execute(f"PRAGMA application_id={APP_ID}")
                    db.execute(f"PRAGMA user_version={VERSION}")
                elif (app, version) != (APP_ID, VERSION):
                    raise DraftError(
                        "The saved drafts file is not a recognized Glide draft store."
                    )
                yield db
        except (OSError, sqlite3.Error) as error:
            raise DraftError(
                f"Could not open or update saved drafts at {self.path}."
            ) from error

    def list_names(self):
        with self._database() as db:
            if db is None:
                return []
            return [
                row[0]
                for row in db.execute("SELECT name FROM drafts ORDER BY name_key")
            ]

    def get(self, name):
        with self._database() as db:
            if db is not None:
                row = db.execute(
                    "SELECT instruction FROM drafts WHERE name_key=?",
                    (_name(name).casefold(),),
                ).fetchone()
                if row is not None:
                    return row[0]
        return None

    def save(self, name, instruction, *, replace=False):
        name = _name(name)
        if not isinstance(instruction, str) or not instruction.strip():
            raise DraftError("Enter an instruction before saving a draft.")
        with self._database(write=True, create=not replace) as db:
            if replace:
                if (
                    db is None
                    or not db.execute(
                        "UPDATE drafts SET instruction=? WHERE name_key=?",
                        (instruction, name.casefold()),
                    ).rowcount
                ):
                    raise DraftError("That draft was removed. Save it as a new draft.")
            else:
                try:
                    db.execute(
                        "INSERT INTO drafts VALUES (?, ?, ?)",
                        (name.casefold(), name, instruction),
                    )
                except sqlite3.IntegrityError as error:
                    raise DraftExists(
                        f"A draft named {name!r} already exists."
                    ) from error

    def delete(self, name):
        with self._database(write=True) as db:
            return db is not None and bool(
                db.execute(
                    "DELETE FROM drafts WHERE name_key=?", (_name(name).casefold(),)
                ).rowcount
            )

    def reset(self):
        with self._database(write=True) as db:
            return db.execute("DELETE FROM drafts").rowcount if db is not None else 0
