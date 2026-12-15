# Local language panel

Glide takes a short English request and displays a proposed action list for review. The model receives text only. The separate OCR process gets a word and RGB pixels from the bundled simulator. The host accepts a small, typed action vocabulary. No generated code, shell instruction, file path, URL or provider response is executed as a command.

## Supported inputs

| Verb | Allowed arguments |
| --- | --- |
| `archive` | Atlas, Cedar, Delta or April |
| `pin` | Coral, Fern or Quartz |
| `download` | Lemon, Mocha or Basil |
| `write` | One line of supplied text, up to 480 printable characters. Use quotes to mark exact content. |
| `heading` | A quoted title and body for a new DOCX. On Windows the [Word adapter](../native/WORD_HEADING.md) applies Heading 1. |
| `chart` | A [horizontal bar chart](../office/CHART.md) with named items and integer values in a new XLSX. |
| `sheet` | Up to twelve distinct labels and plain signed integers. Quote labels containing conjunctions. The fixed columns are Item and Value. The last row contains a SUM. |
| `pdf` | One line of quoted text, up to 480 printable characters. LibreOffice Calc exports it as a fresh one-page PDF. |

Use up to four distinct operations in 640 printable characters. Start with requests such as “Archive Atlas, then pin Fern” or “Make a spreadsheet with Pens 7 and Ink 2”. Each simulated action runs in a new offline context. There is no shared filesystem or state between different simulated actions. The office outputs are independent real files. These tasks do not support implicit dependencies like “put that download into the spreadsheet.”

Enter `Create a PDF containing "Ready for review."` and select **Plan**. Review the quoted text and output folder, then select **Run approved plan**. The result shows the path to `document.pdf` inside a new `Glide-*` folder. The PDF workflow requires LibreOffice Calc and `pdftotext` from Poppler (`poppler-utils` on Debian or Ubuntu). On Windows, use the default WSL distribution for both dependencies.

## Development controls

Try `Pin Coral, then create a document titled "Field review" containing "Pens & ink are ready." then create a bar chart of Pens 7 and Ink 2, then create a PDF containing "Approved inventory."` The pin runs in the simulator. The other three steps write separate verified files. Close Word first on Windows.

**Saved drafts** stores only the instructions you explicitly save in a [local plaintext database](DRAFTS.md). Loading a draft requires a new plan. **Ask locally** streams a single text reply and clears any earlier plan. Even an answer that looks like an instruction cannot enable Run.

The installed model stays loaded for up to 60 idle seconds. Enable **Load model as I type** to start loading the weights early. Typing starts no actions. Pass `--cold-planner` to the panel to disable reuse. With optional speech installed, switch vocabulary with the microphone off. [Hands-free drafts](../voice/HANDS_FREE.md) are experimental and always need review.

For a titled document, quote both fields. Try `Start a new Word doc titled "Kitchen rota" with one body line, "Mira opens the cafe."` For a horizontal chart, pair each label with one integer. Try `Make a bar chart showing Morning at 12 and Evening at 8.` Use quotes around labels with numbers or conjunctions. Ambiguous row counts, partial requests and unsupported chart types require clarification. The [development evaluation](../evidence/alpha3/README.md) records where unfamiliar wording failed.

## Choose a planner in the review panel

Open **Planner settings** in the standard GGUF panel. **Use the installed GGUF** is the default. To use an already running local streaming server, select **Use a local streaming server**, enter its numeric loopback API URL and select or type its model alias. For example, use `http://127.0.0.1:8080/v1` and the alias configured on your server. Select **Apply**, check the destination shown above the instruction field, then select **Plan**. Changing the provider, alias or fallback clears the previous proposal and requires a new review.

Enable **Use the installed GGUF if the connection fails** to allow fallback when the initial connection fails before a response arrives. To disable streaming, switch back to **Use the installed GGUF**. Settings apply to the current panel session. [Transport and fallback behavior](PROVIDERS.md)

## Review, cancellation and privacy

The model can misunderstand wording and the parser can misidentify a label. Inspect **all** proposed actions and scroll if necessary. If a request is ambiguous, edit it and choose Plan again. There is no automatic fallback from a simulated task to physical desktop input. The local dispatcher validates the approved action list again, including argument types and size, before any action. The model has no approval channel.

On Windows the Word bridge refuses an existing Word session. It creates a hidden document using Word automation, disables macros for automation in that instance, saves a fresh DOCX without adding a recent-file entry, and checks that the instance exits. Word can add author metadata to a saved document. Review metadata before sharing. Calc runs in a temporary LibreOffice profile on Linux and in the default WSL distribution on Windows. An independent reader checks the Office ZIP/XML output, including the spreadsheet formula and calculated values, before publication. Poppler extracts the rendered PDF text and checks it against the approved content, allowing whitespace differences from page layout. Glide publishes the PDF only when it can verify the text.

Stop is local to this panel. In-flight model calls are discarded, pending actions are vetoed, and subsequent actions do not start once the stop is observed. Files already published remain. Office calls can take time to finish. If a call times out, check the application and output directory before retrying. Never assume a timeout proves there was no effect.

Inference uses the local CPU. Setup downloads software and model data. No provider key, microphone, background service, or global input monitor is needed. This is an experimental application with trusted local code. Run only reviewed copies and use test data.

## Components

- [planner.py](planner.py) implements the CPU model adapter, clause ordering, validation and clarification output.
- [panel.py](panel.py) owns the one-time review, edit invalidation and Stop controls.
- [runtime_host.py](runtime_host.py) starts the planner in a separate interpreter and routes approved operations.
- [goals.py](../sim/goals.py) runs fixed routes through the pixel controller. [lo.py](../office/lo.py) and [word.ps1](../office/word.ps1) create new Office files.
- [Evaluation](../eval/README.md) separates independent prompt testing from regression checks on known cases.

The standard launcher uses a pinned local GGUF. To select the [streaming provider](PROVIDERS.md), replace the panel's `--model PATH` with `--base-url URL --provider-model NAME`. For remote HTTPS endpoints also pass `--allow-hosted`. The panel shows the destination. Plan sends requests that require model inference to that endpoint. Glide parses explicit PDF requests locally. Dictation alone never submits a request. For local speech, see [voice setup](../voice/README.md). Model weights are downloaded separately and retain their own licenses.
