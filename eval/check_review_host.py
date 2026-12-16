"""Run the offline review checks serially and print one compact JSON receipt."""

import argparse
import json
import os
import queue
import re
import signal
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from time import monotonic

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from eval import audit_downloads, audit_preview_timing, audit_review, audit_turns
from eval.audit_steering import count, fields, read_json, require

_CHILD_BYTES = 52_000
_REPORT_BYTES = 60_000
_FAILURE_RESERVE = 1024
_CAPTURE_ERRORS = {
    "start_failed",
    "timeout",
    "excess_output",
    "child_exit",
    "read_failed",
}
_VOICE = ("--speech-model", "--question-model")


@dataclass(frozen=True)
class Check:
    name: str
    module: str
    timeout: int
    models: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()


TIMING = (
    Check("preview", "duplex.check_preview_offsets", 120, ("--model",)),
    Check("paced", "duplex.check_turns", 180, ("--model", "--question-model")),
)
INTERACTION = (
    Check("manual", "native.web_control.check_manual_voice", 150, _VOICE),
    Check("choices", "native.web_control.check_choices", 60),
    Check("typed-repair", "native.web_control.check_typed_repair", 60),
    Check("paired-review", "native.web_control.check_paired_review", 60),
    Check(
        "journal",
        "native.web_control.driver",
        150,
        _VOICE,
        ("--verify-voice", "--headless"),
    ),
    Check("vale", "sim.check_voice_review", 90, _VOICE),
    Check("manual-vale", "sim.check_manual_voice_review", 150, _VOICE),
    Check("downloads", "sim.downloads.check", 90),
    Check("pointer", "sim.downloads.check_pointer", 90),
    Check("downloads-voice", "sim.downloads.check_voice", 150, _VOICE),
    Check("portable", "sim.downloads.check_document", 90, flags=("--portable",)),
    Check("pause", "sim.downloads.check_pause", 90, flags=("--portable",)),
    Check("selected", "sim.downloads.check_selected", 90),
    Check("selected-voice", "sim.downloads.check_selected_voice", 150, _VOICE),
    Check("extended", "native.web_control.check_extended_voice", 150, _VOICE),
    Check("guidance", "sim.downloads.check_follow_highlight", 90),
)
GROUPS = {
    "timing": TIMING,
    "interaction": INTERACTION,
    "all": TIMING + INTERACTION,
    "files": tuple(
        s for s in INTERACTION if s.module.startswith("sim.downloads.") and not s.models
    ),
}

