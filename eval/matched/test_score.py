import unittest
from unittest.mock import patch

from eval.matched.__main__ import attended_pairs
from eval.matched.score import SCHEMA, score


def completed_trial(participant="glide-motion-adapter"):
    return {
        "schema": SCHEMA,
        "seed": 1,
        "scenario": "relocate",
        "participant": participant,
        "platform": "Linux",
        "browser": "Chromium",
        "browserVersion": "160.0",
        "goMs": 1238,
        "stopMs": None,
        "effectMs": 1299,
        "hiddenMs": None,
        "events": [
            {
                "kind": kind,
                "t": elapsed,
                "trusted": True,
                "primary": True,
                "point": [426, 139],
                "marker": [426, 139],
            }
            for kind, elapsed in (("pointerdown", 1293), ("click", 1299))
        ],
        "overflow": 0,
        "assists": 0,
        "endMs": 5500,
    }


class MatchedScoreTests(unittest.TestCase):
    def test_recomputes_effect_and_location(self):
        receipt = completed_trial()
        self.assertTrue(score(receipt)["passed"])
        for event in receipt["events"]:
            event["point"] = event["marker"] = [135, 131]
        result = score(receipt)
        self.assertFalse(result["passed"])
        self.assertEqual(set(result["errors"]), {"marker-mismatch", "effect-mismatch"})
        self.assertEqual(result["stray_pointerdowns"], 1)

    def test_rejects_click_without_pointerdown(self):
        receipt = completed_trial()
        receipt["events"].pop(0)
        result = score(receipt)
        self.assertFalse(result["passed"])
        self.assertEqual(result["outcome"], "miss")

    def test_rejects_short_observation_and_hidden_tab(self):
        receipt = completed_trial()
        receipt["endMs"] = 1500
        receipt["hiddenMs"] = 1130
        self.assertEqual(
            set(score(receipt)["errors"]), {"short-observation", "tab-hidden"}
        )

    def test_rejects_unknown_fields_and_unordered_events(self):
        receipt = completed_trial()
        with (
            patch.dict(receipt, unexpected="x"),
            self.assertRaisesRegex(ValueError, "Unexpected receipt fields"),
        ):
            score(receipt)
        receipt["events"].reverse()
        with self.assertRaisesRegex(ValueError, "Invalid event stream"):
            score(receipt)

    def test_cancellation_requires_cue_and_observation_tail(self):
        receipt = completed_trial()
        receipt.update(
            scenario="cancel", goMs=None, stopMs=849, effectMs=None, events=[]
        )
        self.assertEqual(score(receipt)["outcome"], "cancel-failed")
        receipt.update(stopMs=900, endMs=3000)
        self.assertEqual(score(receipt)["errors"], ["short-post-stop-observation"])
        receipt["endMs"] = 3120
        self.assertTrue(score(receipt)["passed"])

    def test_pairs_only_unique_attended_receipts_in_the_same_environment(self):
        def row(participant, **config):
            receipt = completed_trial(participant)
            receipt.update(config)
            return {"receipt": receipt, "score": score(receipt)}

        glide = row("glide-attended")
        other_host = row("skydive-attended", platform="Darwin")
        adapter = row("glide-motion-adapter")
        skydive = row("skydive-attended")
        self.assertEqual(attended_pairs([glide, other_host, adapter]), [])
        matches = attended_pairs([glide, other_host, adapter, skydive])
        self.assertEqual(
            set(matches[0]["products"]), {"glide-attended", "skydive-attended"}
        )
        self.assertNotIn("products", attended_pairs([glide, skydive, glide])[0])
