"""Record a real private practice session, using a generated microphone source."""

import argparse
import base64
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from playwright.sync_api import sync_playwright

from duplex.check_steer_holdout import Case, _clip
from native.web_control.voice_check import _SYNTH
from native.web_control.voice_review import load_models

from .driver import Session, launch


class RecordingBrowser:
    """Enable Playwright capture only for this generated, offline demo."""

    def __init__(self, browser, directory):
        self.browser = browser
        self.directory = directory

    def new_context(self, **options):
        size = {"width": 1160, "height": 870}
        return self.browser.new_context(
            **{**options, "viewport": size},
            record_video_dir=self.directory,
            record_video_size=size,
        )


def run(session, folders, clip, start):
    page = session.page
    page.evaluate(_SYNTH)
    # Captions describe only generated inputs and independently checked effects.
    # The actual application state and the review controls stay untouched.
    page.evaluate("""()=>{
      const caption=document.createElement('aside');
      caption.innerHTML='<b id="source"></b><span id="words"></span>';
      caption.style.cssText='position:fixed;bottom:16px;left:88px;width:984px;min-height:72px;background:#112e39;color:white;border-radius:14px;display:flex;align-items:center;gap:20px;padding:20px;font-size:18px';
      caption.querySelector('b').style.cssText='font-size:13px;background:#d0f6e5;padding:6px 10px;color:#064939;border-radius:6px;white-space:nowrap';
      document.body.append(caption);
      document.querySelector('main').style.paddingBottom='20px';
      by('voice-help').hidden=true;
      document.addEventListener('click',e=>{
        if(!e.isTrusted||!e.clientX)return;
        const rip=document.createElement('div');
        rip.style.cssText='position:fixed;width:32px;height:32px;pointer-events:none;border:3px solid #3495ef;border-radius:100%;z-index:10;background:#75c9ff55';
        rip.style.left=(e.clientX-16)+'px';rip.style.top=(e.clientY-16)+'px';
        document.body.append(rip);
        rip.animate([{transform:'scale(.5)'},{opacity:0, transform:'scale(2)'}],540).finished.then(()=>rip.remove());
      },true);
    }""")

    def caption(source, words):
        page.evaluate(
            "([s,t])=>{by('source').textContent=s;by('words').textContent=t;}",
            [source, words],
        )
        if not page.evaluate(
            "document.querySelector('.controls').getBoundingClientRect().bottom < document.querySelector('aside').getBoundingClientRect().top"
        ):
            raise ValueError("Practice controls exceed recording viewport.")

    def wait(predicate, deadline=16):
        until = monotonic() + deadline
        while not predicate():
            if monotonic() > until:
                raise TimeoutError("No verified practice result before the deadline.")
            session.tick()
            page.wait_for_timeout(22)

    def pause(seconds):
        done = monotonic() + seconds
        wait(lambda: monotonic() >= done)

    caption("Typed request", "Choose a sample report and review the destination.")
    pause(0.6)
    page.select_option("#folder", "Reports")
    page.locator("#request").press_sequentially("Save Weather", delay=88)
    pause(0.3)
    page.click("#prepare")
    wait(lambda: page.evaluate("armed && selected==='weather'"))
    pause(1.1)
    page.click("#save")
    wait(lambda: session.pending is not None)
    assert session.delivered == 1 and not session.saved
    caption("First approval", "Weather is buffered. The destination is still empty.")
    pause(0.9)
    page.click("#speak")
    wait(lambda: page.evaluate("by('speak').dataset.listening==='true'"))
    assert session.pending is None and session.proposal is None
    caption("Generated speech", "“Show the weather … actually, the calendar.”")
    offset = round(1000 * (monotonic() - start))
    page.evaluate("playClip", base64.b64encode(clip).decode("ascii"))
    wait(lambda: page.evaluate("armed || !planning"))
    assert page.evaluate(
        "armed && selected==='calendar' && tracks.every(t=>t.readyState==='ended')"
    )
    assert session.delivered == 1 and all(
        not list(p.iterdir()) for p in folders.values()
    )
    caption("New review", "The old approval is gone. Calendar needs a fresh decision.")
    pause(1.65)
    page.click("#save")
    if session.writer:
        wait(lambda: session.pending is not None)
        pause(0.65)
        # Pause retires the button on press, before the pointer is released.
        page.locator("#pause").hover()
        page.mouse.down()
        wait(lambda: session.pending is None)
        assert page.evaluate("stage==='paused' && !armed")
        page.mouse.up()
        assert page.evaluate("stage==='paused' && !planning")
        caption("Paused", "The browser delivered Calendar. Reports is still empty.")
        pause(2.15)
        assert all(not list(p.iterdir()) for p in folders.values())
        page.click("#resume")
        wait(
            lambda: page.evaluate("stage==='review' && armed && selected==='calendar'")
        )
        assert session.delivered == 2 and session.saved == 0
        caption(
            "Review again",
            "Glide found the file in its new position. Saving needs a new approval.",
        )
        pause(1.75)
        page.click("#save")
    caption("Approved", "Glide checks the file and destination again before saving.")
    wait(lambda: page.evaluate("stage==='complete'"))
    assert session.saved == 1 and session.delivered == (3 if session.writer else 2)
    target = folders["Reports"] / "calendar.txt"
    assert not list(folders["Inbox"].iterdir()) and list(
        folders["Reports"].iterdir()
    ) == [target]
    assert (
        target.read_bytes()
        == b"Calendar\n\nWednesday team review. Thursday walkthrough. Friday handoff.\n"
    )
    caption(
        "Verified on disk",
        "Only calendar.txt was saved in Reports. Its contents match.",
    )
    pause(2)
    if session.writer:
        from native.word_heading import read_back

        caption("Follow-up", "Ask for a document using the file just saved.")
        field = page.locator("#request")
        field.fill("")
        field.press_sequentially("Turn it into a document", delay=69)
        pause(0.45)
        page.click("#prepare")
        wait(lambda: page.evaluate("armed && documentRequested"))
        assert page.inner_text("#document-source") == "calendar.txt"
        assert page.inner_text("#document-destination") == "Reports"
        assert page.inner_text("#filename") == "calendar.docx"
        assert page.inner_text("#document-title") == "Calendar"
        assert page.inner_text("#document-style") == "Title · Heading 1"
        body = "Wednesday team review. Thursday walkthrough. Friday handoff."
        assert page.inner_text("#document-body") == body
        caption("New approval", "Check the heading, body and folder before approving.")
        pause(2.4)
        assert session.writer._job is None
        page.click("#save")
        caption(
            "LibreOffice Writer",
            "Create a DOCX and check the style and text before saving.",
        )
        wait(lambda: page.evaluate("stage==='complete'"), deadline=30)
        document = target.with_suffix(".docx")
        read_back(document, "Calendar", body, formatted=True)
        assert session.writer.published == 1
        assert not list(folders["Inbox"].iterdir())
        assert set(target.parent.iterdir()) == {document, target}
        caption(
            "Verified on disk",
            "The heading and text in calendar.docx match. Weather was never saved.",
        )
        pause(2.4)
    return offset


