# Reviewed web app control

Open a standalone HTML application in a fresh Chromium window. The controller discovers named, visible buttons, text fields, checkboxes, radio buttons and single-select menus in the selected page. It reviews each instruction against the currently rendered controls, including controls revealed by earlier steps.

From the runtime directory, use the Python environment containing Playwright and its Chromium installation.

```sh
python -m native.web_control.driver
python -m native.web_control.driver --file "./planner.html"
python -m native.web_control.driver --url http://127.0.0.1:8080/planner
```

Without arguments, choose a file in the native file picker. On Windows, add `--edge` to use an installed Microsoft Edge. The source must be a trusted, non-sensitive, self-contained HTML page under 4 MiB. The URL mode reads one explicitly selected loopback HTTP document, without cookies or redirects. Both modes operate on a disposable offline copy. External assets, backend requests and saved changes are unavailable. The page can run embedded JavaScript and use inline CSS.

1. Read the available control labels and select options shown above the application.
2. Enter an instruction, for example `click "Open preferences" then select "Plum" from "Window tint" then fill "Caption" with "Evening" then click "Record" and see "Recorded"`.
3. Choose **Review**. Inspect the next step and choose **Run this step**. Glide checks the result and resolves the next requested control against the updated page. Approve each step individually.

Labels match exactly, ignoring case. Quote labels and values with straight double quotes. A request accepts up to eight steps. Fill and select verify the resulting value. For a click that changes text, add `and see "Recorded"` to check that the exact text newly appears in view. A click without that clause needs an observable change in the set or state of eligible controls. A missing result stops the sequence after the click.

Escape, Stop, manual input in the app, switching away from the visible window, changed app state before execution, or the 45-second review timeout invalidate approval. An off-screen, covered, disabled, ambiguous or unavailable target cannot be executed. File controls, submission buttons, links and recognized credential or other sensitive fields are excluded. Field recognition uses HTML metadata and label heuristics. Use a page whose contents and actions you already trust.

The sandboxed app frame has an opaque origin. The browser loads the one supplied HTML payload through a route handler, closes new pages, blocks further requests and runs without an existing browser profile. Actions use synthetic DOM events. Applications requiring trusted hardware events, server state, shadow trees or additional resources need another adapter.

## Verification

```sh
python -m native.web_control.driver --verify --headless
xvfb-run -a python -m native.web_control.driver --verify
```

The headed test moves focus to a second window. Both runs exercise the review UI, a dynamic four-step sequence, stale and ambiguous controls, manual intervention, unchanged results, sensitive controls, and a loopback request counter. Linux installations with Xpra also fill the Port field in the shipped Xpra connection form. No Xpra connection is made.
