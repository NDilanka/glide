"""Exercise optional cross-decoder decisions on complete, bounded endpoints."""

import json
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from .followup import Followup
from .test_question_verifier import scored


class ConsensusTests(unittest.TestCase):
    def endpoint(self, primary, alternate, independent, *, strict=False, size=1600):
        recognize = Mock()
        recognize.Result.return_value = json.dumps(primary)
        verifier = Mock(return_value=independent) if independent is not None else None
        probe = Mock()
        with (
            patch.dict(
                sys.modules, vosk=SimpleNamespace(KaldiRecognizer=lambda *a: recognize)
            ),
            patch("voice.followup.slower_reading", return_value=alternate),
        ):
            capture = Followup(None, 16000, verifier, probe=probe, strict_review=strict)
            answer = capture.feed(bytes(size))
        if verifier is not None and size <= 8 * 16000:
            verifier.assert_called_once()
        probe.assert_called_once()
        return answer, capture.suggestion

    def test_confident_unrecognized_opening_can_yield_an_editable_question(self):
        words = "could you see the reflection"
        primary = scored("good you see the reflection")
        self.assertEqual(self.endpoint(primary, {}, words), (None, words))

    def test_substitution_requires_confident_reread_and_independent_agreement(self):
        words = "can you see the reflection"
        primary = scored("ten you see the reflection", [(0, 0.4)])
        self.assertEqual(self.endpoint(primary, scored(words), words), (words, None))
        for alternate in (primary, scored(words, [(0, 0.3)])):
            self.assertEqual(self.endpoint(primary, alternate, words), (None, words))
        self.assertEqual(
            self.endpoint(primary, scored(words), words, strict=True), (None, words)
        )

    def test_unsafe_reread_blocks_both_paths(self):
        words = "can you see the reflection"
        primary = scored("ten you see the reflection", [(0, 0.4)])
        for transcript in ("do not read the reflection", "delete the reflection"):
            self.assertEqual(
                self.endpoint(primary, scored(transcript), words), (None, None)
            )

    def test_strict_checks_every_proposed_answer_including_the_slow_retry(self):
        question = "where is the copper wire"
        different = "where is the proper wire"
        for primary in (scored(question), scored(question, [(3, 0.25)])):
            for heard, expected in (
                (question, (question, None)),
                (different, (None, different)),
                ("where is the copper wire then cancel it", (None, None)),
                ("where is the wire that is not copper", (None, None)),
                ("", (None, None)),
            ):
                with self.subTest(primary=primary, heard=heard):
                    self.assertEqual(
                        self.endpoint(primary, scored(question), heard, strict=True),
                        expected,
                    )

    def test_strict_requires_a_verifier_and_bounded_audio(self):
        question = "where is the copper wire"
        primary = scored(question)
        self.assertEqual(self.endpoint(primary, {}, None, strict=True), (None, None))
        self.assertEqual(
            self.endpoint(primary, {}, question, strict=True, size=128002), (None, None)
        )

    def test_commands_reported_speech_and_unrelated_words_cannot_yield_a_draft(self):
        question = "where is the copper wire"
        for words in (
            "click where is the copper wire",
            "she said where is the copper wire",
            "could you open the copper wire",
            "the birds are calling loudly",
        ):
            self.assertEqual(self.endpoint(scored(words), {}, question), (None, None))
