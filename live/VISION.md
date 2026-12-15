# Live visual verification

`live.vision.Vision(tessdata_path)` warms the English Tesseract engine in the existing panel Python environment. `verify(png_bytes, control)` checks the proposed control's label against its pixels. The caller supplies a fresh PNG captured at CSS pixel scale and the `label`, `kind` and `[x, y, width, height]` `box` from the same observation. Call `close()` when the live session ends.

```python
from live.vision import Vision

vision = Vision(tessdata_path)
try:
    png = page.screenshot(type="png", scale="css")
    corroborated = vision.verify(png, control)
finally:
    vision.close()
```

Verification reads only the bounded screenshot crop and compares its dominant English text line with the requested label. It ignores case and whitespace differences and requires confident recognition of the complete line. Small captions can accompany a title. Ambiguous or incomplete text, invalid PNGs, off-screen boxes, and controls with no matching rendered text return `False`. Custom fonts, small text, icons, and accessible names rendered outside their control may require a different evidence source.

Keep the DOM state check and approval boundary in the live stream. OCR corroborates visible text in a location. It cannot establish control identity, clickability, intent, or the effect of an action. Screenshot bytes and OCR output stay local.

With Playwright Chromium and English tessdata present, run the live screenshot tests from the runtime directory using the panel interpreter.

```bash
GLIDE_TESSDATA=/usr/share/tesseract-ocr/5/tessdata OMP_THREAD_LIMIT=1 \
  python -m unittest live.test_vision -v
```

The tests open Files, Notes, and Browser through the live browser entry point. They check real launcher, file row, note, browser card, Archive, Pin, Unpin, and Save pixels. They also check substituted coordinates, stale actions, icon-only controls, mislabeled buttons, truncated labels, and mixed neighboring controls. Set `GLIDE_TEST_BROWSER_CHANNEL=msedge` to exercise an installed Edge browser.
