"""Record the real approval panel and verify both effects on a private display."""

import io
import json
import math
import os
import subprocess
import sys
import time
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image, ImageDraw, ImageFont, ImageGrab
from Xlib import X, display
from Xlib.ext import xtest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "language"))
from panel import Panel

from office.lo import _word_text
from sim import goals

REQUEST = "Pin Coral, then create a document containing “Field notes are ready.”"
CONTENT = "Field notes are ready."
FPS = 15
FRAME = (1920, 1080)
WINDOW = (800, 615)
PANEL = (594, 68)
PANEL_SIZE = (1232, 947)
FOREGROUND = "#eaf6ec"
ACCENT = "#9ee8c0"
SUBTLE = "#b7cbbf"
SANS = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
SERIF = "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"
STAGES = {
    "type": ("Describe\nthe task", "Pin a note and write a document in one request."),
    "plan": (
        "Plan\nlocally",
        "The local model proposes the actions and their exact parameters.",
    ),
    "review": (
        "Review\nthe plan",
        "Check the target and document text before you approve.",
    ),
    "run": (
        "Approve\nthe run",
        "Glide runs each operation in order and checks the outcome.",
    ),
    "simulator": (
        "Pin the\nnote",
        "Glide opens Notes, selects Coral, then clicks Pin.",
    ),
    "verified": (
        "See the\nresults",
        "Glide verified the pin and the saved Word document.",
    ),
    "readback": ("Check\nthe file", "The saved document contains the approved text."),
}


class RecordedPanel(Panel):
    results = None

    def show_results(self, actions, results, stopped):
        super().show_results(actions, results, stopped)
        self.results = actions, results, stopped


class RecordedSurface:
    """Tap the controller's captured PNG and submitted click without using the DOM."""

    def __init__(self, page):
        self.page = page
        self.mouse = SimpleNamespace(click=self.click)
        self.latest = None
        self.clicked = None

    def screenshot(self, **kwargs):
        self.latest = self.page.screenshot(**kwargs)
        return self.latest

    def click(self, x, y):
        self.page.mouse.click(x, y)
        self.clicked = self.latest, (x, y)


def font(path, size):
    return ImageFont.truetype(path, size)


def wrap(draw, text, face, width):
    lines = [""]
    for word in text.split():
        combined = (lines[-1] + " " + word).strip()
        if lines[-1] and draw.textlength(combined, font=face) > width:
            lines.append(word)
        else:
            lines[-1] = combined
    return "\n".join(lines)


def draw_pointer(draw, x, y, pulse=None):
    if pulse is not None:
        radius = 15 + 4 * pulse
        bounds = (x - radius, y - radius, x + radius, y + radius)
        draw.ellipse(bounds, outline="#18392f", width=6)
        draw.ellipse(bounds, outline="#9ee8c0", width=3)
    arrow = [
        (x, y),
        (x + 5, y + 29),
        (x + 11, y + 21),
        (x + 17, y + 32),
        (x + 22, y + 29),
        (x + 16, y + 18),
        (x + 26, y + 18),
    ]
    draw.polygon(arrow, fill="#fbfdfb", outline="#18392f", width=2)


