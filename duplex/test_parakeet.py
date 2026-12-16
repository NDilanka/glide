"""Fast Parakeet adapter checks and an opt-in local generated-speech replay."""

import hashlib
import importlib.util
import os
import shutil
import struct
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from . import parakeet

_HAS_NUMPY = importlib.util.find_spec("numpy") is not None
_PCM = struct.pack("<6h", -32768, 10000, 20000, -16384, 0, 32767) * 20


class ParakeetTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        checks = {}
        for name in parakeet._ASSETS:
            data = name.encode()
            (self.root / name).write_bytes(data)
            checks[name] = hashlib.sha256(data).hexdigest()
        self.enterContext(patch.object(parakeet, "_ASSETS", checks))
        self.loader = Mock()
        runtime = SimpleNamespace(
            OfflineRecognizer=SimpleNamespace(from_transducer=self.loader)
        )
        self.enterContext(patch.dict(sys.modules, {"sherpa_onnx": runtime}))

    def test_missing_and_modified_assets_refused_before_native_load(self):
        for name in parakeet._ASSETS:
            with self.subTest(name=name):
                p = self.root / name
                p.unlink()
                with self.assertRaises(FileNotFoundError) as missing:
                    parakeet.Parakeet(self.root)
                self.assertNotIn(str(self.root), str(missing.exception))
                p.write_bytes(b"changed")
                with self.assertRaises(ValueError):
                    parakeet.Parakeet(self.root)
                p.write_bytes(name.encode())
        self.loader.assert_not_called()

    def test_missing_dependency_and_native_load_error_are_sanitized(self):
        with (
            patch.dict(sys.modules, {"sherpa_onnx": None}),
            self.assertRaisesRegex(RuntimeError, "runtime is unavailable"),
        ):
            parakeet.Parakeet(self.root)
        self.loader.side_effect = RuntimeError(str(self.root))
        with self.assertRaises(RuntimeError) as error:
            parakeet.Parakeet(self.root)
        self.assertNotIn(str(self.root), str(error.exception))
        self.assertTrue(error.exception.__suppress_context__)

    def test_verified_paths_and_cpu_only_two_threads(self):
        parakeet.Parakeet(self.root)
        config = self.loader.call_args.kwargs
        self.assertEqual(
            config,
            {
                "tokens": str(self.root / "tokens.txt"),
                "encoder": str(self.root / "encoder.int8.onnx"),
                "decoder": str(self.root / "decoder.int8.onnx"),
                "joiner": str(self.root / "joiner.int8.onnx"),
                "num_threads": 2,
                "provider": "cpu",
                "model_type": "nemo_transducer",
                "debug": False,
            },
        )

    def test_invalid_input_and_silence_skip_inference(self):
        model = parakeet.Parakeet(self.root)
        for payload in (bytearray(_PCM), None, "words", memoryview(_PCM)):
            with self.subTest(kind=type(payload)), self.assertRaises(TypeError):
                model.transcribe(payload)
        for payload in (b"", b"1", bytes(239), bytes(238), bytes(960002)):
            with self.subTest(size=len(payload)), self.assertRaises(ValueError):
                model.transcribe(payload)
        self.assertEqual(model.transcribe(bytes(240)), "")
        self.assertEqual(model.transcribe(bytes(960000)), "")
        self.loader.return_value.create_stream.assert_not_called()

    @unittest.skipUnless(_HAS_NUMPY, "Waveform checks require NumPy")
    def test_interpolation_signed_samples_and_maximum_length(self):
        import numpy as np

        model = parakeet.Parakeet(self.root)
        stream = self.loader.return_value.create_stream.return_value
        stream.result.text = "  Heard. "
        self.assertEqual(model.transcribe(_PCM), "Heard.")
        rate, waveform = stream.accept_waveform.call_args.args
        self.assertEqual(rate, 16000)
        self.assertEqual(waveform.dtype, np.float32)
        self.assertEqual(len(waveform), 80)
        np.testing.assert_array_equal(
            waveform[:4],
            np.array([-32768, 15000, -16384, 16383.5], dtype=np.float32) / 32768,
        )
        self.assertEqual(model.transcribe(_PCM * 4000), "Heard.")
        self.assertEqual(len(stream.accept_waveform.call_args.args[1]), 320000)

    @unittest.skipUnless(_HAS_NUMPY, "Waveform checks require NumPy")
    def test_inference_faults_are_sanitized_and_recoverable(self):
        model = parakeet.Parakeet(self.root)
        engine = self.loader.return_value
        engine.decode_stream.side_effect = RuntimeError("private words and directory")
        with self.assertRaisesRegex(
            RuntimeError, "^Local Parakeet transcription failed"
        ) as error:
            model.transcribe(_PCM)
        self.assertTrue(error.exception.__suppress_context__)
        engine.decode_stream.side_effect = None
        for value in (None, b"words", "a" * 2049):
            engine.create_stream.return_value.result.text = value
            with self.assertRaisesRegex(
                RuntimeError, "Invalid local Parakeet transcript"
            ):
                model.transcribe(_PCM)
        engine.create_stream.return_value.result.text = ""
        self.assertEqual(model.transcribe(_PCM), "")

    @unittest.skipUnless(_HAS_NUMPY, "Waveform checks require NumPy")
    def test_concurrent_calls_serialize_the_entire_native_stream_lifetime(self):
        model = parakeet.Parakeet(self.root)
        engine = self.loader.return_value
        first, second = Mock(), Mock()
        first.result.text, second.result.text = "first", "second"
        engine.create_stream.side_effect = [first, second]
        entered, release, attempted, second_stream = Event(), Event(), Event(), Event()
        second.accept_waveform.side_effect = lambda *_: second_stream.set()

        def decode(stream):
            if stream is first:
                entered.set()
                self.assertTrue(release.wait(3))

        def second_call():
            attempted.set()
            return model.transcribe(_PCM)

        engine.decode_stream.side_effect = decode
        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(model.transcribe, _PCM)
            try:
                self.assertTrue(entered.wait(2))
                b = pool.submit(second_call)
                self.assertTrue(attempted.wait(2))
                self.assertFalse(second_stream.wait(0.08))
                self.assertEqual(engine.create_stream.call_count, 1)
            finally:
                release.set()
            self.assertEqual((a.result(), b.result()), ("first", "second"))


class LocalParakeetReplay(unittest.TestCase):
    def test_generated_repair_and_negative(self):
        path = os.environ.get("GLIDE_PARAKEET_MODEL")
        if not path or not shutil.which("ffmpeg"):
            self.skipTest(
                "Set GLIDE_PARAKEET_MODEL and install FFmpeg/Flite for real replay"
            )
        from voice.test_followup import synthesize_question

        model = parakeet.Parakeet(Path(path))
        for words in (
            "show the music actually the weather",
            "do not show the calendar",
        ):
            with self.subTest(words=words):
                text = model.transcribe(synthesize_question(24000, words, "slt"))
                self.assertEqual(text.casefold().rstrip("."), words)
