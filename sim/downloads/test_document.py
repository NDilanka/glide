"""Tests for the generated sample to Writer handoff."""

import io
import subprocess
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
from unittest.mock import patch

from native.word_heading import read_back, seed

from . import catalog, document
from .supervisor import MAX_BYTES


class DocumentTests(unittest.TestCase):
    def setUp(self):
        self.artifact = catalog.CATALOG[0]

    def test_preview_requires_complete_catalog_identity_and_original_bytes(self):
        for row in catalog.CATALOG:
            title, body = document.preview(row)
            self.assertEqual(f"{title}\n\n{body}\n".encode(), catalog.FILES[row.key])
        for values in (
            {"key": "missing"},
            {"label": "Other"},
            {"filename": "other.txt"},
            {"size": float(self.artifact.size)},
            {"sha256": "0" * 64},
        ):
            with self.subTest(values=values), self.assertRaises(ValueError):
                document.preview(replace(self.artifact, **values))
        with (
            patch.object(catalog, "CATALOG", (self.artifact,) * 2),
            self.assertRaises(ValueError),
        ):
            document.preview(self.artifact)
        data = catalog.FILES[self.artifact.key]
        with (
            patch.dict(catalog.FILES, {self.artifact.key: data.replace(b".", b"!")}),
            self.assertRaises(ValueError),
        ):
            document.preview(self.artifact)

    def test_pre_cancel_and_unavailable_writer(self):
        with patch.object(document, "run_office") as run:
            stop = Event()
            stop.set()
            with self.assertRaises(ValueError):
                document.render(self.artifact, stop)
            with (
                patch.object(document, "available", return_value=False),
                self.assertRaises(ValueError),
            ):
                document.render(self.artifact, Event())
            run.assert_not_called()

    def test_claimed_success_requires_actual_verified_bytes_and_cleans_up(self):
        title, body = document.preview(self.artifact)
        workspaces = []
        for mode in (
            "changed text",
            "plain style",
            "oversized",
            "unexpected path",
            "late stop",
        ):
            with self.subTest(mode=mode):

                def convert(action, *, execute, stop, output_dir, mode=mode):
                    workspaces.append(output_dir.parent)
                    output_dir.mkdir()
                    path = output_dir / "writer.docx"
                    if mode == "oversized":
                        path.write_bytes(bytes(MAX_BYTES + 1))
                    else:
                        seed(
                            path,
                            title,
                            "Other paragraph" if mode == "changed text" else body,
                        )
                    if mode == "late stop":
                        stop.set()
                    return {
                        "verified": True,
                        "errors": [],
                        "artifact": str(
                            path
                            if mode != "unexpected path"
                            else output_dir / "other.docx"
                        ),
                        "readback": {"title": title, "text": body, "level": 1},
                    }

                with (
                    patch.object(document, "available", return_value=True),
                    patch.object(document, "run_office", side_effect=convert),
                    self.assertRaises(ValueError),
                ):
                    document.render(self.artifact, Event())
                self.assertFalse(workspaces[-1].exists())

    def test_second_request_can_stop_while_first_holds_writer(self):
        started, release, stop = Event(), Event(), Event()

        def convert(*args, **kwargs):
            started.set()
            release.wait(timeout=5)
            return {"verified": False}

        with (
            patch.object(document, "available", return_value=True),
            patch.object(document, "run_office", side_effect=convert) as run,
            ThreadPoolExecutor(2) as workers,
        ):
            first = workers.submit(document.render, self.artifact, Event())
            try:
                self.assertTrue(started.wait(timeout=3))
                second = workers.submit(document.render, self.artifact, stop)
                stop.set()
                with self.assertRaises(ValueError):
                    second.result(timeout=2)
                self.assertEqual(run.call_count, 1)
            finally:
                release.set()
            with self.assertRaises(ValueError):
                first.result(timeout=3)

    @unittest.skipUnless(document.available(), "LibreOffice Writer required")
    def test_writer_round_trips_each_sample(self):
        for artifact in catalog.CATALOG:
            with self.subTest(key=artifact.key):
                payload = document.render(artifact, Event())
                self.assertIsInstance(payload, bytes)
                self.assertLessEqual(len(payload), MAX_BYTES)
                read_back(
                    io.BytesIO(payload), *document.preview(artifact), formatted=True
                )

    @unittest.skipUnless(document.available(), "LibreOffice Writer required")
    def test_interrupt_actual_office_process(self):
        stop, processes = Event(), []
        popen = subprocess.Popen

        def start(*args, **kwargs):
            child = popen(*args, **kwargs)
            processes.append(child)
            stop.set()
            return child

        with (
            patch("office.lo.subprocess.Popen", side_effect=start),
            self.assertRaises(ValueError),
        ):
            document.render(self.artifact, stop)
        self.assertEqual(len(processes), 1)
        self.assertIsNotNone(processes[0].poll())


if __name__ == "__main__":
    unittest.main()
