"""Generated local files only. Exercise the selection and revalidation boundaries."""

import hashlib
import os
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from .source import SourceSet
from .supervisor import MAX_BYTES


class SourceSetTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def file(self, name="Résumé_notes.MD", data=b"Local r\xc3\xa9sum\xc3\xa9.\r\n"):
        path = self.root / name
        path.write_bytes(data)
        return path

    def test_relative_paths_order_original_bytes_and_fresh_keys(self):
        small = self.file()
        large = self.file("Team-brief.txt", b"A" * MAX_BYTES)
        old = Path.cwd()
        os.chdir(self.root)
        try:
            source = SourceSet([Path(small.name), large])
        finally:
            os.chdir(old)
        a, b = source.rows
        self.assertEqual((a.label, b.label), ("Résumé notes", "Team brief"))
        self.assertEqual((a.filename, b.filename), (small.name, large.name))
        self.assertEqual(a.sha256, hashlib.sha256(small.read_bytes()).hexdigest())
        self.assertEqual(b.size, MAX_BYTES)
        self.assertEqual(source.read(a), small.read_bytes())
        self.assertEqual(source.read(b), large.read_bytes())
        self.assertTrue(source.unchanged(a))
        other = SourceSet([small])
        self.assertNotEqual(a.key, other.rows[0].key)
        for row in (other.rows[0], replace(a, label="Different"), None, []):
            self.assertFalse(source.unchanged(row))
            with self.assertRaises(ValueError):
                source.read(row)

    def test_no_scanning_and_generic_errors(self):
        a = self.file("private-selected.txt")
        self.file("private-neighbor.txt", b"\0binary")
        with patch("os.scandir", side_effect=AssertionError("No directory listing")):
            selected = SourceSet([a])
            self.assertTrue(selected.unchanged(selected.rows[0]))
        for value in (
            None,
            [],
            [a] * 13,
            [123],
            [str(a)],
            [self.root],
            [a, self.root / "private-missing.txt"],
        ):
            with (
                self.subTest(value=type(value)),
                self.assertRaises(ValueError) as error,
            ):
                SourceSet(value)
            self.assertNotIn("private", str(error.exception))
            self.assertIsNone(error.exception.__context__)
        a.unlink()
        with self.assertRaises(ValueError) as read_error:
            selected.read(selected.rows[0])
        self.assertIsNone(read_error.exception.__context__)
        self.assertNotIn("private", str(read_error.exception))

    def test_label_and_filename_collisions_and_duplicates(self):
        a = self.file("Rate-review.md")
        for name in ("Rate_review.txt", "RATE REVIEW.md", "Ｒate-review.TXT"):
            b = self.file(name)
            with self.subTest(name=name), self.assertRaises(ValueError):
                SourceSet([a, b])
        with self.assertRaises(ValueError):
            SourceSet([a, a])

    def test_unsafe_paths_are_rejected_before_any_file_access(self):
        names = (
            "NUL.txt",
            "LPT¹.MD",
            "con .TXT",
            "a.b.md",
            ".md",
            "x.md.exe",
            "bad.txt:stream",
            "bad?.md",
            "bad*.txt",
            "bad\u202ename.txt",
            " file.txt",
            "bad.txt.",
            "bad.txt ",
            "cover．copy.md",
            "a／b.md",
        )
        paths = [self.root / name for name in names] + [
            self.root / ".." / self.root.name / "file.txt",
            Path("//example.invalid/share/mock.txt"),
        ]
        with patch(
            "sim.downloads.source.os.stat", side_effect=AssertionError("lookup")
        ):
            for p in paths:
                with self.subTest(path=p), self.assertRaises(ValueError):
                    SourceSet([p])

    def test_bounded_plain_utf8(self):
        for data in (
            b"",
            b"a" * (MAX_BYTES + 1),
            b"bad\xff",
            b"x\x00y",
            b"B\x1b[34m",
            b"\x7f",
            "\u0085".encode(),
        ):
            with self.subTest(size=len(data)), self.assertRaises(ValueError):
                SourceSet([self.file("local.txt", data)])
        p = self.file("local.txt", "\ufeff标题\tline\n".encode())
        source = SourceSet([p])
        self.assertEqual(source.read(source.rows[0]), p.read_bytes())

    def test_edit_and_same_byte_replacement(self):
        p = self.file("chosen.txt", b"begin")
        source = SourceSet([p])
        p.write_bytes(b"other")
        self.assertFalse(source.unchanged(source.rows[0]))
        source = SourceSet([p])
        fresh = self.file("replacement.txt", b"other")
        fresh.replace(p)
        with patch(
            "sim.downloads.source.os.read",
            side_effect=AssertionError("replacement read"),
        ):
            self.assertFalse(source.unchanged(source.rows[0]))

    def test_content_digest_survives_a_coarse_metadata_collision(self):
        p = self.file("coarse.txt", b"first")
        source = SourceSet([p])
        row = source.rows[0]
        original = source._records[row].stamp
        p.write_bytes(b"other")
        with patch("sim.downloads.source._file_stamp", return_value=original):
            self.assertFalse(source.unchanged(row))

    def test_parent_replacement_revokes_even_when_original_inode_returns(self):
        parent = self.root / "folder"
        parent.mkdir()
        leaf = parent / "data.md"
        leaf.write_bytes(b"original")
        source = SourceSet([leaf])
        old = self.root / "earlier"
        parent.rename(old)
        parent.mkdir()
        (old / leaf.name).rename(leaf)
        with patch("os.read", side_effect=AssertionError("changed parent read")):
            self.assertFalse(source.unchanged(source.rows[0]))

    def test_hard_links_are_not_sources_or_valid_replacements(self):
        p = self.file()
        source = SourceSet([p])
        try:
            os.link(p, self.root / "alias.txt")
        except OSError:
            self.skipTest("Hard links unavailable")
        self.assertFalse(source.unchanged(source.rows[0]))
        with self.assertRaises(ValueError):
            SourceSet([p])

    def test_symlinked_file_parent_and_substituted_parent(self):
        parent = self.root / "samples"
        parent.mkdir()
        path = parent / "item.txt"
        path.write_bytes(b"data")
        alias = self.root / "alias"
        try:
            alias.symlink_to(parent, target_is_directory=True)
        except OSError:
            self.skipTest("Symlinks unavailable")
        linked = self.root / "link.txt"
        linked.symlink_to(path)
        for selected in (linked, alias / path.name):
            with self.assertRaises(ValueError):
                SourceSet([selected])
        source = SourceSet([path])
        moved = self.root / "moved"
        parent.rename(moved)
        parent.symlink_to(moved, target_is_directory=True)
        self.assertFalse(source.unchanged(source.rows[0]))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX FIFOs")
    def test_fifo_is_never_opened_and_replacement_before_open_is_never_read(self):
        leaf = self.file("sample.txt")
        source = SourceSet([leaf])
        fifo = self.root / "fifo.txt"
        os.mkfifo(fifo)
        original = os.open

        def refuse_leaf(path, flags, **kwargs):
            if path in (fifo, fifo.name):
                raise AssertionError("FIFO opened")
            return original(path, flags, **kwargs)

        with patch("os.open", side_effect=refuse_leaf), self.assertRaises(ValueError):
            SourceSet([fifo])

        def substitute(path, flags, **kwargs):
            if path == leaf.name:
                # Race the metadata check. Fail the test before any blocking open.
                self.assertTrue(flags & os.O_NONBLOCK)
                fifo.replace(leaf)
            return original(path, flags, **kwargs)

        with (
            patch("os.open", side_effect=substitute),
            patch("os.read", side_effect=AssertionError("FIFO read")),
        ):
            self.assertFalse(source.unchanged(source.rows[0]))

    @unittest.skipIf(os.name == "nt", "Windows denies replacement during pinned read")
    def test_replacement_during_read_discards_the_result(self):
        leaf = self.file("chosen.txt", b"abc")
        source = SourceSet([leaf])
        other = self.file("other.txt", b"abc")
        original = os.read

        def swap_after_read(fd, size):
            data = original(fd, size)
            if data:
                other.replace(leaf)
            return data

        with (
            patch("os.read", side_effect=swap_after_read),
            self.assertRaises(ValueError),
        ):
            source.read(source.rows[0])
