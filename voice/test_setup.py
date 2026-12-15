import hashlib
import io
import tarfile
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from voice import setup


class VoiceSetupTests(unittest.TestCase):
    def test_preview_has_no_side_effects_and_conflicting_path_is_refused(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(setup.sys, "prefix", "panel-env"),
            patch.object(setup, "install") as install,
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(setup.main(["--models-dir", directory, "--keyword"]), 0)
            self.assertEqual(list(Path(directory).iterdir()), [])
            Path(directory, setup.VOSK.name).write_text("existing", encoding="utf-8")
            self.assertEqual(setup.main(["--models-dir", directory, "--install"]), 1)
            self.assertEqual(Path(directory, setup.VOSK.name).read_text(), "existing")
            install.assert_not_called()

    def test_download_rejects_corrupt_data(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(
                setup.urllib.request, "urlopen", return_value=io.BytesIO(b"bad")
            ),
            redirect_stdout(io.StringIO()),
            self.assertRaisesRegex(ValueError, "failed SHA-256"),
        ):
            setup.download(replace(setup.VOSK, size=3), Path(directory, "invalid.zip"))

    def test_zip_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "archive.zip"
            destination = root / setup.VOSK.name
            destination.mkdir()
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr(f"{setup.VOSK.name}/../escaped.txt", "escape")
            with self.assertRaisesRegex(ValueError, "Unexpected model archive path"):
                setup.extract(setup.VOSK, archive, destination)
            self.assertFalse((root / "escaped.txt").exists())

    def test_tar_rejects_links(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive = root / "archive.tar.bz2"
            destination = root / setup.KEYWORD.name
            destination.mkdir()
            with tarfile.open(archive, "w:bz2") as bundle:
                link = tarfile.TarInfo(f"{setup.KEYWORD.name}/tokens.txt")
                link.type = tarfile.SYMTYPE
                link.linkname = "../outside-file"
                bundle.addfile(link)
            with self.assertRaisesRegex(ValueError, "non-regular member"):
                setup.extract(setup.KEYWORD, archive, destination)
            self.assertEqual(list(destination.iterdir()), [])

    def test_failed_install_cleans_its_model_folders(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(setup, "download"),
            patch.object(setup, "extract"),
            patch.object(setup, "install_packages", side_effect=OSError("unavailable")),
        ):
            root = Path(directory)
            existing = root / "existing"
            existing.mkdir()
            with self.assertRaisesRegex(OSError, "unavailable"):
                setup.install((setup.VOSK,), root, False)
            self.assertEqual(list(root.iterdir()), [existing])

    def test_repair_checks_pinned_files_and_installs_only_packages(self):
        content = b"example"
        digest = hashlib.sha256(b"asset\0" + hashlib.sha256(content).digest())
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(setup.sys, "prefix", "panel-env"),
            patch.object(setup, "install_packages") as packages,
            patch.object(setup, "download") as download,
            patch.object(setup, "extract") as extract,
            redirect_stdout(io.StringIO()),
        ):
            folders = []
            for model in (setup.VOSK, setup.KEYWORD):
                folder = Path(directory, model.name)
                folder.mkdir()
                (folder / "asset").write_bytes(content)
                folders.append(folder)
            pinned = {
                "extracted_size": len(content),
                "extracted_sha256": digest.hexdigest(),
            }
            with (
                patch.object(setup, "VOSK", replace(setup.VOSK, **pinned)),
                patch.object(setup, "KEYWORD", replace(setup.KEYWORD, **pinned)),
            ):
                self.assertEqual(
                    setup.main(
                        ["--models-dir", directory, "--repair-deps", "--keyword"]
                    ),
                    0,
                )
            self.assertEqual(set(Path(directory).iterdir()), set(folders))
            for folder in folders:
                self.assertEqual((folder / "asset").read_bytes(), content)
            packages.assert_called_once()
            self.assertEqual(packages.call_args.args[1:], (True, False))
            download.assert_not_called()
            extract.assert_not_called()

    def test_repair_refuses_changed_asset_before_installing_packages(self):
        digest = hashlib.sha256(b"asset\0" + hashlib.sha256(b"good").digest())
        model = replace(
            setup.VOSK, extracted_size=4, extracted_sha256=digest.hexdigest()
        )
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(setup, "install_packages") as packages,
        ):
            folder = Path(directory, model.name)
            folder.mkdir()
            (folder / "asset").write_bytes(b"oops")
            with self.assertRaisesRegex(ValueError, "failed SHA-256 verification"):
                setup.install((model,), Path(directory), False, repair=True)
            self.assertEqual((folder / "asset").read_bytes(), b"oops")
            packages.assert_not_called()


if __name__ == "__main__":
    unittest.main()
