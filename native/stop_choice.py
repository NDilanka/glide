"""Explicit, window-lifetime consent for a single Windows Stop shortcut."""
import tkinter as tk
from tkinter import ttk

from .stop_key import GlobalStop, StopKeyError


class StopChoice(ttk.Checkbutton):
    def __init__(self, parent, status, current_target):
        self.status = status
        self.enabled = tk.BooleanVar(parent, False)
        self.current_target = current_target
        self.binding = None
        self.timer = None
        super().__init__(
            parent,
            text="Stop · Ctrl+Alt+Shift+F10",
            variable=self.enabled,
            command=self.change,
        )
        self.bind("<Destroy>", self.release)

    def interrupt(self):
        # Called by the Windows message thread. Never enter Tk here.
        target = self.current_target()
        if target is not None:
            target.set()

    def release(self, _event=None):
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None
        if self.binding is not None:
            binding, self.binding = self.binding, None
            try:
                binding.close()
            except StopKeyError:
                self.status.set("Stop shortcut lost. Use the Stop button.")

    def monitor(self, binding):
        self.timer = None
        if self.binding is not binding:
            return
        if not binding.active:
            self.interrupt()
            self.release()
            self.enabled.set(False)
            self.status.set("Stop shortcut lost. Use the Stop button.")
            return
        self.timer = self.after(250, self.monitor, binding)

    def change(self):
        self.release()
        if not self.enabled.get():
            self.status.set("Windows Stop shortcut off.")
            return
        binding = GlobalStop(self.interrupt)
        try:
            binding.start()
        except StopKeyError:
            self.enabled.set(False)
            self.status.set("Could not register Stop. Another window may be using that shortcut.")
            return
        self.binding = binding
        self.monitor(binding)
        self.status.set("Ctrl+Alt+Shift+F10 stops this panel even when it is in the background.")