# Existing evidence validators cover the stable receipt formats. The remaining
# rules admit only the booleans and counters those generated checks emit.
_BROWSER_RECEIPTS = {
    "guidance": (
        (
            "highlight_only",
            "typed_correction",
            "confirmed_reference",
            "reference_consumed",
            "folder_checked",
            "quoted_original",
            "changed_original_blocked",
        ),
        {
            "tracked_rotations": 6,
            "stale_references_blocked": 9,
            "deliveries_before_approval": 0,
            "verified_files": 1,
        },
    ),
    "extended": (
        (
            "no_premature_review",
            "late_cancellation",
            "toolbar_verified",
            "manual_exclusive",
            "capture_closed",
        ),
        {"pause_ms": 1150, "clicks_before_approval": 0, "clicks_after_approval": 1},
    ),
    "selected-voice": (
        (
            "spoken_correction",
            "approved_copy_superseded",
            "stale_callbacks_blocked",
            "stop_and_missing_source_blocked",
            "source_content_private",
        ),
        {"files_before_corrected_approval": 0, "verified_copies": 1, "browser_downloads": 0},
    ),
    "selected": (
        (
            "host_only_content",
            "unselected_refused",
            "changed_before_approval_refused",
            "changed_after_approval_refused",
            "existing_copy_preserved",
            "changed_review_refused",
            "pause_revoked",
            "separate_approval",
            "typed_correction",
            "row_review",
            "long_label_fallback",
            "held_review_aborted",
            "full_destination_checked",
            "paused_row_requires_approval",
            "utf8_preserved",
            "originals_intact",
        ),
        {"selected_files": 5, "saved": 2, "browser_downloads": 0},
    ),
    "pause": (
        (
            "delayed_blob_dropped",
            "document_after_resumed_save",
            "portable_docx",
            "pause_before_dispatch",
            "pause_before_final_claim",
            "fresh_keyboard_review",
            "correct_contents",
        ),
        {"saved": 1, "pause_and_stop_distinct_layouts": 3, "invalidations": 6},
    ),
    "choices": (
        (
            "miss_recovered",
            "no_microphone",
            "unique_visible_choices",
            "separate_run",
            "aligned_outline",
            "stale_press_blocked",
            "held_stop_blocked",
            "changed_app_blocked",
            "diagnostic_controls_hidden",
        ),
        {"app_clicks": 1},
    ),
    "typed-repair": (
        (
            "microphone_off_on_edit",
            "late_result_discarded",
            "miss_recovered",
            "no_transcript_transfer",
            "aligned_outline",
            "stale_review_blocked",
            "keyboard_approval",
            "quoted_command_preserved",
        ),
        {
            "refusals": 9,
            "planner_calls_for_locators": 0,
            "clicks_before_approval": 0,
            "approved_clicks": 2,
        },
    ),
    "paired-review": (
        (
            "disputed_review_blocked",
            "stopped_completion_discarded",
            "corrected_outline_aligned",
            "tracks_ended",
        ),
        {"clicks_before_approval": 0, "approved_clicks": 1},
    ),
    "pointer": (
        (
            "default_off",
            "moving_to_save_allowed",
            "movement_before_dispatch_cancelled",
            "delayed_delivery_discarded",
            "movement_immediately_before_claim_cancelled",
            "movement_after_claim_kept_receipt",
            "stationary_keyboard_save_completed",
            "one_css_pixel_cancelled",
            "movement_with_option_off_completed",
            "focus_loss_cancelled",
        ),
        {"browser_downloads": 6, "files_published": 3},
    ),
}
_VALIDATORS = {
    "preview": lambda data: audit_preview_timing.preview(
        data, "windows" if sys.platform == "win32" else "linux"
    ),
    "paced": lambda data: audit_turns.paced(data, prior=False),
    "manual": audit_review.manual,
    "manual-vale": lambda data: audit_review.manual(data, simulator=True),
    "journal": audit_turns.journal_check,
    "vale": audit_turns.vale,
    "downloads": audit_downloads.typed,
    "downloads-voice": audit_downloads.voice,
    "portable": lambda data: audit_downloads.document(data, portable=True),
}


def _validate(name, payload):
    data = read_json(payload.decode("utf-8-sig"))
    require(
        isinstance(data, dict) and data.get("synthetic") is True,
        "expected synthetic receipt",
    )
    if name in _VALIDATORS:
        _VALIDATORS[name](data)
    else:
        flags, counts = _BROWSER_RECEIPTS[name]
        extras = ("pcm_sha256",) if name == "extended" else ()
        fields(
            data, ("synthetic", "browser_version", *flags, *counts, *extras), "browser receipt"
        )
        if name == "extended":
            require(
                isinstance(data["pcm_sha256"], str)
                and re.fullmatch("[0-9a-f]{64}", data["pcm_sha256"]),
                "invalid synthetic audio digest",
            )
        require(
            isinstance(data["browser_version"], str)
            and re.fullmatch(r"[0-9]+(?:\.[0-9]+){3}", data["browser_version"]),
            "invalid browser version",
        )
        require(all(data[key] is True for key in flags), "browser check failed")
        require(
            all(
                count(data[key]) and data[key] == expected
                for key, expected in counts.items()
            ),
            "incorrect browser counts",
        )
    return data


def _read_stdout(stream, output):
    data = bytearray()
    try:
        with stream:
            while len(data) <= _CHILD_BYTES:
                more = stream.read(_CHILD_BYTES + 1 - len(data))
                if not more:
                    break
                data.extend(more)
    except OSError:
        output.put(None)
    else:
        output.put(bytes(data))


