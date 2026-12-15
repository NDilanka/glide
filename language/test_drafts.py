import gc
import sqlite3
import tempfile
import tkinter as tk
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from language.draft_dialog import DraftDialog
from language.draft_store import DraftError, DraftExists, DraftStore

EXACT = "  Create a document saying “Café & <samples>.”  \nSecond line. "


class DraftStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(self.temp) / "drafts" / "saved.sqlite3"
        self.store = DraftStore(self.path)

    def test_empty_store_reads_and_removals_create_nothing(self):
        self.assertEqual(self.store.list_names(), [])
        self.assertIsNone(self.store.get("Example"))
        self.assertFalse(self.store.delete("Example"))
        self.assertEqual(self.store.reset(), 0)
        self.assertFalse(self.path.parent.exists())

    def test_explicit_names_persist_exact_text_and_require_replacement(self):
        self.store.save("  Weekend  ", EXACT)
        self.store.save("A second draft", "Pin Fern")
        reopened = DraftStore(self.path)
        self.assertEqual(reopened.list_names(), ["A second draft", "Weekend"])
        self.assertEqual(reopened.get("WEEKEND"), EXACT)
        with self.assertRaises(DraftExists):
            reopened.save("weekend", "replacement")
        self.assertEqual(reopened.get("Weekend"), EXACT)
        reopened.save("weekend", "replacement", replace=True)
        self.assertEqual(self.store.get("Weekend"), "replacement")
        self.assertEqual(reopened.list_names(), ["A second draft", "Weekend"])
        self.assertTrue(reopened.delete("Weekend"))
        self.assertFalse(reopened.delete("Weekend"))
        self.assertEqual(self.store.reset(), 1)
        self.assertEqual(DraftStore(self.path).list_names(), [])

    def test_simultaneous_saves_do_not_drop_drafts(self):
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(
                pool.map(
                    lambda number: DraftStore(self.path).save(f"Draft {number}", EXACT),
                    range(12),
                )
            )
        self.assertEqual(len(self.store.list_names()), 12)
        self.assertEqual(self.store.get("Draft 11"), EXACT)

    def test_unrelated_database_is_never_reset_or_overwritten(self):
        self.path.parent.mkdir()
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TABLE unrelated (label TEXT)")
        before = self.path.read_bytes()
        with self.assertRaises(DraftError):
            self.store.reset()
        with self.assertRaises(DraftError):
            self.store.save("Weekend", EXACT)
        self.assertEqual(self.path.read_bytes(), before)


class DraftDialogTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.root.withdraw()
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.store = DraftStore(Path(temp) / "saved.sqlite3")

    def tearDown(self):
        self.root.destroy()
        self.root = None
        # Tk objects must be collected on this thread before the store concurrency test.
        gc.collect()

    def test_open_save_inspect_and_load_only_draft_text(self):
        load = Mock()
        dialog = DraftDialog(self.root, EXACT, load, store=self.store)
        self.assertFalse(self.store.path.exists())
        self.assertEqual(dialog.storage_path.get(), str(self.store.path))
        self.assertTrue(dialog.load_button.instate(["disabled"]))
        dialog.name.set("Weekend")
        dialog.save()
        self.assertEqual(dialog.preview.get("1.0", "end-1c"), EXACT)
        self.assertEqual(self.store.get("Weekend"), EXACT)
        load.assert_not_called()
        dialog.load_button.invoke()
        load.assert_called_once_with(EXACT)
        self.assertFalse(dialog.winfo_exists())

    def test_delete_and_reset_require_confirmation(self):
        self.store.save("One", "A")
        self.store.save("Two", "B")
        load = Mock()
        dialog = DraftDialog(self.root, "", load, store=self.store)
        dialog.refresh(select="One")
        with patch(
            "language.draft_dialog.messagebox.askyesno",
            side_effect=[False, True, False, True],
        ):
            dialog.delete_button.invoke()
            self.assertEqual(self.store.list_names(), ["One", "Two"])
            dialog.delete_button.invoke()
            self.assertEqual(self.store.list_names(), ["Two"])
            dialog.reset_button.invoke()
            self.assertEqual(self.store.list_names(), ["Two"])
            dialog.reset_button.invoke()
            self.assertEqual(self.store.list_names(), [])
        load.assert_not_called()


if __name__ == "__main__":
    unittest.main()
