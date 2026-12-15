"""Independently reconstruct the scheduled queue layouts and audit the JSON receipts."""

import json
import sys
from pathlib import Path

STAGES = ["initial_ready", "occluded", "loading_dialog", "reordered_waiting", "recovered_ready"]
N = 32


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def layout(seed):
    # Replay only the layout generator. Never ask the detector where the target was.
    def draw(limit):
        nonlocal seed
        seed = (1664525 * seed + 1013904223) % (2**32)
        return (seed >> 16) % limit

    slots = list(range(6))
    for i in range(5, 0, -1):
        j = draw(i + 1)
        slots[i], slots[j] = slots[j], slots[i]
        draw(i + 1)  # palette swap
    centers = [(189 + draw(21), 62 + 25 * y) for y in slots[:4]]
    item = draw(4)
    moved = (item - 1 - draw(3)) % 4
    return item, centers[item], centers[moved]


def audit_trial(t, policy, seed):
    item, initial, final = layout(seed)
    require((t["policy"], t["seed"]) == (policy, seed), "unmatched seed or policy")
    require(t["requested_download"] == item, "wrong requested item")
    require(t["passed"] and t["exact_fixture_state"] and not t["errors"], "fixture failure")
    require(t["late_answer_cancelled"] and t["unintended_clicks"] == 0, "late or stray click")
    require(t["clicks"] == [{"x": final[0], "y": final[1], "stage": STAGES[-1], "saved_download": item}],
            "wrong action count, stage or coordinate")
    require(t["readback"] == {
        "downloads/existing.bin": [42] * 8,
        f"downloads/file-{item}.bin": list(seed.to_bytes(4, "little") + item.to_bytes(4, "little")),
    }, "wrong file set, destination or payload")
    require([t[k] for k in ("captures_submitted", "captures_enqueued", "duplicate_captures_coalesced",
                            "queued_captures_replaced", "commit_recaptures")] == [7, 6, 1, 1, 1],
            "unexpected capture counts")
    require(len(t["dispatched"]) == len(t["receipts"]) == 5 and not t["missed_transitions"],
            "incomplete schedule")
    total = 0
    for i, (region, receipt) in enumerate(zip(t["dispatched"], t["receipts"])):
        x, y, w, h = [region[k] for k in ("x", "y", "width", "height")]
        require(0 <= x <= 24 and 90 <= x+w <= 544 and 0 <= y <= 20 and 36 <= y+h <= 320,
                "missing visual instruction or invalid region")
        full = policy == "full" or i in (0, 2, 3)
        require(((x, y, w, h) == (0, 0, 544, 320)) == full, "unexpected view")
        require(receipt["width"] == w and receipt["height"] == h and receipt["rgb_bytes"] == w*h*3,
                "payload mismatch")
        require(receipt["saw_request_swatch"] and receipt["stage"] == STAGES[i]
                and receipt["revision"] == [0, 2, 3, 4, 5][i] and receipt["frame_id"] == i+1,
                "incorrect transition or context")
        target = {0: initial, 4: final}.get(i)
        expected = [target[0] - x, target[1] - y] if target else None
        require(receipt["local_click"] == expected, "incorrect crop transform or abstention")
        total += w*h*3
    require(t["rgb_bytes"] == total and t["verified_outcome_ns"] == t["elapsed_ns"] > 0,
            "invalid timing or byte total")
    return total, t["elapsed_ns"]


def audit(report):
    require(report["matched_trials"] == N and len(report["trials"]) == 2*N, "wrong trial count")
    groups = {"full": [], "changes": []}
    for i, trial in enumerate(report["trials"]):
        policy = "changes" if (i // 2 + i) % 2 else "full"
        seed = 0xC38C5301 + (i // 2) * 92491
        try:
            groups[policy].append(audit_trial(trial, policy, seed))
        except ValueError as error:
            raise ValueError(f"{policy} seed {seed} failed. {error}") from error
    sizes = {}
    for policy, values in groups.items():
        sizes[policy] = sum(size for size, _ in values)
        times = sorted(ns for _, ns in values)
        median, tail = times[15], times[30]  # nearest ranks for 32 samples
        summary = next(s for s in report["summary"] if s["policy"] == policy)
        require(summary["verified"] == N and summary["rgb_bytes"] == sizes[policy]
                and summary["verified_outcome_ns"] == {"p50": median, "p95": tail, "sample_count": N}
                and summary["failures"] == summary["unintended_clicks"] == summary["missed_transitions"] == 0,
                "inconsistent summary")
        print(f"{policy:7} {N} verified, {sizes[policy]:,} bytes, p50 {median/1e6:.3f} ms, p95 {tail/1e6:.3f} ms")
    faster = sum(c[1] < f[1] for c, f in zip(groups["changes"], groups["full"]))
    print(f"RGB reduction {1 - sizes['changes']/sizes['full']:.2%}. Crops faster in {faster}/{N} pairs.")


if __name__ == "__main__":
    audit(json.loads(Path(sys.argv[1]).read_text()))
