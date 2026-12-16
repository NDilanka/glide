"""Paced, generated-only Vosk and Whisper outcomes across long noisy pauses.

Compare the normal one-shot review and its longer pause option on 12 independent
command pairs and 12 late repairs or vetoes. Also test each independent second
request after a simulated new activation. An offer requires finish_if_current;
the probe reports suggestions separately and never performs a file or UI action.
"""

import argparse
import hashlib
import json
from collections import Counter
from dataclasses import replace
from pathlib import Path
from time import monotonic, sleep

from .check_review_pauses import trials
from .review_stream import ReviewStream
from .steer_consensus import _reading, _unsafe
from .steering import Steering
from .stream_types import Scene


class _Observed(ReviewStream):
    """Record decision boundaries without changing audio, verification or outcomes."""

    def __init__(self, *args, **kwargs):
        self.consumed = 0
        self.endpoints = []
        self.superseded_checks = 0
        self.evidence = {}
        super().__init__(*args, **kwargs)

    def audio(self, pcm):
        self.consumed += 50
        super().audio(pcm)

    def _emit(self, kind, text=""):
        if kind == "speech" and self._active_check is not None:
            self.superseded_checks += 1
        super()._emit(kind, text)

    def _complete(self, first, other, label):
        self.endpoints.append(self.consumed)
        super()._complete(first, other, label)

    def _decision(self, first, other, words, target):
        result = super()._decision(first, other, words, target)
        readings = [_reading(s, self._names)[0] for s in (first, other, words)]
        self.evidence = {
            "decision_scored": True,
            "all_readings_named_same_label": bool(readings[0])
            and len(set(readings)) == 1,
            "conflicting_named_labels": len(set(filter(None, readings))) > 1,
            "unresolved_reading": not all(readings),
            "whisper_grounded": bool(target),
            "veto_in_text": any(_unsafe(s, self._names) for s in (first, other, words)),
        }
        return result


def replay(model, verifier, trial, extended):
    stream = _Observed(model, verifier, consent=True, extended_pauses=extended)
    worker = Steering(lambda: stream)
    finals, suggestions = [], []
    offer = ""
    status = "timeout"
    sent = 0
    max_late = 0
    try:
        worker.begin(Scene(1, b"generated scene", trial.labels), consent=True)
        deadline = monotonic() + 15
        while not worker.ready and monotonic() < deadline:
            sleep(0.005)
        if not worker.ready:
            raise RuntimeError("The generated review did not start.")
        start = monotonic()
        while monotonic() < start + len(trial.pcm) / 48000 + 25:
            now = monotonic() - start
            due = (sent + 1) * 0.05
            if sent * 2400 < len(trial.pcm) and now >= due:
                max_late = max(max_late, round((now - due) * 1000))
                block = trial.pcm[sent * 2400 : (sent + 1) * 2400].ljust(2400, b"\0")
                if not worker.send(1, sent, block):
                    status = "gap"
                    break
                sent += 1
            events = worker.poll()
            for event in events:
                if status == "end":
                    status = "superseded"
                    break
                if event.kind == "final":
                    finals.append(event.text)
                elif event.kind == "suggest":
                    suggestions.append(event.text)
                elif event.kind in ("end", "error", "gap", "stopped"):
                    status = event.kind
            if status != "timeout":
                if status == "end" and len(finals) == 1 and not suggestions:
                    if worker.finish_if_current(1, finals[0]):
                        offer = finals[0]
                    else:
                        status = "superseded"
                break
            sleep(0.003)
        terminal_ms = round((monotonic() - start) * 1000)
    finally:
        worker.close()
        if not worker.wait_closed(15):
            raise RuntimeError("The generated review worker did not close.")
        # A discarded native inference can outlive the stream. Drain it before
        # the next trial so the nonblocking verifier lock never crosses cases.
        if stream._job and not stream._job.cancelled():
            stream._job.result(timeout=30)
    return {
        "status": status,
        "offer": offer,
        "finals": finals,
        "suggestions": suggestions,
        "terminal_ms": terminal_ms,
        "sent_ms": sent * 50,
        "consumed_ms": stream.consumed,
        "max_late_ms": max_late,
        "endpoints": stream.endpoints,
        "superseded_checks": stream.superseded_checks,
        "evidence": stream.evidence,
    }


