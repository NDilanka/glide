"""Isolated semantic background-control proof using Tk and private Xvfb."""

import ctypes as c
import json
import os
import secrets
import select
import struct
import subprocess
import tempfile
import tkinter as tk
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[1]
TITLES = ("Quarterly schedule", "Quarterly summary")


def receive(stream, timeout=30):
    if not select.select([stream], [], [], timeout)[0]:
        raise TimeoutError("fixture subprocess timed out")
    return stream.readline()


class X11Witness:
    """Read focus, pointer and motion/focus events on a separate X11 connection."""

    def __init__(self):
        self.lib = c.CDLL("libX11.so.6")
        int_ptr = c.POINTER(c.c_int)
        xid_ptr = c.POINTER(c.c_ulong)
        for name, argtypes, restype in [
            ("XOpenDisplay", [c.c_char_p], c.c_void_p),
            ("XDefaultRootWindow", [c.c_void_p], c.c_ulong),
            ("XSelectInput", [c.c_void_p, c.c_ulong, c.c_long], c.c_int),
            ("XGetInputFocus", [c.c_void_p, xid_ptr, int_ptr], c.c_int),
            (
                "XQueryPointer",
                [
                    c.c_void_p,
                    c.c_ulong,
                    xid_ptr,
                    xid_ptr,
                    int_ptr,
                    int_ptr,
                    int_ptr,
                    int_ptr,
                    c.POINTER(c.c_uint),
                ],
                c.c_int,
            ),
            (
                "XQueryTree",
                [
                    c.c_void_p,
                    c.c_ulong,
                    xid_ptr,
                    xid_ptr,
                    c.POINTER(xid_ptr),
                    c.POINTER(c.c_uint),
                ],
                c.c_int,
            ),
            ("XSync", [c.c_void_p, c.c_int], c.c_int),
            ("XPending", [c.c_void_p], c.c_int),
            ("XNextEvent", [c.c_void_p, c.c_void_p], c.c_int),
            ("XFree", [c.c_void_p], c.c_int),
            ("XCloseDisplay", [c.c_void_p], c.c_int),
        ]:
            function = getattr(self.lib, name)
            function.argtypes = argtypes
            function.restype = restype
        self.conn = self.lib.XOpenDisplay(None)
        if not self.conn:
            raise RuntimeError("cannot open private Xvfb display")
        self.root = self.lib.XDefaultRootWindow(self.conn)
        self.focus_revision = 0
        self.pointer_revision = 0
        self.watch()

    def watch(self):
        for window in self.subtree(self.root):
            self.lib.XSelectInput(self.conn, window, (1 << 6) | (1 << 21))
        self.lib.XSync(self.conn, 0)

    def tree(self, window):
        root, parent = c.c_ulong(), c.c_ulong()
        n = c.c_uint()
        children = c.POINTER(c.c_ulong)()
        if not self.lib.XQueryTree(
            self.conn,
            window,
            c.byref(root),
            c.byref(parent),
            c.byref(children),
            c.byref(n),
        ):
            raise RuntimeError("cannot inspect private window tree")
        try:
            child_ids = [children[i] for i in range(n.value)]
        finally:
            if children:
                self.lib.XFree(children)
        return parent.value, child_ids

    def subtree(self, window):
        _, child_ids = self.tree(window)
        yield window
        for child in child_ids:
            yield from self.subtree(child)

    def contains_focus(self, window, focus):
        parent, _ = self.tree(window)
        wrapper = parent if parent != self.root else window
        return focus in self.subtree(wrapper)

    def read(self):
        focus, revert = c.c_ulong(), c.c_int()
        root, child = c.c_ulong(), c.c_ulong()
        x, y, wx, wy, mask = c.c_int(), c.c_int(), c.c_int(), c.c_int(), c.c_uint()
        self.lib.XGetInputFocus(self.conn, c.byref(focus), c.byref(revert))
        if not self.lib.XQueryPointer(
            self.conn,
            self.root,
            c.byref(root),
            c.byref(child),
            c.byref(x),
            c.byref(y),
            c.byref(wx),
            c.byref(wy),
            c.byref(mask),
        ):
            raise RuntimeError("pointer unavailable on private display")
        event = (c.c_long * 24)()
        while self.lib.XPending(self.conn):
            self.lib.XNextEvent(self.conn, c.byref(event))
            event_type = c.cast(event, c.POINTER(c.c_int))[0]
            self.focus_revision += event_type in (9, 10)
            self.pointer_revision += event_type == 6
        return focus.value, [x.value, y.value]

    def close(self):
        self.lib.XCloseDisplay(self.conn)


