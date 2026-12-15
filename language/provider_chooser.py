"""Select the on-device GGUF or a numeric loopback planner for this panel."""

import tkinter as tk
from tkinter import ttk

from provider import OpenAIChatModel


class ProviderChooser(tk.Toplevel):
    def __init__(self, parent, current, apply):
        super().__init__(parent)
        self.title("Planner settings")
        self.transient(parent)
        self.resizable(True, False)
        self.apply_choice = apply
        self.mode = tk.StringVar(self, "stream" if current else "gguf")
        self.url = tk.StringVar(self, current[0] if current else "http://127.0.0.1:8080/v1")
        self.alias = tk.StringVar(self, current[1] if current else "qwen-0.5b")
        self.fallback = tk.BooleanVar(self, current[2] if current else False)
        self.error = tk.StringVar(self)

        box = ttk.Frame(self, padding=16)
        box.pack(fill="both", expand=True)
        box.columnconfigure(1, weight=1)
        for row, (value, title) in enumerate([
            ("gguf", "Use the installed GGUF"),
            ("stream", "Use a local streaming server"),
        ]):
            ttk.Radiobutton(box, text=title, value=value, variable=self.mode,
                            command=self.update_fields).grid(row=row, columnspan=2, sticky="w")

        ttk.Label(box, text="Local API URL").grid(row=2, column=0, sticky="w", pady=5)
        self.url_entry = ttk.Entry(box, textvariable=self.url, width=38)
        self.url_entry.grid(row=2, column=1, sticky="ew", padx=(12, 0))
        ttk.Label(box, text="Model alias").grid(row=3, column=0, sticky="w", pady=5)
        self.alias_entry = ttk.Combobox(box, textvariable=self.alias, values=("qwen-0.5b", "qwen-1.5b"))
        self.alias_entry.grid(row=3, column=1, sticky="ew", padx=(12, 0))
        self.fallback_button = ttk.Checkbutton(
            box, text="Use the installed GGUF if the connection fails",
            variable=self.fallback,
        )
        self.fallback_button.grid(row=4, columnspan=2, sticky="w", pady=(5, 0))
        ttk.Label(
            box, wraplength=390,
            text="Start the local server before selecting Plan. Glide sends planning instructions and request text to that server.",
        ).grid(row=5, columnspan=2, sticky="w", pady=(7, 0))
        ttk.Label(box, textvariable=self.error, wraplength=390, foreground="#972f37").grid(
            row=6, columnspan=2, sticky="w", pady=3)
        buttons = ttk.Frame(box)
        buttons.grid(row=7, columnspan=2, sticky="e")
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="left", padx=(0, 6))
        self.apply_button = ttk.Button(buttons, text="Apply", command=self.accept)
        self.apply_button.pack(side="left")
        self.bind("<Escape>", lambda _: self.destroy())
        self.bind("<Return>", lambda _: self.accept())
        self.update_fields()
        self.grab_set()
        self.focus_set()

    def update_fields(self):
        self.error.set("")
        for field in (self.url_entry, self.alias_entry, self.fallback_button):
            field.configure(state="normal" if self.mode.get() == "stream" else "disabled")

    def accept(self):
        choice = None
        if self.mode.get() == "stream":
            url, alias = self.url.get().strip(), self.alias.get().strip()
            try:
                # Construction validates the numeric loopback destination and
                # model identifier without connecting or sending any text.
                OpenAIChatModel(url, alias)
            except ValueError as error:
                self.error.set(f"Use a numeric loopback API URL and a valid model alias. {error}")
                return
            choice = (url, alias, self.fallback.get())
        self.apply_choice(choice)
        self.destroy()
