"""Explicit save, inspection and editor-only loading for local drafts."""

import tkinter as tk
from tkinter import messagebox, ttk

if __package__:
    from .draft_store import DraftError, DraftExists, DraftStore
else:
    from draft_store import DraftError, DraftExists, DraftStore


class DraftDialog(tk.Toplevel):
    def __init__(self, root, current_text, on_load, *, store=None):
        super().__init__(root)
        self.store = store if store is not None else DraftStore()
        self.current_text = current_text
        self.on_load = on_load
        self.title("Saved drafts")
        self.transient(root)
        self.minsize(565, 400)
        self.bind("<Escape>", lambda _: self.destroy())

        content = ttk.Frame(self, padding=16)
        content.pack(fill="both", expand=True)
        content.columnconfigure(1, weight=1)
        content.rowconfigure(4, weight=1)
        ttk.Label(content, text="Current instruction").grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        current = tk.Text(content, height=3, width=44, wrap="word")
        current.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 8))
        self.show_text(current, self.current_text)

        save_frame = ttk.Frame(content)
        save_frame.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        ttk.Label(save_frame, text="Draft name").pack(side="left")
        self.name = tk.StringVar(self)
        name_entry = ttk.Entry(save_frame, textvariable=self.name)
        name_entry.pack(side="left", fill="x", expand=True, padx=8)
        ttk.Button(save_frame, text="Save current instruction", command=self.save).pack(
            side="right"
        )

        ttk.Label(content, text="Saved drafts").grid(row=3, column=0, sticky="w")
        ttk.Label(content, text="Selected instruction").grid(
            row=3, column=1, sticky="w", padx=(8, 0)
        )
        saved_group = ttk.Frame(content)
        saved_group.grid(row=4, column=0, sticky="nsew", pady=(4, 8))
        self.saved = tk.Listbox(saved_group, height=7, width=22, exportselection=False)
        self.saved.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(saved_group, command=self.saved.yview)
        scroll.pack(side="right", fill="y")
        self.saved.configure(yscrollcommand=scroll.set)
        self.saved.bind("<<ListboxSelect>>", self.inspect)
        self.preview = tk.Text(
            content, height=7, width=44, wrap="word", state="disabled"
        )
        self.preview.grid(row=4, column=1, sticky="nsew", padx=(8, 0), pady=(4, 8))

        buttons = ttk.Frame(content)
        buttons.grid(row=5, column=0, columnspan=2, sticky="ew")
        self.load_button = ttk.Button(
            buttons, text="Load into editor", command=self.load
        )
        self.delete_button = ttk.Button(
            buttons, text="Delete draft…", command=self.delete
        )
        self.reset_button = ttk.Button(
            buttons, text="Reset saved drafts…", command=self.reset
        )
        for button in (self.load_button, self.delete_button, self.reset_button):
            button.pack(side="left", padx=(0, 6))
        ttk.Button(buttons, text="Close", command=self.destroy).pack(side="right")

        self.status = tk.StringVar(self)
        ttk.Label(content, textvariable=self.status, wraplength=520).grid(
            row=6, column=0, columnspan=2, sticky="w", pady=(8, 2)
        )
        ttk.Label(
            content, text="Drafts are stored locally in plaintext at this path."
        ).grid(row=7, column=0, columnspan=2, sticky="w")
        self.storage_path = tk.StringVar(self, value=str(self.store.path))
        ttk.Entry(content, textvariable=self.storage_path, state="readonly").grid(
            row=8, column=0, columnspan=2, sticky="ew", pady=(4, 0)
        )

        self.refresh()
        name_entry.focus_set()
        self.grab_set()

    @staticmethod
    def show_text(widget, text):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.configure(state="disabled")

    def selected_name(self):
        selection = self.saved.curselection()
        return self.saved.get(selection[0]) if selection else None

    def refresh(self, select=None):
        self.saved.delete(0, "end")
        try:
            for index, name in enumerate(self.store.list_names()):
                self.saved.insert("end", name)
                if select is not None and name.casefold() == select.casefold():
                    self.saved.selection_set(index)
                    self.saved.see(index)
        except DraftError as error:
            self.status.set(str(error))
        self.inspect()
        self.reset_button.state(["!disabled" if self.saved.size() else "disabled"])

    def inspect(self, _event=None):
        name = self.selected_name()
        text = None
        if name is not None:
            try:
                text = self.store.get(name)
            except DraftError as error:
                self.status.set(str(error))
        self.show_text(self.preview, text if text is not None else "")
        for button in (self.load_button, self.delete_button):
            button.state(["!disabled" if text is not None else "disabled"])

    def save(self):
        name = self.name.get().strip()
        try:
            try:
                self.store.save(name, self.current_text)
            except DraftExists:
                if not messagebox.askyesno(
                    "Replace draft",
                    f"Replace the instruction in {name!r}?",
                    parent=self,
                ):
                    return
                self.store.save(name, self.current_text, replace=True)
        except DraftError as error:
            self.status.set(str(error))
            return
        self.status.set("Draft saved.")
        self.refresh(select=name)

    def load(self):
        name = self.selected_name()
        if name is None:
            return
        try:
            text = self.store.get(name)
        except DraftError as error:
            self.status.set(str(error))
            return
        if text is None:
            self.status.set("That draft was removed.")
            self.refresh()
            return
        self.on_load(text)
        self.destroy()

    def delete(self):
        name = self.selected_name()
        if name is None or not messagebox.askyesno(
            "Delete draft", f"Delete {name!r}?", parent=self
        ):
            return
        try:
            removed = self.store.delete(name)
        except DraftError as error:
            self.status.set(str(error))
            return
        self.status.set(
            "Draft deleted." if removed else "That draft was already removed."
        )
        self.refresh()

    def reset(self):
        if not messagebox.askyesno(
            "Reset saved drafts",
            "Delete all saved drafts from this machine?",
            parent=self,
        ):
            return
        try:
            self.store.reset()
        except DraftError as error:
            self.status.set(str(error))
            return
        self.status.set("Saved drafts cleared.")
        self.refresh()
