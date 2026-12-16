"""Choose a Glide desktop panel with the local installation already on disk."""

import argparse
import hashlib
import os
import queue
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from voice.question_mode import add_question_mode, check_question_mode

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:
    raise SystemExit("Glide needs Python with Tk installed.") from None

from language.planner import MODEL_SHA

ROOT = Path(__file__).resolve().parent
WINDOWS = sys.platform == "win32"
SPOTTER_DIR = "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
PANELS = {
    "reviewed": (
        "Reviewed workflows",
        "Review Office and simulated-app actions before running them.",
    ),
    "live": (
        "Live lab",
        "Explore disposable apps, review annotated steps and approve one replay.",
    ),
    "observer": (
        "Find on screen",
        "Highlight text in a window or tab you choose. Local OCR with no input control.",
    ),
    "workbench": (
        "Document workbench",
        "Review typing, scrolling and dragging in an isolated editor.",
    ),
    "web": (
        "Local web app",
        "Choose a local test app and review actions against visible controls.",
    ),
    "downloads": (
        "Moving download queue",
        "Try moving samples or choose local text files and a destination for copies.",
    ),
    "steering": (
        "Voice steering",
        "Point, correct and annotate in a read-only screen preview.",
    ),
    "conversation": (
        "Live conversation",
        "Ask about a shared window. Optional microphone and spoken replies.",
    ),
}


def arguments(argv=None):
    cache = Path(
        os.environ.get("GLIDE_LANGUAGE_CACHE")
        or (
            Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
            / "glide-language"
        )
    ).expanduser()
    tessdata = os.environ.get("GLIDE_TESSDATA") or os.environ.get("TESSDATA_PREFIX")
    if not tessdata:
        candidates = (
            ROOT / "tessdata",
            *sorted(Path("/usr/share/tesseract-ocr").glob("*/tessdata")),
            Path("/usr/share/tessdata"),
            Path("/usr/local/share/tessdata"),
        )
        tessdata = next(
            (p for p in candidates if (p / "eng.traineddata").is_file()), candidates[0]
        )
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--model",
        type=Path,
        default=ROOT / "language/qwen.gguf"
        if WINDOWS
        else cache / "qwen2.5-1.5b-instruct-q4_k_m.gguf",
    )
    parser.add_argument(
        "--planner-python",
        type=Path,
        default=ROOT / ".glide-plan/Scripts/python.exe"
        if WINDOWS
        else cache / "planner-env/bin/python",
    )
    parser.add_argument("--tessdata", type=Path, default=tessdata)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "Results" if WINDOWS else cache / "artifacts",
    )
    parser.add_argument(
        "--speech-model", type=Path, default=ROOT / "vosk-model-small-en-us-0.15"
    )
    parser.add_argument(
        "--question-model",
        type=Path,
        help="Optional local Whisper file or offline speech model folder for Live conversation",
    )
    add_question_mode(parser)
    parser.add_argument("--spotter-model", type=Path, default=ROOT / SPOTTER_DIR)
    parser.add_argument(
        "--edge", action=argparse.BooleanOptionalAction, default=WINDOWS
    )
    parser.add_argument("--vlm-python", type=Path)
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument(
        "--realtime",
        action="store_true",
        help="Offer per-image OpenAI review in Live conversation",
    )
    parser.add_argument(
        "--verify-steering",
        action="store_true",
        help="Use the local Whisper --question-model to cross-check spoken steering",
    )
    parser.add_argument(
        "--voice-web",
        action="store_true",
        help="Offer local voice selection in the offline web panel and download queue",
    )
    parser.add_argument(
        "--review-parakeet",
        type=Path,
        help="Use an additional local Parakeet model for --voice-web review",
    )
    parser.add_argument(
        "--find-by-description",
        action="store_true",
        help="Offer read-only file name suggestions using the local planner",
    )
    args = parser.parse_args(argv)
    if args.review_parakeet and not args.voice_web:
        parser.error("--review-parakeet requires --voice-web")
    if args.voice_web and (
        not args.question_model or args.question_model.suffix.lower() != ".bin"
    ):
        parser.error("--voice-web requires --question-model with local Whisper weights")
    if args.verify_steering and (
        not args.question_model or args.question_model.suffix.lower() != ".bin"
    ):
        parser.error(
            "--verify-steering requires --question-model with local Whisper weights"
        )
    check_question_mode(parser, args)
    if bool(args.vlm_python) != bool(args.model_dir):
        parser.error("--vlm-python and --model-dir must be supplied together")
    for name in (
        "model",
        "planner_python",
        "tessdata",
        "output_dir",
        "speech_model",
        "spotter_model",
        "question_model",
        "review_parakeet",
        "vlm_python",
        "model_dir",
    ):
        if getattr(args, name) is None:
            continue
        # Keep a virtualenv interpreter path intact on Unix, where it may be a symlink.
        setattr(args, name, getattr(args, name).expanduser().absolute())
    args.browsers = cache / "chromium"
    return args


