"""Exercise the Writer controller with a real save receipt and a controlled renderer."""

import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

from . import catalog, document
from .followup import WriterReview
from .supervisor import MAX_BYTES, Supervisor


class Page:
    def __init__(self):
        self.source_option = True
        self.stage = "reading"
        self.snapshot = catalog.CATALOG[::-1]
        self.settled = []

    def evaluate(self, operation, binding=None):
        if operation == "forgetSource()":
            self.source_option = False
        elif operation == "reviewDocument":
            self.stage = "review"
            return True
        elif operation == "startDocument":
            self.stage = "writing"
            return True
        elif operation == "claimDocument":
            if self.stage != "writing":
                return None
            self.stage = "committing"
            return self.snapshot
        elif operation == "settledDocument":
            assert self.stage == "committing"
            self.settled.append(binding["ok"])
            self.stage = "complete" if binding["ok"] else "idle"
        else:
            raise AssertionError(operation)


class WriterReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.supervisor = Supervisor({"Inbox": self.folder})
        self.writer = WriterReview(self.supervisor)
        self.addCleanup(self.writer.close)
        self.row = catalog.CATALOG[0]
        proposal = self.supervisor.propose(self.row, "Inbox")
        self.assertTrue(self.supervisor.approve(proposal, catalog.CATALOG))
        self.assertTrue(
            self.supervisor.publish(
                proposal,
                self.row.filename,
                catalog.FILES[self.row.key],
                catalog.CATALOG,
            )
        )
        self.assertTrue(self.writer.remember(proposal))
        self.page = Page()
        self.source = self.folder / self.row.filename
        self.output = self.folder / (self.row.key + ".docx")

    def tick(self, task="", observe=tuple):
        state = {"task": task, "g": 2, "folder": "Inbox", "selected": self.row.key}
        self.writer.tick(self.page, state, catalog.CATALOG, observe)

    def finish_render(self, payload=b"generated Writer result"):
        self.tick("prepareDocument")
        self.assertFalse(self.output.exists())
        with patch.object(document, "render", return_value=payload) as render:
            self.tick("createDocument")
            self.writer._job.result(timeout=2)
            render.assert_called_once()
        self.assertFalse(self.output.exists())

    def test_only_explicit_creation_publishes_once_after_fresh_snapshot(self):
        self.finish_render()
        self.tick()
        self.tick()
        self.assertEqual(self.output.read_bytes(), b"generated Writer result")
        self.assertEqual(self.page.settled, [True])
        self.assertEqual(self.writer.published, 1)
        self.assertIsNone(self.writer.source)

    def test_late_cancelled_renderer_cannot_publish_into_replacement_review(self):
        started, release = Event(), Event()

        def reluctant_render(artifact, stop):
            started.set()
            if not release.wait(timeout=3) or not stop.is_set():
                raise AssertionError("Expected a cancellation before finishing")
            return b"previous result"

        with patch.object(document, "render", side_effect=reluctant_render):
            self.tick("prepareDocument")
            self.tick("createDocument")
            previous = self.writer._job
            try:
                self.assertTrue(started.wait(timeout=2))
                self.writer.cancel()
                self.tick("prepareDocument")
            finally:
                release.set()
            self.assertEqual(previous.result(timeout=2), b"previous result")
        self.tick()
        self.assertFalse(self.output.exists())
        self.assertEqual(self.page.settled, [])
        with patch.object(document, "render", return_value=b"replacement result"):
            self.tick("createDocument")
            self.writer._job.result(timeout=2)
        self.tick()
        self.assertEqual(self.output.read_bytes(), b"replacement result")

    def test_duplicate_source_in_final_snapshot_refuses_publication(self):
        self.finish_render()
        self.page.snapshot += (self.row,)
        self.tick()
        self.assertEqual(self.page.settled, [False])
        self.assertFalse(self.output.exists())
        self.assertEqual(self.writer.published, 0)

    def test_missing_saved_source_retires_document_option(self):
        self.source.unlink()
        with self.assertRaises(ValueError):
            self.tick("prepareDocument")
        self.assertFalse(self.page.source_option)
        self.assertIsNone(self.writer.source)

    def test_failed_final_snapshot_releases_committing_page(self):
        self.finish_render()

        def bad_snapshot(_):
            raise ValueError("Invalid queue observation")

        self.tick(observe=bad_snapshot)
        self.assertEqual(self.page.settled, [False])
        self.assertEqual(self.page.stage, "idle")
        self.assertIsNone(self.writer._job)
        self.assertFalse(self.output.exists())

    def test_lost_source_at_publication_retires_option(self):
        self.finish_render()
        publish = self.supervisor.publish

        def remove_before_publish(*args, **kwargs):
            self.source.unlink()
            return publish(*args, **kwargs)

        with patch.object(
            self.supervisor, "publish", side_effect=remove_before_publish
        ):
            self.tick()
        self.assertFalse(self.output.exists())
        self.assertEqual(self.page.settled, [False])
        self.assertFalse(self.page.source_option)

    def test_invalid_renderer_sizes_never_claim_or_publish(self):
        for size in (0, MAX_BYTES + 1):
            with self.subTest(size=size):
                self.finish_render(bytes(size))
                with self.assertRaises(ValueError):
                    self.tick()
                self.assertNotEqual(self.page.stage, "committing")
                self.assertFalse(self.output.exists())
                self.writer.cancel()


if __name__ == "__main__":
    unittest.main()
