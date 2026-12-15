"""Read one base64 PNG crop per line and transcribe it on the local CPU."""

import argparse
import base64
import io
import json
import os
import sys
from pathlib import Path

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ["TOKENIZERS_PARALLELISM"] = "false"

import torch
from PIL import Image
from transformers import AutoModelForImageTextToText, AutoProcessor


def main():
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("--model-dir", type=Path, required=True)
    model_dir = arguments.parse_args().model_dir.resolve()
    if not model_dir.is_dir():
        arguments.error(f"model directory does not exist: {model_dir}")

    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    processor = AutoProcessor.from_pretrained(
        model_dir, local_files_only=True, use_fast=False
    )
    model = AutoModelForImageTextToText.from_pretrained(
        model_dir, local_files_only=True, use_safetensors=True, dtype=torch.float32
    ).eval()
    prompt = processor.apply_chat_template(
        [
            {
                "role": "user",
                "content": [
                    {"type": "image"},
                    {
                        "type": "text",
                        "text": "Read the single word in this image. Reply with exactly the word you see.",
                    },
                ],
            }
        ],
        add_generation_prompt=True,
        tokenize=False,
    )
    with torch.inference_mode():
        for line in sys.stdin:
            try:
                request = json.loads(line)
                if not isinstance(request, dict) or not isinstance(
                    request.get("image"), str
                ):
                    raise TypeError("image must be a base64 PNG string")
                png = base64.b64decode(request["image"], validate=True)
                with Image.open(io.BytesIO(png), formats=("PNG",)) as source:
                    image = source.convert("RGB")

                # Each request is already a small crop. One global image is enough.
                inputs = processor(
                    text=prompt,
                    images=[image],
                    images_kwargs={"do_image_splitting": False},
                    return_tensors="pt",
                )
                tokens = model.generate(**inputs, max_new_tokens=12, do_sample=False)
                answer = processor.decode(
                    tokens[0, inputs.input_ids.shape[-1] :], skip_special_tokens=True
                )
                reply = {"text": answer.strip().strip("`\"'“”‘’.").strip()}
            except (
                ValueError,
                OSError,
                TypeError,
                Image.DecompressionBombError,
            ) as error:
                reply = {"error": str(error)}
            except RuntimeError as error:
                print(f"SmolVLM inference failed: {error}", file=sys.stderr)
                reply = {"error": "SmolVLM inference failed"}
            print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    main()