def environment(args, panel=None):
    env = os.environ.copy()
    if panel != "conversation" or not getattr(args, "realtime", False):
        env.pop("GLIDE_OPENAI_API_KEY", None)
    env["PYTHONNOUSERSITE"] = "1"
    env.setdefault("OMP_THREAD_LIMIT", "1")
    if not WINDOWS and args.browsers.is_dir():
        env.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(args.browsers))
    return env


def probe(args, command):
    try:
        return (
            subprocess.run(
                command,
                check=False,
                cwd=ROOT,
                env=environment(args),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=20,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


@dataclass(frozen=True)
class Readiness:
    model: bool
    errors: tuple[str, ...]
    controller: bool
    speech: bool
    spoken_status: bool
    spotter: bool
    downloads: bool = False

    def available(self, panel):
        if panel == "downloads":
            return self.downloads
        return (
            panel in PANELS
            and not self.errors
            and (panel != "reviewed" or self.controller)
            and (panel != "steering" or self.speech)
        )


def inspect(args):
    errors = []
    try:
        with args.model.open("rb") as weights:
            model = hashlib.file_digest(weights, "sha256").hexdigest() == MODEL_SHA
    except OSError:
        model = False
    if not model:
        errors.append(f"Locate the pinned local GGUF ({args.model.name}).")
    if not args.planner_python.is_file() or not probe(
        args,
        [
            str(args.planner_python),
            "-I",
            "-B",
            "-c",
            "from llama_cpp import Llama, LlamaGrammar",
        ],
    ):
        errors.append("The planner environment needs llama-cpp-python.")
    if not (args.tessdata / "eng.traineddata").is_file():
        errors.append("Locate the English Tesseract data with --tessdata.")
    python = [sys.executable, "-B", "-c"]
    downloads = probe(
        args,
        [
            *python,
            """import sys
from pathlib import Path
from types import SimpleNamespace
from playwright.sync_api import sync_playwright
from sim.downloads.driver import launch

with sync_playwright() as playwright:
    edge = sys.argv[1] == "edge"
    if not edge and not Path(playwright.chromium.executable_path).is_file():
        raise SystemExit(1)
    launch(playwright, SimpleNamespace(headless=True, edge=edge)).close()
""",
            "edge" if args.edge else "chromium",
        ],
    )
    if not probe(
        args,
        [*python, "import tkinter, tesserocr; import PIL.ImageTk, playwright.sync_api"],
    ):
        errors.append("The runtime Python needs Tk, Pillow, Playwright and tesserocr.")
    binary = "browser_loop.exe" if WINDOWS else "browser_loop"
    controller = (ROOT / "target/release/examples" / binary).is_file()
    speech = args.speech_model.is_dir() and probe(
        args,
        [
            *python,
            (
                "import sounddevice, numpy, sys; from voice import VoiceSession; "
                "s = VoiceSession(sys.argv[1], vocabulary='catalog'); s._recognizer(16000); s.close()"
            ),
            str(args.speech_model),
        ],
    )
    if WINDOWS:
        shell = shutil.which("powershell.exe")
        spoken_status = bool(
            speech
            and shell
            and probe(
                args,
                [
                    shell,
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    "Add-Type -AssemblyName System.Speech -ErrorAction Stop",
                ],
            )
        )
    else:
        spoken_status = bool(
            speech and (shutil.which("espeak-ng") or shutil.which("espeak"))
        )
    spotter = (
        speech
        and args.spotter_model.is_dir()
        and probe(
            args,
            [
                *python,
                "import sys; from voice.spotter import StopSpotter; StopSpotter(sys.argv[1])",
                str(args.spotter_model),
            ],
        )
    )
    return Readiness(
        model, tuple(errors), controller, speech, spoken_status, spotter, downloads
    )


def panel_command(args, readiness, panel, *, choose_files=False):
    if choose_files and panel != "downloads":
        raise ValueError("File selection is limited to local copies.")
    if not readiness.available(panel):
        raise ValueError("This panel needs the local setup shown in the launcher.")
    command = [sys.executable, "-B"]
    review_args = (
        ["--review-parakeet", str(args.review_parakeet)]
        if getattr(args, "review_parakeet", None)
        else []
    )
    if panel == "downloads":
        command.extend(["-m", "sim.downloads.driver"])
        if getattr(args, "find_by_description", False) and readiness.model and not readiness.errors:
            command.extend(
                ["--description-model", str(args.model), "--planner-python", str(args.planner_python)]
            )
        if choose_files:
            command.append("--choose-files")
        if args.edge:
            command.append("--edge")
        if (
            getattr(args, "voice_web", False)
            and args.speech_model.is_dir()
            and args.question_model
            and args.question_model.suffix.lower() == ".bin"
            and args.question_model.is_file()
        ):
            command.extend(
                [
                    "--speech-model",
                    str(args.speech_model),
                    "--question-model",
                    str(args.question_model),
                    *review_args,
                ]
            )
        return command
    if panel == "web":
        return [
            *command,
            "-m",
            "native.web_control.driver",
            "--model",
            str(args.model),
            "--planner-python",
            str(args.planner_python),
            *(
                [
                    "--speech-model",
                    str(args.speech_model),
                    "--question-model",
                    str(args.question_model),
                    *review_args,
                ]
                if getattr(args, "voice_web", False)
                else []
            ),
            *(["--edge"] if args.edge else []),
        ]
    if panel == "workbench":
        return [
            *command,
            "-m",
            "native.workbench.workbench",
            *(["--edge"] if args.edge else []),
        ]
    if panel == "observer":
        return [
            *command,
            "-m",
            "observer.window",
            "--tessdata",
            str(args.tessdata),
            *(["--edge"] if args.edge else []),
        ]
    if panel == "steering":
        return [
            *command,
            "-m",
            "duplex.steer",
            "--tessdata",
            str(args.tessdata),
            "--model",
            str(args.speech_model),
            *(
                ["--question-model", str(args.question_model)]
                if getattr(args, "verify_steering", False)
                else []
            ),
            *(["--edge"] if args.edge else []),
        ]
    if panel == "conversation":
        command.extend(["-m", "duplex.room", "--tessdata", str(args.tessdata)])
        if getattr(args, "realtime", False):
            command.append("--realtime")
        if readiness.spoken_status:
            command.append("--allow-speech")
    elif panel == "reviewed":
        command.extend(
            [
                str(ROOT / "language/panel.py"),
                "--warm-ocr",
                str(args.tessdata),
                "--output-dir",
                str(args.output_dir),
            ]
        )
    else:
        command.extend(["-m", "live.panel", "--tessdata", str(args.tessdata)])
        if getattr(args, "vlm_python", None) and getattr(args, "model_dir", None):
            command.extend(
                [
                    "--vlm-python",
                    str(args.vlm_python),
                    "--model-dir",
                    str(args.model_dir),
                ]
            )
    command.extend(
        ["--planner-python", str(args.planner_python), "--model", str(args.model)]
    )
    if args.edge:
        command.append("--edge")
    if readiness.speech:
        command.extend(["--speech-model", str(args.speech_model)])
        if panel == "reviewed":
            command.extend(["--vocabulary", "catalog"])
            if not readiness.spoken_status:
                command.append("--no-spoken-status")
        if panel == "conversation" and getattr(args, "question_model", None):
            command.extend(["--question-model", str(args.question_model)])
            if getattr(args, "cross_check", False):
                command.append("--cross-check")
            elif getattr(args, "direct_questions", False):
                command.append("--direct-questions")
        if readiness.spotter:
            command.extend(["--spotter-model", str(args.spotter_model)])
    return command


def start_panel(args, readiness, panel, *, choose_files=False):
    return subprocess.Popen(
        panel_command(args, readiness, panel, choose_files=choose_files),
        cwd=ROOT,
        env=environment(args, panel),
    )


class Launcher:
    def __init__(self, root, args):
        from native.x11_highlight.finder import ToolFinder, framed_button

        self.root, self.args = root, args
        self.children = {}
        self.result = queue.SimpleQueue()
        self.readiness = None
        root.title("Glide preview")
        root.resizable(False, False)
        content = ttk.Frame(root, padding=12)
        content.pack(fill="both", expand=True)
        header = ttk.Frame(content)
        header.pack(fill="x")
        heading = ttk.Frame(header)
        heading.pack(fill="x")
        ttk.Label(
            heading, text="Glide preview", font=("TkDefaultFont", 18, "bold")
        ).pack(side="left")
        choices = ttk.Frame(content)
        choices.pack(fill="x", pady=(3, 0))
        for column in range(2):
            choices.columnconfigure(column, weight=1, uniform="panels")
        self.buttons = {}
        for index, (panel, (title, detail)) in enumerate(PANELS.items()):
            group = ttk.Frame(choices, padding=(0, 0, 12, 0))
            group.grid(row=index // 2, column=index % 2, sticky="new")
            actions = ttk.Frame(group)
            actions.pack(anchor="w")
            button = framed_button(
                actions,
                text="Practice downloads"
                if panel == "downloads"
                else f"Open {title.lower()}",
                command=lambda name=panel: self.open(name),
            )
            button.state(["disabled"])
            self.buttons[panel] = button
            if panel == "downloads":
                self.choose_files = framed_button(
                    actions,
                    text="Choose files…",
                    command=lambda: self.open("downloads", choose_files=True),
                    padx=(5, 0),
                )
                self.choose_files.state(["disabled"])
            ttk.Label(group, text=detail, wraplength=285).pack(anchor="w", pady=(1, 0))
        self.finder = ToolFinder(
            root, header, heading,
            [(button, PANELS[panel][0]) for panel, button in self.buttons.items()]
            + [(self.choose_files, "")],
        )
        ttk.Separator(content).pack(fill="x", pady=7)
        self.setup = tk.StringVar(root, value="Checking the local installation…")
        ttk.Label(
            content, textvariable=self.setup, wraplength=450, justify="left"
        ).pack(anchor="w")
        self.status = tk.StringVar(root)
        ttk.Label(content, textvariable=self.status, wraplength=450).pack(
            anchor="w", pady=(3, 0)
        )
        threading.Thread(
            target=lambda: self.result.put(inspect(args)), daemon=True
        ).start()
        root.after(100, self.poll)

    def open(self, panel, *, choose_files=False):
        title = PANELS[panel][0]
        try:
            options = {"choose_files": True} if choose_files else {}
            self.children[panel] = start_panel(
                self.args, self.readiness, panel, **options
            )
        except (OSError, ValueError):
            self.status.set(
                f"{title} could not start. Check the local setup and try again."
            )
        else:
            self.buttons[panel].state(["disabled"])
            if panel == "downloads":
                self.choose_files.state(["disabled"])
            self.status.set(
                "Choose local files and a destination."
                if choose_files
                else f"Opened {title.lower()}."
            )

    def poll(self):
        if self.readiness is None:
            try:
                self.readiness = self.result.get_nowait()
            except queue.Empty:
                self.root.after(100, self.poll)
                return
            ready = self.readiness
            lines = ["Local planner model verified."] if ready.model else []
            if ready.speech:
                voice = "Voice controls available. Microphone off."
                if ready.spotter:
                    voice += " Keyword verifier ready."
                if not ready.spoken_status:
                    voice += " Spoken status unavailable."
                lines.append(voice)
            else:
                lines.append(
                    "Voice steering needs the optional speech model. Other panels support typing."
                )
            lines.extend(ready.errors)
            if not ready.controller:
                lines.append(
                    "Reviewed workflows need the local browser controller from setup."
                )
            if not ready.downloads:
                lines.append("Moving download queue needs a Playwright browser.")
            self.setup.set("\n".join(lines))
            for panel, button in self.buttons.items():
                if ready.available(panel):
                    button.state(["!disabled"])
                    if panel == "downloads":
                        self.choose_files.state(["!disabled"])
        for panel, child in tuple(self.children.items()):
            code = child.poll()
            if code is not None:
                del self.children[panel]
                self.buttons[panel].state(["!disabled"])
                if panel == "downloads":
                    self.choose_files.state(["!disabled"])
                title = PANELS[panel][0]
                message = (
                    f"{title} closed."
                    if code == 0
                    else f"{title} exited with code {code}. Check the console."
                )
                self.status.set(message)
        self.root.after(150, self.poll)


def main():
    args = arguments()
    try:
        root = tk.Tk()
    except tk.TclError:
        raise SystemExit(
            "Glide needs a desktop session to open the launcher."
        ) from None
    Launcher(root, args)
    root.mainloop()


if __name__ == "__main__":
    main()
