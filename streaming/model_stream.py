"""Verify a live GGUF command stream on the bounded offline Notes fixture."""

import argparse
import json
import platform
import queue
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from .check import _replay, run_case
from .gate import unique_pairs
from .generate import REQUESTS

CASES = ("complete", "cancel", "wrong-label")
FORMAT = "glide.gguf-command-stream.v1"
MAX_CHUNKS = 96


def envelope(line, seq, session):
    command = json.loads(line, object_pairs_hook=unique_pairs)
    if type(command) is not dict:
        raise ValueError("invalid generated command")
    if set(command) == {"click_label"} and type(command["click_label"]) is str:
        op, label = "click_label", command["click_label"]
    elif set(command) == {"end"} and command["end"] is True:
        op, label = "end", ""
    else:
        raise ValueError("invalid generated command")
    return (
        json.dumps({"session": session, "seq": seq, "op": op, "label": label}) + "\n"
    ).encode("ascii")


class Decoder:
    def __init__(self):
        self.pending = ""
        self.index = 0
        self.last_ns = 0
        self.ended = False

    def feed(self, packet, session):
        kind, stamp, text = packet
        if (
            self.ended
            or type(stamp) is not int
            or stamp < self.last_ns
            or type(text) is not str
        ):
            raise ValueError("invalid producer packet")
        self.last_ns = stamp
        if kind == "eos" and not text and not self.pending and self.index == 4:
            self.ended = True
            return []
        if kind != "chunk" or not text or not text.isascii() or len(text) > 96:
            raise ValueError("invalid token chunk")
        self.pending += text
        lines = self.pending.split("\n")
        self.pending = lines.pop()
        if len(self.pending) > 96:
            raise ValueError("oversize partial command")
        ready = []
        for line in lines:
            if self.index >= 4 or len(line) > 96:
                raise ValueError("command limit")
            ready.append((stamp, envelope(line, self.index, session)))
            self.index += 1
        return ready


@contextmanager
def producer(args, case):
    child = subprocess.Popen(
        [
            str(args.llm_python),
            "-I",
            "-B",
            str(Path(__file__).with_name("generate.py")),
            str(args.gguf),
            case,
            "--wait",
        ],
        stdout=subprocess.PIPE,
        stdin=subprocess.PIPE,
    )
    packets = queue.Queue(maxsize=MAX_CHUNKS + 3)
    trace = []

    def read():
        try:
            for _ in range(MAX_CHUNKS + 1):
                raw = child.stdout.readline(1024)
                if not raw:
                    break
                if not raw.endswith(b"\n"):
                    raise ValueError("oversize source packet")
                packets.put_nowait(json.loads(raw))
        except (OSError, ValueError) as exc:
            packets.put_nowait(exc)
        finally:
            packets.put_nowait(None)

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    decoder = Decoder()

    def source(session, _case):
        child.stdin.write(b"begin\n")
        child.stdin.close()
        limit = time.monotonic() + 90
        while not decoder.ended:
            packet = packets.get(timeout=max(0, limit - time.monotonic()))
            if packet is None:
                raise RuntimeError("producer closed before EOS")
            if isinstance(packet, Exception):
                raise packet
            trace.append(packet)
            yield from decoder.feed(packet, session)

    try:
        yield source, trace, decoder
    finally:
        if child.poll() is None:
            child.kill()
        child.wait()
        child.stdin.close()
        reader.join(timeout=2)
        child.stdout.close()


def validate(report):
    try:
        from language.planner import MODEL_SHA

        if report["format"] != FORMAT or report["model_sha256"] != MODEL_SHA:
            return ["unknown format"]
        errors = _replay(report, cases=CASES, asynchronous=True)
        for run in report["runs"]:
            case = run["case"]
            if run["model_prompt"] != REQUESTS[case]:
                errors.append(case + ": model prompt")
            decoder = Decoder()
            ready = []
            trace = run["source_chunks"]
            if not 0 < len(trace) <= MAX_CHUNKS + 1:
                errors.append(case + ": chunk count")
            for packet in trace:
                ready.extend(decoder.feed(packet, run["session"]))
            rows = run["frames"]
            for (stamp, raw), row in zip(ready, rows, strict=True):
                if (stamp - run["origin_ns"]) // 1000 != row["sent_us"] or raw.decode(
                    "ascii"
                ) != row["wire"]:
                    errors.append(case + ": source provenance")
            if case == "complete":
                if (
                    not decoder.ended
                    or rows[0]["at_us"]["verified"] >= rows[-1]["sent_us"]
                ):
                    errors.append(
                        "first verified action must precede the generated end record"
                    )
            elif decoder.ended:
                errors.append(case + ": stream should be revoked")
        return errors
    except (
        KeyError,
        IndexError,
        TypeError,
        ValueError,
        AttributeError,
        StopIteration,
    ) as exc:
        return [f"invalid receipt ({exc})"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--verify", action="store_true")
    group.add_argument("--replay", type=Path)
    parser.add_argument("--tessdata", type=Path)
    parser.add_argument("--gguf", type=Path)
    parser.add_argument("--llm-python", type=Path)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.replay:
        report = json.loads(args.replay.read_text(encoding="utf-8"))
    else:
        if not (args.gguf and args.llm_python and args.tessdata):
            parser.error("--verify requires --gguf, --llm-python and --tessdata")
        from language.planner import MODEL_SHA
        from sim.trials import controller, sync_playwright

        report = {
            "format": FORMAT,
            "version": 1,
            "host": platform.system(),
            "model_sha256": MODEL_SHA,
            "command_source": "streaming llama.cpp GGUF",
            "decision_source": "independent fixture-state rule",
            "gguf": False,
            "runs": [],
        }  # gguf in the shared scorer means decision classifier.
        with (
            sync_playwright() as p,
            controller(SimpleNamespace(warm_ocr=args.tessdata, vlm=None)) as worker,
        ):
            browser = p.chromium.launch(
                channel="msedge" if args.edge else None, args=["--disable-gpu"]
            )
            try:
                report["browser"] = browser.version
                for case in CASES:
                    with producer(args, case) as (source, trace, decoder):
                        # Keep the iterator to drain the EOS packet after the terminal action.
                        iterator = None

                        def receive(session, name):
                            nonlocal iterator
                            iterator = source(session, name)
                            return iterator

                        record = run_case(
                            browser,
                            worker,
                            SimpleNamespace(gguf=None),
                            case,
                            source=receive,
                        )
                        if record["terminal"] == "end" and (
                            list(iterator) or not decoder.ended
                        ):
                            raise ValueError("unexpected data after end")
                        record.update(model_prompt=REQUESTS[case], source_chunks=trace)
                        report["runs"].append(record)
            finally:
                browser.close()
    errors = validate(report)
    if args.out:
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "errors": errors,
                "cases": {r["case"]: r["terminal"] for r in report["runs"]},
            }
        )
    )
    return bool(errors)


if __name__ == "__main__":
    raise SystemExit(main())