class Recorder:
    def __init__(self, ui, encoder):
        self.ui, self.encoder = ui, encoder
        self.display = display.Display()
        self.pointer = None
        self.frames = 0
        self.click_frame = -30
        self.cuts = {}
        self.backgrounds = {}
        self.duration = {}

    def background(self, key):
        if key in self.backgrounds:
            return self.backgrounds[key].copy()
        im = Image.new("RGB", FRAME)
        draw = ImageDraw.Draw(im)
        for y in range(FRAME[1]):
            blend = y / FRAME[1]
            draw.line(
                (0, y, FRAME[0], y),
                fill=(14 + int(5 * blend), 43 + int(8 * blend), 38 + int(5 * blend)),
            )
        draw.rounded_rectangle((91, 97, 118, 124), radius=12, fill=ACCENT)
        draw.text((137, 85), "Glide", font=font(BOLD, 49), fill=FOREGROUND)
        headline, description = STAGES[key]
        draw.multiline_text(
            (90, 348), headline, font=font(SERIF, 77), fill=FOREGROUND, spacing=2
        )
        face = font(SANS, 35)
        draw.multiline_text(
            (93, 582),
            wrap(draw, description, face, 426),
            font=face,
            fill=SUBTLE,
            spacing=14,
        )
        draw.line((93, 864, 505, 864), fill="#54806d", width=2)
        footer = "Simulated desktop" if key == "simulator" else "Local CPU demo"
        draw.text((93, 893), footer, font=font(BOLD, 26), fill=ACCENT)
        if key in ("plan", "run"):
            draw.text(
                (93, 940), "Wait may be shortened", font=font(SANS, 24), fill=SUBTLE
            )
        if key == "simulator":
            draw.text(
                (93, 940), "Click highlights added", font=font(SANS, 24), fill=SUBTLE
            )
        if key == "verified":
            draw.text((93, 940), "Local path hidden", font=font(SANS, 24), fill=SUBTLE)
        draw.rounded_rectangle(
            (576, 52, 1844, 1031), radius=25, fill="#0b231d", outline="#557d6a", width=2
        )
        self.backgrounds[key] = im
        return im.copy()

    def panel_pixels(self):
        root = self.ui.root
        x, y = root.winfo_rootx(), root.winfo_rooty()
        im = ImageGrab.grab(bbox=(x, y, x + WINDOW[0], y + WINDOW[1]))
        widget = self.ui.details
        for label, replacement in (
            ("Artifact base folder", "Artifact destination  ·  Local folder"),
            ("Saved to", "Saved file  ·  DOCX"),
        ):
            index = widget.search(label, "1.0", stopindex="end")
            if index:
                line = widget.dlineinfo(index)
                if line:
                    left = widget.winfo_rootx() - x + line[0]
                    top = widget.winfo_rooty() - y + line[1]
                    right = widget.winfo_rootx() - x + widget.winfo_width() - 2
                    bottom = widget.winfo_rooty() - y + widget.winfo_height() - 2
                    mask = ImageDraw.Draw(im)
                    mask.rectangle((left, top, right, bottom), fill="#ffffff")
                    mask.text(
                        (left, top), replacement, font=font(SANS, 14), fill="#4d645c"
                    )
        return im.resize(PANEL_SIZE, Image.Resampling.LANCZOS)

    def composed(self, key, artifact=None):
        im = self.background(key)
        draw = ImageDraw.Draw(im)
        if artifact is not None:
            name, text = artifact
            draw.rounded_rectangle((PANEL, (1826, 1015)), radius=14, fill="#eaf2eb")
            draw.text(
                (668, 136),
                "Real DOCX · LibreOffice Writer",
                font=font(BOLD, 30),
                fill="#28674d",
            )
            draw.text((668, 196), name, font=font(BOLD, 57), fill="#18392e")
            draw.rounded_rectangle(
                (668, 321, 1748, 825),
                radius=14,
                fill="#ffffff",
                outline="#c2d6c7",
                width=3,
            )
            draw.text((727, 410), text, font=font(SERIF, 53), fill="#17342d")
            draw.text(
                (668, 903),
                "Text read from the saved DOCX file.",
                font=font(SANS, 30),
                fill="#3b6251",
            )
        else:
            im.paste(self.panel_pixels(), PANEL)
            if self.pointer is not None:
                x = PANEL[0] + self.pointer[0] * PANEL_SIZE[0] / WINDOW[0]
                y = PANEL[1] + self.pointer[1] * PANEL_SIZE[1] / WINDOW[1]
                age = self.frames - self.click_frame
                draw_pointer(draw, x, y, age if 0 <= age < 7 else None)
        return im.tobytes()

    def simulator(self, shots):
        labels = {"Notes": "Open Notes", "Coral": "Select Coral", "Pin": "Click Pin"}
        location = (594, 147)
        dimensions = (1232, 821)

        def render(desktop, label, point, pulse=None):
            im = self.background("simulator")
            im.paste(desktop, location)
            draw = ImageDraw.Draw(im)
            draw.text(
                (619, 85), "Simulated desktop", font=font(BOLD, 30), fill=FOREGROUND
            )
            right = draw.textlength(label, font=font(SANS, 29))
            draw.text((1801 - right, 86), label, font=font(SANS, 29), fill=ACCENT)
            x = location[0] + point[0] * dimensions[0] / 900
            y = location[1] + point[1] * dimensions[1] / 600
            draw_pointer(draw, x, y, pulse)
            return im.tobytes()

        start = (82, 263)
        for label, before, point, after in shots:
            with Image.open(io.BytesIO(before)) as image:
                before = image.convert("RGB").resize(
                    dimensions, Image.Resampling.LANCZOS
                )
            with Image.open(io.BytesIO(after)) as image:
                after = image.convert("RGB").resize(
                    dimensions, Image.Resampling.LANCZOS
                )
            for tick in range(1, 10):
                eased = 0.5 - 0.5 * math.cos(tick / 9 * math.pi)
                cursor = tuple(a + (b - a) * eased for a, b in zip(start, point))
                self.write(render(before, labels[label], cursor))
            self.write(render(before, labels[label], point, 0))
            after_label = "Coral pinned" if label == "Pin" else labels[label]
            for pulse in range(1, 5):
                self.write(render(after, after_label, point, pulse))
            self.write(render(after, after_label, point), 12 if label == "Pin" else 5)
            start = point

    def write(self, frame, count=1):
        for _ in range(count):
            self.encoder.stdin.write(frame)
            self.frames += 1

    def hold(self, key, seconds, *, artifact=None):
        self.ui.root.update()
        self.write(self.composed(key, artifact), round(seconds * FPS))

    def track(self, key, button):
        root = self.ui.root
        target = (
            button.winfo_rootx() - root.winfo_rootx() + button.winfo_width() // 2,
            button.winfo_rooty() - root.winfo_rooty() + button.winfo_height() // 2,
        )
        start = self.pointer or (target[0] + 188, target[1] + 73)
        for tick in range(1, 13):
            eased = 0.5 - 0.5 * math.cos(tick / 12 * math.pi)
            self.pointer = tuple(
                round(a + (b - a) * eased) for a, b in zip(start, target)
            )
            self.write(self.composed(key))
        x, y = target
        xtest.fake_input(
            self.display,
            X.MotionNotify,
            x=x + root.winfo_rootx(),
            y=y + root.winfo_rooty(),
        )
        xtest.fake_input(self.display, X.ButtonPress, 1)
        xtest.fake_input(self.display, X.ButtonRelease, 1)
        self.display.sync()
        self.click_frame = self.frames
        root.update()

    def wait(self, key, timeout):
        start = time.monotonic()
        limit = 21
        captured = 0
        for _ in range(8):
            self.ui.root.update()
            self.write(self.composed(key))
            captured += 1
        while self.ui.job is not None:
            self.ui.root.update()
            elapsed = time.monotonic() - start
            if elapsed >= timeout:
                self.ui.stop()
                raise TimeoutError(f"{key} did not finish")
            if captured < limit:
                self.write(self.composed(key))
                captured += 1
            time.sleep(0.065)
        self.duration[key] = round(time.monotonic() - start, 2)
        self.cuts[key] = captured / FPS < self.duration[key]