def main():
    if not __debug__:
        raise RuntimeError("Assertions must be enabled.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument(
        "--document",
        action="store_true",
        help="Include the real Linux Writer follow-up.",
    )
    for name in ("speech-model", "question-model", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    args.headless = True
    if args.output.suffix.lower() != ".mp4" or args.output.exists():
        parser.error("Choose an unused MP4 output filename.")
    if args.document:
        from .document import available

        if not available():
            parser.error("The document recording requires LibreOffice Writer on Linux.")
    models = load_models(args.speech_model, args.question_model)
    clip = _clip(
        Case(
            "repair",
            "slt",
            "quiet",
            ("show the weather", "actually the calendar"),
            pause_ms=850,
        ),
        1,
    )
    with (
        TemporaryDirectory(prefix="glide-queue-film-") as directory,
        sync_playwright() as pw,
    ):
        folders = {k: Path(directory) / k for k in ("Inbox", "Reports")}
        for folder in folders.values():
            folder.mkdir()
        browser = launch(pw, args)
        try:
            start = monotonic()
            session = Session(
                RecordingBrowser(browser, directory),
                folders,
                models=models,
                documents=args.document,
            )
            video = session.page.video
            try:
                assert (session.writer is not None) == args.document
                off = run(session, folders, clip, start)
            finally:
                session.close()
            recording = video.path()
        finally:
            browser.close()
        # Playwright captures video without sound. Add the exact input PCM
        # supplied to the generated track at its original wall-clock offset.
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-n",
                "-i",
                str(recording),
                "-f",
                "s16le",
                "-ar",
                "24000",
                "-ac",
                "1",
                "-i",
                "pipe:0",
                "-af",
                f"adelay={off}:all=1,apad",
                "-shortest",
                "-c:v",
                "libx264",
                "-crf",
                "16",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                "-c:a",
                "aac",
                str(args.output),
            ],
            input=clip,
            check=True,
        )
        print(
            json.dumps(
                {
                    "synthetic": True,
                    "voice_offset_ms": off,
                    "correct_artifact": True,
                    "files": 1 + int(args.document),
                    "writer_read_back": args.document,
                    "paused_and_reviewed_again": args.document,
                }
            )
        )


if __name__ == "__main__":
    main()
