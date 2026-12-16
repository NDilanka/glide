"""Check generated pair boundaries and endpoint scoring without a speech model."""

import hashlib
import importlib.util
import json
import sys
import unittest
from collections import Counter
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from . import check_review_pauses as panel


class ReviewPauseTests(unittest.TestCase):
    def setUp(self):
        self.trial = panel.Trial(
            "00", "pairs", "repair", 0, ("private label",), 4800, 2400, bytes(4800)
        )

    def test_boundaries_failures_and_separate_turns(self):
        self.assertEqual(panel.score(self.trial, None), {"no_endpoint": 1})
        self.assertEqual(
            panel.score(self.trial, 50),
            {"ended": 1, "early_endpoint": 1, "before_suffix": 1},
        )
        self.assertEqual(
            panel.score(self.trial, 100),
            {"ended": 1, "early_endpoint": 1, "before_suffix": 0},
        )
        self.assertEqual(panel.score(self.trial, 200)["early_endpoint"], 0)
        separate = replace(self.trial, kind="separate")
        self.assertEqual(
            panel.score(separate, 100),
            {
                "ended": 1,
                "crossed_second_onset": 1,
                "included_entire_second_request": 0,
            },
        )
        self.assertEqual(
            panel.score(separate, 200)["included_entire_second_request"], 1
        )

    def test_endpoint_reports_verification_boundary_and_closes_stream(self):
        stream = Mock()
        stream._active_check = None
        stream.poll.return_value = []

        def feed(block):
            if stream.audio.call_count == 2:
                stream._active_check = (object(),)

        stream.audio.side_effect = feed
        with patch.object(panel, "ReviewStream", return_value=stream) as provider:
            self.assertEqual(panel.endpoint(object(), self.trial, True), 100)
        self.assertTrue(provider.call_args.kwargs["extended_pauses"])
        stream.close.assert_called_once()
        self.assertEqual(stream.poll.call_count, 1)

    def test_receipt_retains_all_inputs_and_excludes_text(self):
        pending = replace(self.trial, ident="01")
        with (
            patch.dict(
                sys.modules, {"vosk": SimpleNamespace(Model=Mock(), SetLogLevel=Mock())}
            ),
            patch("voice.check_generalization.model_digest", return_value="model"),
            patch.object(panel, "trials", return_value=[self.trial, pending]),
            patch.object(panel, "endpoint", side_effect=[100, 250, 200, None]),
        ):
            result = panel.check(Path("."))
        self.assertNotIn("private label", json.dumps(result))
        group = result["groups"]["pairs"]
        self.assertEqual(group["current"]["early_endpoint"], 1)
        self.assertEqual(group["extended"]["no_endpoint"], 1)
        self.assertEqual(group["positive_latency"]["median_ms"], 150)
        self.assertEqual(group["previously_complete_positive_latency"]["measured"], 0)
        self.assertEqual([r["delta_ms"] for r in result["trials"]], [150, None])

    @unittest.skipUnless(importlib.util.find_spec("numpy"), "requires numpy")
    def test_frozen_panel_has_identical_prefixes_and_expected_cohorts(self):
        import numpy as np

        def clean_pair(case, seed):
            speech = np.concatenate(
                (np.ones(1200) * 500, np.zeros(case.pause_ms * 24), np.ones(1200) * 300)
            )
            return speech.astype("<i2").tobytes()

        descriptors = []
        ids = set()
        counts = Counter()
        intents = Counter()
        positive = None
        with (
            patch.object(
                panel, "_clause", return_value=np.arange(1200, dtype=float)
            ) as synth,
            patch.object(panel, "_clip", side_effect=clean_pair),
        ):
            for row in panel.trials():
                self.assertNotIn(row.ident, ids)
                ids.add(row.ident)
                counts[row.cohort] += 1
                if row.cohort == "pairs":
                    intents[row.kind] += 1
                    if row.ident.endswith("-positive"):
                        positive = row
                    else:
                        self.assertEqual(positive.ident[:2], row.ident[:2])
                        self.assertEqual(positive.labels, row.labels)
                        descriptors.append(
                            (
                                int(row.ident[:2]),
                                row.labels,
                                row.noise,
                                row.branch_sample,
                                row.kind,
                            )
                        )
                        end = 2 * row.branch_sample
                        self.assertEqual(positive.pcm[:end], row.pcm[:end])
        # Freeze the independently specified voices, words, scenes and offsets.
        clauses = [call.args for call in synth.call_args_list]
        manifest = json.dumps([clauses, descriptors], separators=(",", ":")).encode()
        self.assertEqual(
            hashlib.sha256(manifest).hexdigest(),
            "0c83a2efa9db60620d45541cbeaf9c428e7a7313e98c502b9df4219d089c0d95",
        )
        self.assertEqual(
            counts, {"pairs": 96, "long_controls": 24, "separate": 12, "fresh": 12}
        )
        self.assertEqual(
            intents,
            {
                "direct": 32,
                "repair": 16,
                "cancel": 12,
                "negate": 12,
                "alternatives": 12,
                "other_action": 12,
            },
        )


if __name__ == "__main__":
    unittest.main()
