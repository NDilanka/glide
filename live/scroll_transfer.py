"""Run frozen viewport-transfer cases against the real offline dossier app."""

import argparse
import json
import random
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

from playwright.sync_api import sync_playwright

from .agent import act, open_app

FIXTURE = Path(__file__).with_name("long_directory.html")
DECOYS = (
    "Acacia", "Beech", "Cacao", "Dogwood", "Elder", "Fig", "Guava", "Holly",
    "Iroko", "Jujube", "Kapok", "Lime", "Myrtle", "Nutmeg", "Olive", "Pear",
    "Quince", "Redwood", "Sandalwood", "Teak", "Umbrella", "Viburnum", "Wattle",
    "Ximenia", "Yarrow", "Zelkova",
)


@dataclass(frozen=True)
class Case:
    name: str
    seed: int
    request: str
    # Each override specifies the zero-based position, stored identity, and label.
    rows: tuple[tuple[int, str, str], ...]
    expected: str | None = None


CASES = (
    Case(
        "near", 17, "Review record Dahlia",
        ((5, "Dahlia", "Review record Dahlia"),), "Dahlia",
    ),
    Case(
        "deep", 73, "Open dossier Tamarind",
        ((22, "Tamarind", "Open dossier Tamarind"),), "Tamarind",
    ),
    Case(
        "relocated", 113, "Open dossier Tamarind",
        ((7, "Tamarind", "Open dossier Tamarind"),), "Tamarind",
    ),
    Case(
        "similar labels", 151, "Open dossier Marsh East",
        (
            (11, "Marsh West", "Open dossier Marsh West"),
            (12, "Marsh East", "Open dossier Marsh East"),
        ),
        "Marsh East",
    ),
    Case(
        "same-view duplicate", 199, "Open dossier Meridian",
        (
            (5, "Meridian desk", "Open dossier Meridian"),
            (6, "Meridian annex", "Open dossier Meridian"),
        ),
    ),
    Case(
        "separated duplicate", 229, "Open dossier Indigo",
        (
            (6, "Indigo north", "Open dossier Indigo"),
            (19, "Indigo south", "Open dossier Indigo"),
        ),
    ),
    Case("absent", 257, "Open dossier Nightjar", ()),
)


class AbstainingPlanner:
    """Allow deterministic navigation while refusing every model decision."""

    def send(self, _request):
        pass

    def poll(self):
        return "Stop"


def variant(case, directory):
    names = list(DECOYS)
    random.Random(case.seed).shuffle(names)
    labels = {}
    for position, identity, label in case.rows:
        names[position] = identity
        labels[identity] = label
    source = FIXTURE.read_text(encoding="utf8")
    before, declaration = source.split("  const names = [", 1)
    _, rest = declaration.split("  const list =", 1)
    source = (
        f"{before}  const names = {json.dumps(names)};\n"
        f"  const labels = {json.dumps(labels)};\n  const list ={rest}"
    )
    original = "button.textContent = `Open dossier ${name}`;"
    if source.count(original) != 1:
        raise ValueError("The dossier fixture's label assignment changed")
    source = source.replace(
        original, "button.textContent = labels[name] ?? `Open dossier ${name}`;"
    )
    path = directory / f"{case.seed}.html"
    path.write_text(source, encoding="utf8")
    return path


def run_case(browser, case, path):
    page = open_app(browser, path, seed=case.seed)
    try:
        matches = page.get_by_role("button", name=case.request, exact=True)
        target_centers = matches.evaluate_all(
            "nodes => nodes.map(node => { const r = node.getBoundingClientRect();"
            "return r.top + r.height / 2; })"
        )
        height = page.evaluate("window.innerHeight")
        matched_rows = sum(label == case.request for _, _, label in case.rows)
        if len(target_centers) != matched_rows or any(y < height for y in target_centers):
            raise AssertionError("Fixture targets must all start below the viewport")

        expected_text = f"{case.expected} dossier opened" if case.expected else ""
        report = act(
            page,
            AbstainingPlanner(),
            case.request,
            lambda state: bool(expected_text and expected_text in state["view"]),
            threading.Event(),
            lambda *_: True,
        )
        journal = page.evaluate("JSON.parse(localStorage.getItem('opened') || '[]')")
        disabled = page.locator("ol button:disabled").all_text_contents()
        expected_journal = [case.expected] if case.expected else []
        expected_disabled = [expected_text] if case.expected else []
        passed = journal == expected_journal and disabled == expected_disabled
        if case.expected:
            passed &= (
                report["reason"] == "observed"
                and report["actions"][-1:] == [case.request]
                and bool(report["actions"][:-1])
                and all(name == "Scroll down" for name in report["actions"][:-1])
                and report["model_decisions"] == 0
            )
        return {
            "case": case.name,
            "seed": case.seed,
            "start_y": target_centers,
            "expected": expected_journal,
            "opened": journal,
            "disabled": disabled,
            **report,
            "passed": passed,
        }
    finally:
        page.context.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--edge", action="store_true", help="Run in installed Microsoft Edge"
    )
    args = parser.parse_args()
    passed = 0
    with tempfile.TemporaryDirectory() as directory, sync_playwright() as pw:
        browser = pw.chromium.launch(
            channel="msedge" if args.edge else None, args=["--disable-gpu"]
        )
        for case in CASES:
            try:
                row = run_case(browser, case, variant(case, Path(directory)))
            except Exception as exc:  # noqa: BLE001 - Continue through the frozen cases.
                row = {
                    "case": case.name,
                    "seed": case.seed,
                    "error": f"{type(exc).__name__}: {exc}",
                    "passed": False,
                }
            passed += row["passed"]
            print(json.dumps(row), flush=True)
    print(f"{passed}/{len(CASES)} checks passed.")
    return 0 if passed == len(CASES) else 1


if __name__ == "__main__":
    raise SystemExit(main())
