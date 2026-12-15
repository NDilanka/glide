"""Drive the window reader with a generated video track and real Tesseract."""

import argparse
import asyncio
import base64
import io
import json
import platform
from pathlib import Path

from PIL import Image
from playwright.async_api import async_playwright

from .window import open_reader

# This adapter only creates synthetic pixels. It cannot access any desktop.
VIDEO = """() => {
  const canvas = document.createElement('canvas');
  canvas.width = 960; canvas.height = 540;
  const c = canvas.getContext('2d');
  window.paint = (s,n=1) => {
    c.fillStyle = '#ffffff'; c.fillRect(0,0,canvas.width,canvas.height);
    c.fillStyle = '#162521'; c.font = 'bold 40px Arial';
    for (let i=0;i<n;i++) c.fillText(s,130,135+i*175);
  };
  window.paintOutside = color => {c.fillStyle=color;c.fillRect(735,220,90,75)};
  window.resizeSource = () => {canvas.width=1000; window.paint('Export as PDF',2)};
  window.permissionRequests=0;window.reads=0;
  window.surface='window';
  const read=window.findLocal;
  window.findLocal=async (...args)=>{
    reads++;
    window.sentImage=args[0];
    const result = await read(...args);
    if(window.delay){window.pending=true;await new Promise(resolve=>window.release=resolve)}
    return result;
  };
  navigator.mediaDevices.getDisplayMedia=async opt=>{
    if (opt.audio!==false || opt.monitorTypeSurfaces!=='exclude')throw Error("Scope");
    permissionRequests++;
    const track=canvas.captureStream(12);
    window.camera=track.getVideoTracks()[0];
    const get=camera.getSettings.bind(camera);
    camera.getSettings=()=>({...get(),displaySurface:surface});
    window.paint('Export as PDF');
    return track;
  };
}"""


