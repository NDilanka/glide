"""Exercise validated desktop intents with the real pixel controller."""

import copy
import os
import threading
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

if __package__:
    from . import goals
    from .trials import controller, sync_playwright
else:
    import goals
    from trials import controller, sync_playwright

import run


class GoalValidationTest(unittest.TestCase):
    def test_invalid_route_and_options_never_open_browser(self):
        for verb, target, options in (
            ("archive", "index", {}),
            ("pin", "atlas", {}),
            ("download", "Lemon", {}),
            ("delete", "basil", {}),
            ("archive", "atlas", {"seed": 4}),
            ("archive", "atlas", {"execute": "false"}),
        ):
            with (
                self.subTest(verb=verb, target=target, options=options),
                self.assertRaises(ValueError),
            ):
                goals.execute_goal(None, None, verb, target, **options)
        with self.assertRaises(TypeError):
            goals.execute_goal(None, None, "archive", [])


class GoalIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tessdata = Path(
            os.environ.get("GLIDE_TESSDATA", "/usr/share/tesseract-ocr/5/tessdata")
        )
        if not (tessdata / "eng.traineddata").is_file():
            raise unittest.SkipTest(
                "set GLIDE_TESSDATA to the English OCR data directory"
            )
        resources = ExitStack()
        cls.addClassCleanup(resources.close)
        playwright = resources.enter_context(sync_playwright())
        cls.worker = resources.enter_context(
            controller(SimpleNamespace(warm_ocr=tessdata, vlm=None))
        )
        cls.browser = playwright.chromium.launch(args=["--disable-gpu"])
        resources.callback(cls.browser.close)

    def test_all_targets_across_seeded_layouts(self):
        cases = (
            ("archive", "files", ("atlas", "cedar", "delta", "april")),
            ("pin", "notes", ("coral", "fern", "quartz")),
            ("download", "browser", ("lemon", "mocha", "basil")),
        )
        for seed in (0, 1):
            for verb, app, targets in cases:
                for target in targets:
                    with self.subTest(seed=seed, verb=verb, target=target):
                        result = goals.execute_goal(
                            self.browser,
                            self.worker,
                            verb,
                            target,
                            seed=seed,
                            execute=True,
                        )
                        self.assertEqual(result["errors"], [], result)
                        before, after = result["before"], result["after"]
                        self.assertEqual(before["seed"], seed)
                        wanted = copy.deepcopy(before)
                        wanted["focus"] = app
                        wanted["windows"][app]["open"] = True
                        events = [f"launch-{app}"]
                        if verb == "archive":
                            (file,) = (
                                file for file in wanted["files"] if file["id"] == target
                            )
                            self.assertEqual(
                                file["folder"],
                                "invoices" if target == "april" else "reports",
                            )
                            events.extend(
                                (
                                    f"folder-{file['folder']}",
                                    f"file-{target}",
                                    "archive-file",
                                )
                            )
                            file["folder"] = "archive"
                        elif verb == "pin":
                            (note,) = (
                                note for note in wanted["notes"] if note["id"] == target
                            )
                            self.assertFalse(note["pinned"])
                            note["pinned"] = True
                            events.extend((f"note-{target}", "pin-note"))
                        else:
                            wanted["downloads"].append(
                                {
                                    "filename": f"{target}.txt",
                                    "content": f"{target.title()} report\n",
                                }
                            )
                            events.extend((f"page-{target}", "save-download"))
                        self.assertEqual(result["downloads"], wanted["downloads"])
                        self.assertEqual(
                            [event["target"] for event in after["clicks"]], events
                        )
                        self.assertEqual(
                            {
                                key: value
                                for key, value in after.items()
                                if key != "clicks"
                            },
                            {
                                key: value
                                for key, value in wanted.items()
                                if key != "clicks"
                            },
                        )
                        self.assertEqual(len(result["steps"]), len(result["words"]))
                        for step, click in zip(
                            result["steps"], after["clicks"], strict=True
                        ):
                            self.assertEqual(step["outcome"], "delivered")
                            self.assertGreaterEqual(step["recaptures"], 1)
                            self.assertEqual(
                                step["calls"][-1]["point"], [click["x"], click["y"]]
                            )

    def test_preview_leaves_fixture_untouched(self):
        result = goals.execute_goal(self.browser, self.worker, "pin", "quartz")
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["before"], result["after"])
        self.assertEqual(result["downloads"], [])
        self.assertEqual(result["words"], ["Notes", "Quartz", "Pin"])
        self.assertEqual([step["outcome"] for step in result["steps"]], ["preview"])

    def test_scorer_rejects_unrelated_mutations_and_wrong_download_bytes(self):
        result = goals.execute_goal(
            self.browser, self.worker, "download", "mocha", execute=True
        )
        self.assertEqual(result["errors"], [])
        after = result["after"]
        after["notes"][0]["pinned"] = True
        after["clicks"].append(copy.deepcopy(after["clicks"][-1]))
        result["downloads"][0]["content"] = "Wrong report\n"
        errors = goals._verify(
            "download",
            "mocha",
            "browser",
            ["launch-browser", "page-mocha", "save-download"],
            0,
            result["before"],
            after,
            result["downloads"],
            result["steps"],
        )
        self.assertEqual(errors, ["downloads", "events", "notes"])

    def test_stop_during_recapture_vetoes_in_flight_click(self):
        stop = threading.Event()
        protocol_read = run.read

        def read_and_stop(*args, **kwargs):
            event = protocol_read(*args, **kwargs)
            if event["op"] == "recapture":
                stop.set()
            return event

        with patch.object(run, "read", read_and_stop):
            result = goals.execute_goal(
                self.browser, self.worker, "archive", "april", execute=True, stop=stop
            )
        self.assertEqual(result["errors"], ["stopped"])
        self.assertEqual(result["before"], result["after"])
        self.assertEqual(result["downloads"], [])
        self.assertEqual([step["outcome"] for step in result["steps"]], ["stopped"])
        self.assertGreaterEqual(result["steps"][0]["recaptures"], 1)


if __name__ == "__main__":
    unittest.main()
