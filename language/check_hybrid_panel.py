"""Offline voice draft, edit, stop, replan and native chart round-trip via Tk."""

import argparse
import json
import platform
import tempfile
import time
import tkinter as tk
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from check_panel import require
from check_speech_panel import FIXTURES
from panel import Panel


def check(args):
    root = tk.Tk()
    root.withdraw()
    args.vocabulary = "catalog"
    args.warm_ocr = None
    args.edge = False
    panel = Panel(root, args)

    def settle():
        deadline = time.monotonic() + 120
        while panel.job is not None:
            root.update()
            time.sleep(0.02)
            if time.monotonic() > deadline:
                raise TimeoutError("Panel timed out")

    def replay(name):
        panel.voice.replay(FIXTURES / (name + ".wav"))
        panel.poll_audio()

    try:
        require(
            not (
                panel.listen.get()
                or panel.playback.get()
                or panel.hybrid.get()
                or panel.clap_stop.get()
            ),
            "Unexpected opt-in",
        )
        panel.vocabulary_button.invoke()
        require(panel.hybrid.get(), "Vocabulary switch failed")
        panel.listen.set(True)  # Bypass hardware. Only feed test WAV files.
        panel.update_controls()
        require(
            str(panel.vocabulary_button["state"]) == "disabled",
            "Mode change while listening",
        )
        replay("document-no-wake")
        require(not panel.input.get(), "Non-addressed dictation")
        replay("dictate-document")
        draft = panel.input.get()
        require(
            draft == "create a document about the meeting"
            and not panel.actions
            and not panel.job,
            "Unexpected draft",
        )
        panel.plan_button.invoke()
        event = panel.job[1]
        replay("cancel")
        settle()
        require(
            event.is_set() and not panel.actions, "Voice Cancel did not revoke the job"
        )
        panel.plan_button.invoke()
        settle()
        require(
            not panel.actions and panel.heading.get() == "Clarification needed",
            "Missing text should require clarification",
        )
        panel.input.set("create a document saying the meeting is at noon")
        panel.plan_button.invoke()
        settle()
        require(
            panel.actions == [{"verb": "write", "text": "the meeting is at noon"}],
            "Wrong corrected plan",
        )
        replay("approval")
        require(not panel.job and panel.actions, "Spoken approval accepted")
        panel.input.set("Make a bar chart with Pens 7 and Ink 2")
        require(not panel.actions, "Stale plan")
        panel.plan_button.invoke()
        settle()
        require(
            panel.actions == [{"verb": "chart", "items": [["Pens", 7], ["Ink", 2]]}],
            "Wrong chart plan",
        )
        preview = panel.details.get("1.0", "end")
        require(
            all(t in preview for t in ("bar chart", "Pens", "Ink", "7", "2")),
            "Missing review",
        )
        require(not list(args.output_dir.iterdir()), "Premature publication")
        panel.run_button.invoke()
        settle()
        require(
            panel.status.get() == "All approved operations verified.",
            panel.details.get("1.0", "end"),
        )
        files = [p for p in args.output_dir.rglob("*") if p.is_file()]
        require(
            len(files) == 1 and files[0].suffix == ".xlsx" and not panel.actions,
            "Expected one workbook",
        )
        with ZipFile(files[0]) as book:
            charts = [
                p
                for p in book.namelist()
                if p.startswith("xl/charts/")
                and p.endswith(".xml")
                and ET.fromstring(book.read(p)).tag
                == "{http://schemas.openxmlformats.org/drawingml/2006/chart}chartSpace"
            ]
            require(len(charts) == 1, "Expected one chart")
            root_chart = ET.fromstring(book.read(charts[0]))
            bars = root_chart.findall(".//{*}barChart")
            require(
                len(bars) == 1 and bars[0].find("{*}barDir").get("val") == "bar",
                "Wrong chart",
            )
            series = bars[0].findall("{*}ser")
            require(len(series) == 1, "Unexpected series count")
            labels = [p.text for p in series[0].findall("{*}cat//{*}pt/{*}v")]
            values = [float(p.text) for p in series[0].findall("{*}val//{*}pt/{*}v")]
            require(labels == ["Pens", "Ink"] and values == [7, 2], "Unexpected data")
        return {
            "platform": platform.system(),
            "source": "synthetic WAV",
            "draft": draft,
            "cancel": True,
            "clarification": True,
            "edited_plan": True,
            "voice_approval_rejected": True,
            "files_before_approval": 0,
            "files_after_approval": 1,
            "horizontal_bar_series": {"labels": labels, "values": values},
        }
    finally:
        panel.close()
        if panel.job is not None:
            root.mainloop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("model", "planner-python", "speech-model"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--execute", required=True, action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        args.output_dir = Path(temp)
        print(json.dumps(check(args), indent=2))