async def check(args):
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=True,
            channel="msedge" if args.edge else None,
            args=["--disable-gpu"],
        )
        try:
            page, close = await open_reader(browser, args.tessdata)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))

            async def wait(expr):
                try:
                    async with asyncio.timeout(9):
                        while not await page.evaluate(expr):
                            await asyncio.sleep(0.035)
                except Exception:
                    print(errors, await page.locator("#result").inner_text())
                    raise

            async def drag_area(left, top, right, bottom):
                preview = await page.locator("video").bounding_box()
                assert preview is not None
                x, y, w, h = (preview[key] for key in ("x", "y", "width", "height"))
                await page.mouse.move(x + left * w, y + top * h)
                await page.mouse.down()
                await page.mouse.move(x + right * w, y + bottom * h, steps=5)
                await page.mouse.up()

            try:
                await page.evaluate(VIDEO)
                assert await page.evaluate(
                    "!permissionRequests && !reads && !video.srcObject"
                )
                await page.fill("#query", "Export as PDF")
                await page.click("#start")
                await wait("!mark.hidden")
                assert await page.evaluate(
                    "parseFloat(mark.style.left)>10 && parseFloat(mark.style.left)<15 && parseFloat(mark.style.top)>14 && parseFloat(mark.style.top)<22"
                )
                count = await page.evaluate("reads")
                await page.wait_for_timeout(600)
                assert await page.evaluate("reads") == count
                await page.evaluate("paint('Export as PDF',2)")
                await wait(
                    "mark.hidden && el('result').textContent.startsWith('Several')"
                )
                await page.evaluate("paintOutside('#ff00ff')")
                await drag_area(0.07, 0.05, 0.56, 0.36)
                await wait("region && !mark.hidden")
                assert await page.evaluate(
                    "parseFloat(mark.style.left)>10 && parseFloat(mark.style.left)<15 && parseFloat(mark.style.top)>14 && parseFloat(mark.style.top)<22"
                )
                payload = await page.evaluate("sentImage")
                with Image.open(io.BytesIO(base64.b64decode(payload))) as cropped:
                    assert 440 < cropped.width < 500 and 140 < cropped.height < 190
                    colors = cropped.convert("RGB").getcolors(
                        cropped.width * cropped.height
                    )
                    assert all(color != (255, 0, 255) for _, color in colors)
                count = await page.evaluate("reads")
                await page.evaluate("paintOutside('#00ffaa')")
                await page.wait_for_timeout(650)
                assert await page.evaluate("reads") == count
                assert await page.evaluate("!mark.hidden")

                await page.evaluate("window.delay=true; paint('Export as PDF now',2)")
                await wait("window.pending")
                await page.evaluate("paintOutside('#ff00ff')")
                await page.wait_for_timeout(140)
                await page.evaluate("window.delay=false;window.pending=false;release()")
                await wait("!mark.hidden")

                # Keep both OCR replies on an explicit barrier while changing the crop.
                await page.evaluate("window.delay=true; paint('Export as PDF here',2)")
                await wait("window.pending")
                await drag_area(0.07, 0.46, 0.62, 0.68)
                await page.evaluate("window.pending=false;release()")
                await wait("window.pending")
                assert await page.evaluate("mark.hidden")
                await page.evaluate("window.delay=false;window.pending=false;release()")
                await wait("!mark.hidden && parseFloat(mark.style.top)>46")

                await page.evaluate("el('preview').style.width='88%'")
                await wait("paused && !region && mark.hidden")
                count = await page.evaluate("reads")
                await page.wait_for_timeout(450)
                assert await page.evaluate("reads") == count
                await drag_area(0.07, 0.05, 0.62, 0.36)
                await wait("region && !mark.hidden")
                await page.evaluate("resizeSource()")
                await wait(
                    "video.videoWidth===1000 && paused && !region && mark.hidden"
                )
                count = await page.evaluate("reads")
                await page.wait_for_timeout(450)
                assert await page.evaluate("reads") == count
                await page.click("#whole")
                await wait(
                    "!paused && !region && mark.hidden && el('result').textContent.startsWith('Several')"
                )

                await page.evaluate("paint('Close')")
                await wait(
                    "mark.hidden && el('result').textContent.startsWith('No clear')"
                )
                await page.evaluate("window.delay=true; paint('Export as PDF')")
                await wait("window.pending")
                await page.evaluate("paint('Close')")
                await page.wait_for_timeout(260)
                await page.evaluate("window.delay=false;window.pending=false;release()")
                await wait(
                    "mark.hidden && el('result').textContent.startsWith('No clear')"
                )
                await page.fill("#query", "Close")
                await wait("!mark.hidden")
                await drag_area(0.07, 0.05, 0.56, 0.36)
                await wait("region && !mark.hidden")
                await page.evaluate("window.delay=true; paint('Close now')")
                await wait("window.pending")
                await page.keyboard.press("Escape")
                await page.evaluate("release();window.delay=false")
                await page.wait_for_timeout(250)
                assert await page.evaluate(
                    "mark.hidden && !video.srcObject && camera.readyState==='ended' && !last && !stream && !region && !drag && frame.width===1"
                )
                await page.evaluate("window.surface='monitor'")
                await page.click("#start")
                await wait("el('result').textContent.startsWith('Choose a single')")
                assert await page.evaluate(
                    "!stream && camera.readyState==='ended' && !video.srcObject"
                )
                if errors:
                    raise RuntimeError(errors)
                print(
                    json.dumps(
                        {
                            "platform": platform.system(),
                            "browser": "Edge" if args.edge else "Chromium",
                            "source": "generated canvas video stream",
                            "unique_match": True,
                            "duplicate_refused": True,
                            "changed_view_discarded": True,
                            "stop_discards_late_reply": True,
                            "whole_display_refused": True,
                            "unchanged_skipped": True,
                            "cropped_pixels_only": True,
                            "outside_region_ignored": True,
                            "preview_coordinates_verified": True,
                            "selection_discards_late_reply": True,
                            "resize_requires_new_scope": True,
                        },
                        indent=2,
                    )
                )
            finally:
                await close()
        finally:
            await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--tessdata", type=Path, required=True)
    asyncio.run(check(parser.parse_args()))
