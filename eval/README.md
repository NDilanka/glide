# Evaluating instruction following

These experiments separate **understanding the request** from **doing the work**. The model sees the instruction and the planner's normal capability descriptions. A second process compares the full proposed list with independent expected operations, arguments and order. A mismatch withholds execution. A correct refusal requires an empty action list. A correct plan for an actionable request counts as a workflow success only when every operation verifies.

## Results before seeing each test set

The test writer worked independently from the person implementing the planner. Each set was frozen before its first run. The planner changed between sets. No run estimates open-ended desktop success.

| First exposure | Exact plans, including refusals | Source and scope |
| --- | ---: | --- |
| Initial 36 | 26/36 | [Linux proposals](../evidence/nl-linux-first.json), planning only |
| Fresh 20 after revisions | 11/20 | [Linux execution](../evidence/nl-linux-transfer.json), including five correct abstentions |
| Last fresh 24 after further revisions | 22/24 on each system | [Linux](../evidence/natural/blind-linux.json) and [Windows](../evidence/natural/blind-windows.json) |

On the last fresh test the planner declined all six negative cases and completed 16 of 18 actionable workflows per system. All 19 operations in accepted workflows verified. Two spreadsheet requests failed during planning. One used values before labels, and the other used parentheses around counts. Neither produced a file. The run was repeated on the same 24 instructions on two systems, so there are 24 distinct prompts.

## Regression testing

After the spreadsheet fixes the [80 known prompts](regression.json) matched 80/80 on [Linux](../evidence/natural/rc-linux.json) and [Windows](../evidence/natural/rc-windows.json). These are regression checks on seen examples. They include 19 abstentions, 61 actionable workflows and 71 individually checked actions per system.

The [release suite](qualification.json) adds 16 boundary cases for deferral, status questions, negation, unsupported actions, exact literal text and quoted labels. Generate a new holdout before making claims about generalization. The desktop tasks have fixed routes, the simulator resets per action, and tasks with the same wording may follow different routes on new models.

### Alpha qualification

Both [Linux](../evidence/natural/alpha-linux.json) and [Windows](../evidence/natural/alpha-windows.json) matched 96/96 expected outcomes on the same known regression set. This includes 33 refusals. All 63 actionable workflows completed on each host. Counts per system follow.

| Route | Verified operations | What was inspected |
| --- | ---: | --- |
| Simulated Files / Notes / Browser | 16 / 16 / 15 | State changes, click receipts and downloaded bytes |
| New DOCX | 14 | Exact text in DOCX XML from Microsoft Word on Windows or LibreOffice Writer on Linux |
| New XLSX | 12 | Labels, integer values, formula and cached sum from LibreOffice Calc on Linux or WSL |

The Windows controller was built natively for testing. The downloaded Windows release is a separate GNU cross-build. The benchmark starts with a warm model and the normal launcher starts a new model process, so the planning-time fields should not be quoted as interactive response latency.

The [Linux panel](../evidence/natural/panel-linux.json) and [Windows panel](../evidence/natural/panel-windows.json) checks submitted the same three-step request through Tk. They stopped one planning attempt, edited another to invalidate approval, approved the complete plan once, and independently read the DOCX and XLSX from temporary storage. The workbook contained 7 pens, 2 ink units and a total of 9.

## Verify saved reports without a model

Run from the repository root with Python 3.12 or newer.

```sh
python3 eval/audit_language.py evidence/natural/blind-linux.json --heldout eval/final.json
python3 eval/audit_language.py evidence/natural/blind-windows.json --heldout eval/final.json
python3 eval/audit_language.py evidence/natural/rc-linux.json --heldout eval/regression.json
python3 eval/audit_language.py evidence/natural/rc-windows.json --heldout eval/regression.json
python3 eval/audit_language.py evidence/natural/alpha-linux.json --heldout eval/qualification.json
python3 eval/audit_language.py evidence/natural/alpha-windows.json --heldout eval/qualification.json
python3 -m unittest discover -s eval
```

The auditor recalculates counts from the ordered cases. It checks downloaded bytes, changed file or note, DOCX text, and workbook rows, formula and calculated sum. It fails on malformed evidence, a proposal for a required refusal, execution of an incorrect plan, or a bad effect. Check the exact-plan count too. An abstention on a valid request reduces coverage but does not cause an erroneous action. Saved report checks cannot prove the integrity of the machine that generated them.

## Run the release suite

Set up the [Linux panel](../language/setup.sh) first. Use the printed environment paths if your cache or tessdata location differs. The first step only plans. The second creates disposable files using installed Office applications. On Windows keep Word closed and use a test session. Reports require fresh output names.

```sh
cache="${XDG_CACHE_HOME:-$HOME/.cache}/glide-language"
export PLAYWRIGHT_BROWSERS_PATH="$cache/chromium"
"$cache/planner-env/bin/python" language/bench.py --model "$cache/qwen2.5-1.5b-instruct-q4_k_m.gguf" --input eval/qualification.json --output plans.json
"$cache/panel-env/bin/python" language/run_suite.py --plans plans.json --input eval/qualification.json --execute --warm-ocr /usr/share/tesseract-ocr/5/tessdata --output effects.json
python3 eval/audit_language.py effects.json --heldout eval/qualification.json
```

In Windows Command Prompt from the extracted bundle, after setup, use the following.

```bat
.glide-plan\Scripts\python.exe language\bench.py --model language\qwen.gguf --input eval\qualification.json --output plans.json
.glide-venv\Scripts\python.exe language\run_suite.py --plans plans.json --input eval\qualification.json --edge --execute --warm-ocr tessdata --output effects.json
.glide-venv\Scripts\python.exe eval\audit_language.py effects.json --heldout eval\qualification.json
```

The suite keeps model weights resident across prompts. Timing excludes model startup and includes fast local rejections. The development panel reuses a local model worker for up to 60 idle seconds. See [paired panel timings](../evidence/alpha3/README.md) for the cost of starting a fresh process. The [panel check](../language/check_panel.py) exercises Stop during planning, edit invalidation, explicit approval, three effects and file readback on a hidden Tk window. [Simulator latency](../sim/README.md) excludes language planning.

Run `python3 eval/audit_development.py` from the repository root to verify the development records against the prompt sets, expected effects and fixture results. This audits saved reports. It does not rerun models or access the desktop.

The [new office requests](desk.json) were independently written and frozen at SHA-256 `bda5ea9e213134ef2348834cf134dcd19b98f03f206d536c7e032b9d76ba52c6`. Both platforms matched 7/16 on the first pass. After the grammar changes, both matched 16/16 and verified 15 operations. [First pass and regression evidence](../evidence/alpha3/README.md)