def record(ui, rec):
    rec.hold("type", 1.7)
    for end in range(4, len(REQUEST) + 4, 4):
        ui.input.set(REQUEST[:end])
        ui.entry.icursor("end")
        ui.root.update()
        rec.write(rec.composed("type"), 2)
    rec.hold("type", 1.8)
    rec.track("type", ui.plan_button)
    rec.wait("plan", 90)
    if ui.actions != [
        {"verb": "pin", "target": "coral"},
        {"verb": "write", "text": CONTENT},
    ]:
        raise AssertionError(ui.details.get("1.0", "end"))
    rec.pointer = None
    rec.hold("review", 5.0)
    shots = []
    run_glide = goals.run_glide

    def run_with_capture(worker, page, label, *args, **kwargs):
        surface = RecordedSurface(page)
        result = run_glide(worker, surface, label, *args, **kwargs)
        if result["outcome"] == "delivered" and surface.clicked:
            before, point = surface.clicked
            shots.append((label, before, point, page.screenshot(timeout=3000)))
        return result

    with patch.object(goals, "run_glide", run_with_capture):
        rec.track("review", ui.run_button)
        rec.wait("run", 65)
    actions, result, stopped = ui.results
    assert not stopped and len(result) == 2
    pin, word = result
    assert (
        pin["verified"]
        and pin["errors"] == []
        and word["verified"]
        and word["errors"] == []
    )
    assert [note["id"] for note in pin["after"]["notes"] if note["pinned"]] == ["coral"]
    assert [click["target"] for click in pin["after"]["clicks"]] == [
        "launch-notes",
        "note-coral",
        "pin-note",
    ]
    assert [word for word, _, _, _ in shots] == ["Notes", "Coral", "Pin"]
    assert [point for _, _, point, _ in shots] == [
        (click["x"], click["y"]) for click in pin["after"]["clicks"]
    ]
    artifact = Path(word["artifact"])
    with ZipFile(artifact) as archive:
        readback = _word_text(archive)
    assert readback == CONTENT
    rec.pointer = None
    simulation_start = rec.frames
    rec.simulator(shots)
    simulation_duration = (rec.frames - simulation_start) / FPS
    rec.hold("verified", 4.5)
    rec.hold("readback", 4.5, artifact=(artifact.name, readback))
    return {
        "actions": actions,
        "approved_and_verified": True,
        "pin_clicks": [click["target"] for click in pin["after"]["clicks"]],
        "simulator_capture": {
            "click_points": [point for _, _, point, _ in shots],
            "start_seconds": round(simulation_start / FPS, 2),
            "duration_seconds": round(simulation_duration, 2),
        },
        "docx_readback": readback,
        "wait_seconds": rec.duration,
        "wait_shortened": rec.cuts,
    }