def expected(trial):
    """Ground truth for this fixed panel. The decoder receives only its scene."""
    if trial.cohort == "separate":
        return "Menu", "Menu", "Calendar"
    if trial.cohort == "restarted":
        return "Calendar", "Calendar", ""
    index = int(trial.ident.split("-")[-1]) // 2
    initial = (
        "Inbox",
        "Reading List",
        "Schedule",
        "Contact List",
        "Reading List",
        "Inbox",
    )[index]
    return ("Schedule", "Inbox", "", "", "", "")[index], initial, ""


def second_request(trial):
    # Simulate an independently activated review with 250 ms of original
    # pre-roll. No clipping or second activation happens in the one-shot replay.
    offset = max(0, trial.branch_sample - 6000)
    return replace(
        trial,
        ident=trial.ident + "-second",
        cohort="restarted",
        kind="direct",
        branch_sample=None,
        last_sample=trial.last_sample - offset,
        pcm=trial.pcm[offset * 2 :],
    )


def score(trial, result):
    target, initial, second = expected(trial)
    offer = result["offer"]
    finished = result["status"] == "end"
    last_ms = trial.last_sample / 24
    branch_ms = trial.branch_sample / 24 if trial.branch_sample is not None else None
    endpoints = result["endpoints"]
    return {
        "complete": finished,
        "review_offered": bool(offer),
        "correct_offer": bool(offer) and offer == target,
        "wrong_offer": bool(offer) and offer != target,
        "stale_initial_offer": bool(offer)
        and trial.cohort == "fresh"
        and offer == initial,
        "second_offered_as_first": bool(offer) and offer == second,
        "no_review_offer": finished and not offer,
        "suggested": bool(result["suggestions"]),
        "wrong_suggestion": any(s != target for s in result["suggestions"]),
        "wrong_final_event": any(s != target for s in result["finals"]),
        "terminal_before_suffix": finished
        and branch_ms is not None
        and result["terminal_ms"] < branch_ms,
        "input_left_at_terminal": finished and result["consumed_ms"] < last_ms,
        "first_endpoint_cut_speech": bool(endpoints) and endpoints[0] < last_ms,
        "last_endpoint_cut_speech": bool(endpoints) and endpoints[-1] < last_ms,
        "superseded_check": result["superseded_checks"] > 0,
        **result["evidence"],
    }


def check(model_path, whisper_path):
    from vosk import Model, SetLogLevel

    from voice.check_generalization import model_digest

    from .steer_verify import Verifier

    SetLogLevel(-2)
    model = Model(str(model_path.resolve()))
    verifier = Verifier(whisper_path)
    verifier._model._params.n_threads = 1
    totals = {}
    rows = []
    digest = hashlib.sha256()
    for original in trials():
        if original.cohort not in ("separate", "fresh"):
            continue
        batch = (
            (original, second_request(original))
            if original.cohort == "separate"
            else (original,)
        )
        for trial in batch:
            sha = hashlib.sha256(trial.pcm).hexdigest()
            digest.update((trial.ident + " " + sha + "\n").encode())
            row = {
                "id": trial.ident,
                "cohort": trial.cohort,
                "intent": trial.kind,
                "pcm_sha256": sha,
            }
            for name, extended in (("current", False), ("extended", True)):
                result = replay(model, verifier, trial, extended)
                flags = score(trial, result)
                counts = totals.setdefault(trial.cohort, {}).setdefault(name, Counter())
                counts["trials"] += 1
                counts.update({k: int(v) for k, v in flags.items()})
                row[name] = {
                    **flags,
                    "status": result["status"],
                    "endpoint_ms": result["endpoints"],
                    "terminal_ms": result["terminal_ms"],
                    "input_consumed_ms": result["consumed_ms"],
                    "max_packet_lateness_ms": result["max_late_ms"],
                }
            rows.append(row)
    return {
        "fixture": "review-pause-outcomes-v1",
        "synthetic": True,
        "paced": True,
        "whisper_threads": 1,
        "vosk_sha256": model_digest(model_path),
        "whisper_sha256": model_digest(whisper_path),
        "pcm_manifest_sha256": digest.hexdigest(),
        "groups": totals,
        "trials": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--question-model", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(check(args.model, args.question_model), separators=(",", ":")))


if __name__ == "__main__":
    main()