def _stop(process):
    # Only the subprocess we started (and its descendants) may be terminated.
    if process.pid <= 1 or process.poll() is not None:
        return
    if sys.platform == "win32":
        taskkill = (
            Path(os.environ.get("SystemRoot", r"C:\Windows"))
            / "System32"
            / "taskkill.exe"
        )
        try:
            subprocess.run(
                [str(taskkill), "/pid", str(process.pid), "/t", "/f"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
                timeout=3,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        pass


def _capture(command, timeout):
    environment = os.environ.copy()
    environment.pop("PYTHONOPTIMIZE", None)
    environment.pop("GLIDE_OPENAI_API_KEY", None)
    environment.setdefault("OMP_THREAD_LIMIT", "1")
    options = (
        {"creationflags": subprocess.CREATE_NO_WINDOW}
        if sys.platform == "win32"
        else {"start_new_session": True}
    )
    try:
        process = subprocess.Popen(
            command,
            cwd=ROOT,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
            **options,
        )
    except OSError:
        return "start_failed", b""
    try:
        deadline = monotonic() + timeout
        output = queue.Queue()
        threading.Thread(
            target=_read_stdout, args=(process.stdout, output), daemon=True
        ).start()
        data = output.get(timeout=timeout)
        if data is None:
            return "read_failed", b""
        if len(data) > _CHILD_BYTES:
            return "excess_output", b""
        if process.wait(timeout=max(0, deadline - monotonic())):
            return "child_exit", b""
        return "ok", data
    except (queue.Empty, subprocess.TimeoutExpired):
        return "timeout", b""
    finally:
        if process.poll() is None:
            _stop(process)


def _local_model(value, *, directory):
    if value is None:
        return None
    try:
        path = value.expanduser().absolute()
        exists = path.is_dir() if directory else path.is_file()
    except (OSError, RuntimeError, ValueError):
        return None
    return str(path) if exists else None


def _encode(result):
    return json.dumps(result, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def run(group, speech_model, question_model, *, edge=False, capture=_capture):
    speech = _local_model(speech_model, directory=True)
    question = _local_model(question_model, directory=False)
    paths = {"--model": speech, "--speech-model": speech, "--question-model": question}
    result = {"ok": False, "group": group, "reports": {}, "failures": {}}
    reports, failures = result["reports"], result["failures"]
    for step in GROUPS[group]:
        if any(paths[flag] is None for flag in step.models):
            failures[step.name] = "model_path_unavailable"
            continue
        command = [sys.executable, "-B", "-m", step.module, *step.flags]
        for flag in step.models:
            command.extend((flag, paths[flag]))
        if edge and step in INTERACTION:
            command.append("--edge")
        try:
            status, payload = capture(command, step.timeout)
        except KeyboardInterrupt:
            failures[step.name] = "interrupted"
            break
        except Exception:  # noqa: BLE001 - preserve the other stages without echoing errors
            failures[step.name] = "capture_failed"
            continue
        if status != "ok":
            failures[step.name] = (
                status if status in _CAPTURE_ERRORS else "capture_failed"
            )
            continue
        if not payload.strip():
            failures[step.name] = "missing_report"
            continue
        try:
            reports[step.name] = _validate(step.name, payload)
            if len(_encode(result)) > _REPORT_BYTES - _FAILURE_RESERVE:
                del reports[step.name]
                failures[step.name] = "combined_output_limit"
        except Exception:  # noqa: BLE001 - malformed reports may contain private text or paths
            reports.pop(step.name, None)
            failures[step.name] = "invalid_report"
    result["ok"] = not failures
    return result


class _Arguments(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("invalid_arguments")


def main(argv=None):
    if not __debug__:
        print(_encode({"ok": False, "error": "assertions_disabled"}))
        return 2
    parser = _Arguments(description=__doc__)
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--speech-model", type=Path)
    parser.add_argument("--question-model", type=Path)
    parser.add_argument("--group", choices=tuple(GROUPS), default="all")
    try:
        args = parser.parse_args(argv)
        if args.group != "files" and (not args.speech_model or not args.question_model):
            raise ValueError("Model flags required")
    except ValueError:
        print(_encode({"ok": False, "error": "invalid_arguments"}))
        return 2
    try:
        result = run(args.group, args.speech_model, args.question_model, edge=args.edge)
    except KeyboardInterrupt:
        print(_encode({"ok": False, "error": "interrupted"}))
        return 130
    print(_encode(result))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
