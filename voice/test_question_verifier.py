"""Bounded independent corroboration for uncertain question endpoints."""

import json
import tempfile
import unittest
from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from unittest.mock import Mock, patch

from .followup import Followup
from .question_verifier import _FILES, QuestionVerifier, _whisper_samples, _whisper_text


def scored(text, scores=()):
    return {
        "text": text,
        "result": [
            {"word": w, "conf": dict(scores).get(i, 1.0)}
            for i, w in enumerate(text.split())
        ],
    }


class QuestionVerifierTests(unittest.TestCase):
    def run_endpoint(self, primary, alternate, independent, data=b"\x00\x00"):
        recognizer = Mock()
        recognizer.Result.return_value = json.dumps(primary)
        verifier = Mock(return_value=independent)
        with (
            patch.dict(
                "sys.modules",
                vosk=SimpleNamespace(KaldiRecognizer=lambda *a: recognizer),
            ),
            patch("voice.followup.slower_reading", return_value=alternate),
        ):
            answer = Followup(None, 16000, verifier).feed(data)
        return answer, verifier.called

    def test_uncertain_independent_words_stay_in_the_review_field(self):
        weak = scored("why are the lights green", [(4, 0.58)])
        recognizer = Mock()
        recognizer.Result.return_value = json.dumps(weak)
        verifier = Mock(return_value="why are the lights red")
        with (
            patch.dict(
                "sys.modules",
                vosk=SimpleNamespace(KaldiRecognizer=lambda *a: recognizer),
            ),
            patch("voice.followup.slower_reading", return_value=weak),
        ):
            decoder = Followup(None, 16000, verifier)
            self.assertIsNone(decoder.feed(bytes(1600)))
            self.assertEqual(decoder.suggestion, "why are the lights red")
            verifier.assert_called_once()
            decoder.reset()
            self.assertIsNone(decoder.suggestion)
            verifier.return_value = "please click there"
            self.assertIsNone(decoder.feed(bytes(1600)))
            self.assertIsNone(decoder.suggestion)

    def test_agreement_can_resolve_one_marginal_word(self):
        text = "why are the lights green"
        primary = scored(text, [(4, 0.58)])
        self.assertEqual(self.run_endpoint(primary, primary, text), (text, True))
        for heard in (
            "why are the lights red",
            "why are lights green",
            "turn the lights green",
        ):
            self.assertEqual(self.run_endpoint(primary, primary, heard), (None, True))
        for scores in ([(4, 0.05)], [(1, 0.6), (4, 0.6)]):
            uncertain = scored(text, scores)
            self.assertEqual(
                self.run_endpoint(uncertain, uncertain, text), (None, True)
            )

    def test_conflicting_polarity_or_action(self):
        text = "why are the lights green"
        primary = scored(text, [(4, 0.58)])
        for other in (
            "why are the lights not green",
            "why are the lights green then click here",
        ):
            self.assertEqual(
                self.run_endpoint(primary, scored(other), text), (None, True)
            )
            self.assertEqual(self.run_endpoint(primary, primary, other), (None, True))

    def test_deletion_preserves_remaining_scores(self):
        text = "what are um those numbers"
        clean = "what are those numbers"
        for scores, answer in (([(2, 0.1)], clean), ([(2, 0.1), (4, 0.52)], None)):
            primary = scored(text, scores)
            self.assertEqual(self.run_endpoint(primary, primary, clean), (answer, True))

    def test_skip_on_decision_unsupported_or_long(self):
        text = "why are the lights green"
        weak = scored(text, [(4, 0.58)])
        self.assertEqual(self.run_endpoint(scored(text), {}, ""), (text, False))
        self.assertEqual(self.run_endpoint(weak, scored(text), ""), (text, False))
        command = scored("can you turn the lights green", [(1, 0.5)])
        self.assertEqual(self.run_endpoint(command, {}, text), (None, False))
        self.assertEqual(
            self.run_endpoint(weak, weak, text, bytes(128002)), (None, False)
        )

    def test_model_integrity_precedes_native_loading(self):
        engine = Mock()
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict("sys.modules", sherpa_onnx=engine),
        ):
            with self.assertRaises(FileNotFoundError):
                QuestionVerifier(directory)
            (Path(directory) / next(iter(_FILES))).write_bytes(b"corrupt")
            with self.assertRaises(ValueError):
                QuestionVerifier(directory)
            engine.OfflineRecognizer.from_transducer.assert_not_called()

    def test_reject_malformed_or_unbounded_pcm_before_allocating_stream(self):
        verifier = QuestionVerifier.__new__(QuestionVerifier)
        verifier._engine = Mock()
        for pcm, rate in (
            (b"", 16000),
            (bytes(8001), 16000),
            (bytes(128002), 16000),
            (bytes(8192), 0),
        ):
            self.assertEqual(verifier(pcm, rate), "")
        verifier._engine.create_stream.assert_not_called()

    def test_whisper_normalization_keeps_contractions_and_digits(self):
        self.assertEqual(
            _whisper_text("Why isn’t Version 3 ready?"), "why isn't version 3 ready"
        )
        for transcript in (
            "[What is the title?]",
            "What is (noise) playing?",
            "<|nospeech|>",
        ):
            self.assertEqual(_whisper_text(transcript), "")

    def test_whisper_id_uses_verified_model_contents_only(self):
        from .question_verifier import _WHISPER_SHA256, _WHISPER_SMALL_SHA256

        for expected, digest in (
            ("base.en", _WHISPER_SHA256),
            ("small.en", _WHISPER_SMALL_SHA256),
        ):
            with (
                tempfile.TemporaryDirectory() as directory,
                patch.dict(
                    "sys.modules", {"pywhispercpp.model": SimpleNamespace(Model=Mock())}
                ),
                patch("hashlib.file_digest") as hasher,
            ):
                model = Path(directory) / "private.bin"
                model.write_bytes(b"test")
                hasher.return_value.hexdigest.return_value = digest
                self.assertEqual(QuestionVerifier(model).model_id, expected)
                hasher.assert_called_once()

    def test_whisper_rejects_unpinned_file_before_loading(self):
        with tempfile.TemporaryDirectory() as directory:
            model = Path(directory) / "local.bin"
            model.write_bytes(b"corrupt")
            with self.assertRaisesRegex(ValueError, "Unexpected Whisper"):
                QuestionVerifier(model)

    def test_whisper_resampler_preserves_speech_band_and_rejects_alias(self):
        import numpy as np

        for rate in (44100, 48000):
            t = np.arange(rate) / rate
            for hz, bounds in ((1000, (0.65, 0.75)), (12000, (0, 0.01))):
                wave = np.sin(2 * np.pi * hz * t).astype(np.float32)
                resampled = _whisper_samples(wave, rate)
                self.assertEqual((len(resampled), resampled.dtype), (16000, np.float32))
                rms = np.sqrt(np.mean(resampled[100:-100] ** 2))
                self.assertLessEqual(bounds[0], rms)
                self.assertLess(rms, bounds[1])

    def test_score_comes_from_the_same_single_segment_as_the_words(self):
        verifier = QuestionVerifier.__new__(QuestionVerifier)
        verifier._whisper = Mock()
        verifier._lock = Lock()
        transcribe = verifier._whisper.transcribe
        transcribe.return_value = [
            SimpleNamespace(text="Where is it?", probability=0.85)
        ]
        self.assertEqual(
            verifier.transcribe(bytes(32000), 16000), ("where is it", 0.85)
        )
        self.assertEqual(transcribe.call_count, 1)
        self.assertTrue(transcribe.call_args.kwargs["extract_probability"])
        self.assertEqual(verifier(bytes(32000), 16000), "where is it")
        self.assertFalse(transcribe.call_args.kwargs["extract_probability"])
        transcribe.return_value.append(SimpleNamespace(text="Extra", probability=1))
        self.assertIsNone(verifier.transcribe(bytes(32000), 16000)[1])

    def test_overlapping_whisper_call_abstains(self):
        verifier = QuestionVerifier.__new__(QuestionVerifier)
        verifier._whisper = Mock()
        verifier._lock = Lock()
        with verifier._lock:
            self.assertEqual(verifier(bytes(32000), 16000), "")
        verifier._whisper.transcribe.assert_not_called()
