"""Record a paced demonstration of Glide's three offline desktop tasks."""

import argparse
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright
from trials import SIZE, TASK, TASKS, FastCapture, controller, run_glide, verify


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--warm-ocr", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--execute", required=True, action="store_true")
    args = parser.parse_args()
    args.vlm = None
    if args.output.exists() or args.output.suffix != ".webm":
        parser.error("pick an unused .webm output path")
    with (
        tempfile.TemporaryDirectory() as temp,
        sync_playwright() as pw,
        controller(args) as worker,
    ):
        browser = pw.chromium.launch(args=["--disable-gpu"])
        page = browser.new_page(
            offline=True,
            viewport=SIZE,
            service_workers="block",
            accept_downloads=True,
            record_video_dir=temp,
            record_video_size=SIZE,
        )
        video = page.video
        surface = FastCapture(page)
        files = []
        page.on("download", files.append)
        for task, words in TASKS.items():
            files.clear()
            page.goto(f"{TASK.as_uri()}?seed=0")
            before = page.evaluate("window.receipt()")
            steps = []
            for word in words:
                # These pauses and the brief click marker are for viewers only.
                # Remove the marker before sending the next observation.
                page.wait_for_timeout(580)
                step = run_glide(
                    worker,
                    surface,
                    word,
                    "paced",
                    args.execute,
                    time.monotonic() + 4,
                    None,
                )
                steps.append(step)
                if step["outcome"] != "delivered":
                    raise RuntimeError(f"could not deliver {word}")
                page.evaluate(
                    """async ([x,y]) => {
                  const marker = document.createElement('div');
                  marker.style.cssText = 'position:fixed;pointer-events:none;z-index:9000;width:23px;height:23px;border-radius:50%;border:3px solid #fff;background:#f05a27b0;box-shadow:0 1px 5px #082a47aa;';
                  marker.style.left = x-11+'px'; marker.style.top = y-11+'px';
                  document.body.append(marker);
                  await marker.animate([{transform:'scale(.55)'},{transform:'scale(1.6)',opacity:0}], 360).finished;
                  marker.remove();
                }""",
                    step["calls"][-1]["point"],
                )
            page.wait_for_timeout(950)
            downloads = []
            for i, file in enumerate(files):
                path = Path(temp) / str(i)
                file.save_as(path)
                downloads.append(
                    {
                        "filename": file.suggested_filename,
                        "content": path.read_bytes().decode(),
                    }
                )
            errors = verify(
                task, before, page.evaluate("window.receipt()"), downloads, steps
            )
            if errors:
                raise RuntimeError(f"{task}: {errors}")
            print(task, "verified")
        page.context.close()
        video.save_as(args.output)
        browser.close()


if __name__ == "__main__":
    main()