def main():
    if not os.environ.get("GLIDE_XVFB_PID"):
        raise RuntimeError("Run through browser/isolated.py")
    output = ROOT / "showcase"
    arguments = SimpleNamespace(
        model=Path("/tmp/glide-qwen.gguf"),
        planner_python=Path("/tmp/glide-llm-env/bin/python"),
        warm_ocr=Path("/usr/share/tesseract-ocr/5/tessdata"),
        edge=False,
        output_dir=output / "artifacts",
    )
    root = tk.Tk()
    panel = RecordedPanel(root, arguments)
    root.geometry(f"{WINDOW[0]}x{WINDOW[1]}+0+0")
    root.update()
    root.focus_force()
    temporary = output / "launch-render.mp4"
    command = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pixel_format",
        "rgb24",
        "-video_size",
        f"{FRAME[0]}x{FRAME[1]}",
        "-framerate",
        str(FPS),
        "-i",
        "-",
        "-an",
        "-vf",
        "fps=30,format=yuv420p",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-threads",
        "4",
        "-crf",
        "18",
        "-movflags",
        "+faststart",
        str(temporary),
    ]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
        try:
            evidence = record(panel, Recorder(panel, encoder))
        finally:
            encoder.stdin.close()
            root.destroy()
        if encoder.wait(timeout=30) != 0:
            raise RuntimeError("MP4 encoding failed")
    (output / "verification-staged.json").write_text(
        json.dumps(evidence, indent=2) + "\n"
    )


if __name__ == "__main__":
    main()