class SearchApp:
    def __init__(self):
        self.window = tk.Tk()
        self.window.title("Search")
        self.window.geometry("300x180+20+30")
        self.foreground = tk.Toplevel(self.window)
        self.foreground.title("Unrelated foreground window")
        self.foreground.geometry("300x180+345+30")
        self.foreground_entry = tk.Entry(self.foreground)
        self.foreground_entry.insert(0, "Unrelated draft")
        self.foreground_entry.pack()
        self.search_id = 0
        self.query = tk.StringVar(master=self.window)
        self.new_search()
        self.opened = tk.Label(self.window)
        self.opened.place(x=10, y=120)
        self.results = []
        for index, title in enumerate(TITLES):
            button = tk.Button(
                self.window,
                text=title,
                command=lambda title=title: self.opened.config(text=title),
            )
            button.place(x=10, y=45 + 36 * index)
            button.winfo_id()
            self.results.append(button)
        self.query.trace_add("write", self.update_results)
        self.update_results()
        self.window.update()
        # Establish the test's foreground once, before any proposal is issued.
        self.foreground_entry.focus_force()
        self.window.update()
        generation = secrets.randbits(52)
        self.identity = [1, os.getpid(), generation, self.window.winfo_id(), 1]
        self.foreground_identity = [
            1,
            os.getpid(),
            generation,
            self.foreground.winfo_id(),
            2,
        ]
        self.witness = X11Witness()
        self.actions = 0
        self.enabled = True

    def new_search(self):
        if self.search_id:
            self.search.destroy()
        self.search_id += 1
        self.search = tk.Entry(self.window, textvariable=self.query)
        self.search.place(x=10, y=10, width=170)
        self.window.update()

    def update_results(self, *_):
        for index, button in enumerate(self.results):
            if self.query.get() == "Quarterly":
                button.place(x=10, y=45 + 36 * index)
            else:
                button.place_forget()

    def controls(self):
        def row(id_, role, label, widget):
            return {
                "id": id_,
                "role": role,
                "label": label,
                "bounds": [
                    widget.winfo_rootx(),
                    widget.winfo_rooty(),
                    widget.winfo_width(),
                    widget.winfo_height(),
                ],
                "enabled": widget.cget("state") == "normal",
            }

        return [row(self.search_id, "search", "Search", self.search)] + [
            row(index + 100, "result", title, button)
            for index, (title, button) in enumerate(zip(TITLES, self.results))
            if button.winfo_ismapped()
        ]

    def read_effect(self):
        focus, pointer = self.witness.read()
        if self.witness.contains_focus(self.foreground.winfo_id(), focus):
            foreground = self.foreground_identity
        elif self.witness.contains_focus(self.window.winfo_id(), focus):
            foreground = self.identity
        else:
            raise RuntimeError("unidentified focus owner in disposable display")
        return {
            "window": self.identity,
            "foreground": foreground,
            "pointer": pointer,
            "focus_revision": self.witness.focus_revision,
            "pointer_revision": self.witness.pointer_revision,
            "app": {
                "query": self.search.get(),
                "opened": self.opened.cget("text"),
                "visible_results": [
                    button.cget("text")
                    for button in self.results
                    if button.winfo_ismapped()
                ],
                "foreground_content": self.foreground_entry.get(),
            },
            "actions": self.actions,
        }

    def route(self, request):
        method = request["method"]
        if method == "witness":
            return self.read_effect()
        if method == "replace_search_control":
            self.new_search()
            self.witness.watch()
            return {}
        if method == "set_backend_enabled":
            self.enabled = request["enabled"]
            return {}
        if method in ("controls", "apply") and not self.enabled:
            return {"error": "unsupported"}
        if method == "controls":
            return {"window": self.identity, "controls": self.controls()}
        if method == "apply":
            # A single UI-thread callback compares the actual widget before use.
            control = request["control"]
            if (
                request["window"] != self.identity
                or control not in self.controls()
                or not control["enabled"]
            ):
                return {"error": "stale"}
            focus = self.window.focus_get()
            if focus is None:
                return {"error": "unsupported"}
            if focus.winfo_toplevel() == self.window:
                return {"error": "target_foreground"}
            operation = request["operation"]
            if operation["name"] == "set_value" and control["id"] == self.search_id:
                self.query.set(operation["value"])
            elif operation["name"] == "invoke" and control["role"] == "result":
                self.results[control["id"] - 100].invoke()
            else:
                return {"error": "unsupported"}
            self.actions += 1
            self.window.update()
            return {}
        raise ValueError(f"unexpected fixture method {method}")

    def close(self):
        self.witness.close()
        self.window.destroy()


