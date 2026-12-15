# Read a highlighted word in Live Lab

Start the launcher with the interpreter for the local vision model and the directory containing its downloaded weights. The same two options work with `python -m live.panel` alongside its planner and OCR options.

```sh
python glide_launcher.py --vlm-python /path/to/vision/python --model-dir /path/to/vision/model
```

Open **Live lab**, select **Directory** and choose **Preview**. The first step highlights **Staff**. Choose **Read highlighted word locally** to compare the model's transcription with the step label. The reader is available on annotated click targets with a single alphabetic label and visible text. The control crop must fit inside the saved screenshot and within 320 × 120 pixels.

The model starts on the first request and receives just the unmarked crop from that review frame. An identical crop can reuse its previous transcription. Each request compares the answer with the current step label. Changing steps or editing the instruction discards an outstanding read. **Stop**, Escape, closing the panel, or an enabled voice Stop cancels a pending read. A match or mismatch leaves the existing **Approve and replay once** decision with the user.

## Verify the panel

```sh
python -m live.check_review_reader --model /path/to/planner.gguf \
  --planner-python /path/to/planner/python --tessdata /path/to/tessdata \
  --vlm-python /path/to/vision/python --model-dir /path/to/vision/model
```

For a headless Linux check, prefix the command with `xvfb-run -a`. Add `--edge` to use installed Edge on Windows. Supply `--speech-model /path/to/vosk/model` to also test voice Stop with a recorded phrase. The check exercises a real Directory preview, local transcription, a mismatched caption, a late reply after navigation, Stop, close and one-use replay.
