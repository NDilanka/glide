import hashlib
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from . import supervisor
from .supervisor import MAX_BYTES, Artifact, Supervisor


def artifact(key, name, payload):
    return Artifact(
        key, name, key + ".txt", hashlib.sha256(payload).hexdigest(), len(payload)
    )


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.left = self.root / "left"
        self.right = self.root / "right"
        self.left.mkdir()
        self.right.mkdir()
        self.destinations = {"left": self.left, "right": self.right}
        self.s = Supervisor(self.destinations)
        self.a = artifact("a", "First Report", b"AA")
        self.b = artifact("b", "Second Report", b"BB")
        self.rows = (self.a, self.b)

    def approved(self, artifact=None, destination="left"):
        p = self.s.propose(artifact or self.a, destination)
        self.assertTrue(self.s.approve(p, self.rows))
        return p

    def save(self, proposal):
        return self.s.publish(proposal, self.a.filename, b"AA", self.rows)

    @contextmanager
    def pending_save(self, proposal):
        staged, resume = Event(), Event()
        original = supervisor._staged

        @contextmanager
        def delayed(root, filename, data):
            with original(root, filename, data) as commit:
                if filename == self.a.filename:
                    staged.set()
                    if not resume.wait(5):
                        raise AssertionError(
                            "Timed out waiting for the test to release the staged save"
                        )
                yield commit

        with (
            patch.object(supervisor, "_staged", delayed),
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            future = pool.submit(self.save, proposal)
            try:
                self.assertTrue(staged.wait(5))
                yield future
            finally:
                resume.set()

    def test_revision_and_stable_identity_survive_unrelated_queue_changes(self):
        p = self.s.propose(self.a, "right")
        self.assertFalse(self.save(p))
        self.assertFalse(self.s.approve(replace(p), self.rows))
        large = replace(self.b, size=MAX_BYTES + 1)
        self.assertTrue(self.s.approve(p, (large, self.a)))
        self.assertFalse(self.s.approve(p, self.rows))
        (self.right / "existing.txt").write_bytes(b"untouched")
        self.destinations["right"] = self.left
        self.assertTrue(self.s.publish(p, "a.txt", b"AA", (self.b, self.a)))
        self.assertFalse(self.save(p))
        self.assertFalse(self.s.approve(p, self.rows))
        self.assertEqual(
            {f.name: f.read_bytes() for f in self.right.iterdir()},
            {"existing.txt": b"untouched", "a.txt": b"AA"},
        )
        self.assertEqual(list(self.left.iterdir()), [])

    def test_absent_duplicate_or_changed_identity_at_approval_and_publication(self):
        bad_queues = (
            (self.b,),
            (self.a, self.a),
            (self.a, replace(self.b, label="  FIRST   REPORT ")),
            (self.a, replace(self.b, key=self.a.key)),
            (replace(self.a, sha256=self.b.sha256),),
            (replace(self.a, filename="changed.txt"),),
            (replace(self.a, size=9),),
        )
        for rows in bad_queues:
            with self.subTest(rows=rows):
                p = self.s.propose(self.a, "left")
                self.assertFalse(self.s.approve(p, rows))
                self.assertFalse(self.s.approve(p, self.rows))
                p = self.approved()
                self.assertFalse(self.s.publish(p, "a.txt", b"AA", rows))
                self.assertFalse(self.save(p))
        self.assertEqual(list(self.left.iterdir()), [])

    def test_stop_and_reproposal_invalidate_pending_and_approved_handles(self):
        old = self.s.propose(self.a, "left")
        self.s.cancel()
        self.assertFalse(self.s.approve(old, self.rows))
        old = self.approved()
        p = self.s.propose(self.b, "right")
        self.assertGreater(p.generation, old.generation)
        self.assertFalse(self.save(old))
        self.assertFalse(self.s.publish(p, "b.txt", b"BB", self.rows))
        self.assertTrue(self.s.approve(p, self.rows))
        self.s.cancel()
        self.assertFalse(self.s.publish(p, "b.txt", b"BB", self.rows))
        self.assertEqual(list(self.right.iterdir()), [])

    def test_cancel_during_staging_leaves_no_files(self):
        p = self.approved()
        with self.pending_save(p) as future:
            self.assertFalse((self.left / "a.txt").exists())
            self.s.cancel()
        self.assertFalse(future.result())
        self.assertEqual(list(self.left.iterdir()), [])

    def test_delayed_staged_completion_cannot_consume_replacement(self):
        a = self.approved()
        with self.pending_save(a) as future:
            b = self.approved(self.b, "right")
            self.assertFalse(self.save(a))
        self.assertFalse(future.result())
        self.assertTrue(self.s.publish(b, "b.txt", b"BB", self.rows[::-1]))
        self.assertEqual(list(self.left.iterdir()), [])
        self.assertEqual((self.right / "b.txt").read_bytes(), b"BB")

    def test_concurrent_callbacks_claim_one_approval(self):
        p = self.approved()
        with self.pending_save(p) as future:
            self.assertFalse(self.s.approve(p, self.rows))
            self.assertFalse(self.save(p))
        self.assertTrue(future.result())
        self.assertEqual([path.name for path in self.left.iterdir()], ["a.txt"])

    def test_derived_file_needs_exact_last_source_and_its_folder(self):
        source = self.approved()
        self.assertFalse(self.s.still_saved(source))
        self.assertTrue(self.save(source))
        self.assertTrue(self.s.still_saved(source))
        self.assertFalse(self.s.still_saved(replace(source)))
        for original, folder in ((source, "right"), (replace(source), "left")):
            destination = self.approved(self.b, folder)
            self.assertFalse(
                self.s.publish(
                    destination, "b.txt", b"BB", self.rows, from_saved=original
                )
            )
            self.assertFalse(self.s.publish(destination, "b.txt", b"BB", self.rows))
        self.assertEqual(list(self.right.iterdir()), [])
        destination = self.approved(self.b)
        self.assertTrue(
            self.s.publish(destination, "b.txt", b"BB", self.rows, from_saved=source)
        )
        self.assertTrue(self.s.still_saved(destination))
        self.assertFalse(self.s.still_saved(source))

    def test_changed_saved_file_cannot_be_reused(self):
        source = self.approved()
        self.assertTrue(self.save(source))
        path = self.left / "a.txt"
        path.write_bytes(b"other text")
        self.assertFalse(self.s.still_saved(source))
        destination = self.approved(self.b)
        self.assertFalse(
            self.s.publish(destination, "b.txt", b"BB", self.rows, from_saved=source)
        )
        self.assertFalse((self.left / "b.txt").exists())
        self.assertEqual(path.read_bytes(), b"other text")

    def test_same_size_edit_with_restored_time_still_invalidates_source(self):
        source = self.approved()
        self.assertTrue(self.save(source))
        path = self.left / "a.txt"
        before = path.stat()
        path.write_bytes(b"CC")
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertFalse(self.s.still_saved(source))

    def test_replacing_saved_file_by_link_to_original_is_not_the_same_source(self):
        source = self.approved()
        self.assertTrue(self.save(source))
        path = self.left / "a.txt"
        moved = self.left / "moved.txt"
        path.rename(moved)
        self.assertFalse(self.s.still_saved(source))
        try:
            path.symlink_to(moved)
        except OSError:
            self.skipTest("Creating symlinks unavailable on this host")
        self.assertFalse(self.s.still_saved(source))

    def test_changed_staging_file_is_never_published(self):
        with self.pending_save(self.approved()) as future:
            (staged,) = self.left.iterdir()
            staged.write_bytes(b"unexpected data")
        self.assertFalse(future.result())
        self.assertEqual(list(self.left.iterdir()), [])

    def test_destination_collision_after_staging_never_overwrites(self):
        p = self.approved()
        with self.pending_save(p) as future:
            (self.left / "a.txt").write_bytes(b"another writer")
        self.assertFalse(future.result())
        self.assertEqual(
            {f.name: f.read_bytes() for f in self.left.iterdir()},
            {"a.txt": b"another writer"},
        )

    def test_symlink_target_never_overwritten(self):
        sentinel = self.right / "sentinel"
        sentinel.write_bytes(b"original")
        try:
            (self.left / "a.txt").symlink_to(sentinel)
        except OSError:
            self.skipTest("Creating symlinks unavailable on this host")
        self.assertFalse(self.save(self.approved()))
        self.assertEqual(sentinel.read_bytes(), b"original")
        self.assertTrue((self.left / "a.txt").is_symlink())

    def test_replaced_destination_and_unapproved_folder_refused(self):
        self.assertFalse(self.s.approve(self.s.propose(self.a, "unknown"), self.rows))
        p = self.approved()
        moved = self.root / "formerly-left"
        self.left.rename(moved)
        self.left.mkdir()
        self.assertFalse(self.save(p))
        self.assertFalse(self.s.approve(self.s.propose(self.a, "left"), self.rows))
        self.assertEqual(list(moved.iterdir()), [])
        self.assertEqual(list(self.left.iterdir()), [])

    def test_retargeting_the_selected_directory_alias_invalidates_approval(self):
        alias = self.root / "chosen"
        try:
            alias.symlink_to(self.left, target_is_directory=True)
        except OSError:
            self.skipTest("Creating directory symlinks unavailable on this host")
        other = Supervisor({"chosen": alias})
        p = other.propose(self.a, "chosen")
        self.assertTrue(other.approve(p, self.rows))
        alias.unlink()
        alias.symlink_to(self.right, target_is_directory=True)
        self.assertFalse(other.publish(p, "a.txt", b"AA", self.rows))
        self.assertEqual(list(self.left.iterdir()), [])
        self.assertEqual(list(self.right.iterdir()), [])

    def test_directory_replacement_during_staging_cannot_redirect_publication(self):
        p = self.approved()
        moved = self.root / "formerly-left"
        with self.pending_save(p) as future:
            if os.name == "nt":
                with self.assertRaises(PermissionError):
                    self.left.rename(moved)
                self.s.cancel()
            else:
                self.left.rename(moved)
                self.left.mkdir()
        self.assertFalse(future.result())
        if moved.exists():
            self.assertEqual(list(moved.iterdir()), [])
        self.assertEqual(list(self.left.iterdir()), [])

    def test_bad_payload_filename_and_filesystem_failure_consume_approval(self):
        for filename, data in (
            ("b.txt", b"AA"),
            ("a.txt", b"AB"),
            ("a.txt", b"A"),
            ("a.txt", bytearray(b"AA")),
        ):
            p = self.approved()
            self.assertFalse(self.s.publish(p, filename, data, self.rows))
            self.assertFalse(self.save(p))
        p = self.approved()
        with patch.object(os, "link", side_effect=PermissionError):
            self.assertFalse(self.save(p))
        self.assertFalse(self.save(p))
        self.assertEqual(list(self.left.iterdir()), [])

    def test_untrusted_filenames_and_artifact_bounds(self):
        for name in (
            "",
            ".",
            "..",
            "../escape",
            "/absolute",
            "sub/file",
            r"..\other",
            r"C:\file",
            "data:stream",
            "NUL.txt",
            "a.",
            "a ",
            "bad\x00file",
        ):
            bad = replace(self.a, filename=name)
            self.assertFalse(self.s.approve(self.s.propose(bad, "left"), (bad,)))
        for bad in (
            replace(self.a, size=MAX_BYTES + 1),
            replace(self.a, size=-1),
            replace(self.a, sha256="bad"),
        ):
            self.assertFalse(self.s.approve(self.s.propose(bad, "left"), (bad,)))
        for data in (b"", b"A" * MAX_BYTES):
            item = artifact(str(len(data)), "Bound", data)
            p = self.s.propose(item, "left")
            self.assertTrue(self.s.approve(p, (item,)))
            self.assertTrue(self.s.publish(p, item.filename, data, (item,)))
            self.assertEqual((self.left / item.filename).read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