def build_example(env):
    build = subprocess.run(
        [
            "cargo",
            "build",
            "--quiet",
            "--offline",
            "-p",
            "glide-core",
            "--example",
            "background",
            "--message-format=json",
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
        cwd=RUNTIME,
        env=env,
    )
    for line in build.stdout.splitlines():
        message = json.loads(line)
        if message.get("reason") == "compiler-artifact" and message.get("executable"):
            return message["executable"]
    raise RuntimeError("cargo did not report the background example executable")


def run():
    env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "XAUTHORITY")}
    executable = build_example(env)
    with tempfile.TemporaryDirectory(prefix="glide-background-") as directory:
        # FamilyWild lets Xvfb allocate its display number after authentication is set.
        authority = Path(directory) / "Xauthority"
        fields = (b"", b"", b"MIT-MAGIC-COOKIE-1", secrets.token_bytes(16))
        authority.write_bytes(
            struct.pack(">H", 0xFFFF)
            + b"".join(struct.pack(">H", len(field)) + field for field in fields)
        )
        authority.chmod(0o600)
        with subprocess.Popen(
            [
                "Xvfb",
                "-displayfd",
                "1",
                "-auth",
                str(authority),
                "-nolisten",
                "tcp",
                "-screen",
                "0",
                "680x380x24",
            ],
            stdout=subprocess.PIPE,
            text=True,
            env=env,
        ) as xserver:
            try:
                display = int(receive(xserver.stdout).strip())
                os.environ.update(DISPLAY=f":{display}", XAUTHORITY=str(authority))
                app = SearchApp()
                try:
                    with subprocess.Popen(
                        [executable],
                        cwd=RUNTIME,
                        env=env,
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        text=True,
                    ) as rust:
                        try:
                            while line := receive(rust.stdout):
                                request = json.loads(line)
                                if request["method"] == "done":
                                    request.pop("method")
                                    if rust.wait(timeout=3):
                                        raise RuntimeError("Rust example failed")
                                    return {"fixture": "Tk on private Xvfb", **request}
                                response = app.route(request)
                                rust.stdin.write(json.dumps(response) + "\n")
                                rust.stdin.flush()
                            raise RuntimeError(
                                f"Rust example failed with status {rust.wait(timeout=3)}"
                            )
                        finally:
                            if rust.poll() is None:
                                rust.terminate()
                finally:
                    app.close()
            finally:
                xserver.terminate()


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
