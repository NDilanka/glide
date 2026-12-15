"""Recognize complete requests for literal, ordered bar-chart data."""

import re

COUNTS = "one two three four five six seven eight nine ten eleven twelve".split()
COUNT = "(?:" + "|".join(COUNTS) + "|[1-9][0-9]?)"
POLITE = r"(?:(?:please|first|also|(?:could|can|would) you)\s+)*"
CHART = r"(?:a\s+)?(?:(?:new|fresh)\s+)?(?:horizontal\s+)?bar\s+(?:chart|graph)"
DIRECTION = r"(?:\s+with (?:the |its )?bars (?:running|going) left(?: to |-to-)right)?"
TOPIC = re.compile(
    r"for (?:our|the|my) (?:[a-z-]+ ){0,4}(?:totals|counts|figures|values),\s*", re.I
)
MAKE = re.compile(
    POLITE
    + r"(?:(?:make|create|build|draw|generate|prepare)(?: me)?|i['’]d like|i would like)\s+"
    + CHART
    + DIRECTION,
    re.I,
)
SHOW = re.compile(
    POLITE + r"show (?:me )?(?:the )?(?:(?P<count>" + COUNT + r") )?"
    r"(?:[a-z]+ ){0,3}(?:totals|counts|values) in " + CHART + DIRECTION,
    re.I,
)
ORDER = r"in (?:this|that|the (?:given|listed)) (?:order|sequence)"
LEAD = re.compile(
    r"(?:\s+(?:of|for) (?:our|the|my) (?:[a-z-]+ ){0,4}[a-z-]+,\s*" + ORDER + r"\s*:\s*"
    r"|[.:]\s*(?:use (?:these|the)(?: (?P<count>"
    + COUNT
    + r"))? labels and (?:counts|values)\s*:\s*|set\s+)"
    r"|[,:]?\s*" + ORDER + r"\s*:\s*|\s+(?:of|for|with|showing)\s+|\s*:\s*)",
    re.I,
)
TAIL = re.compile(r",\s*" + ORDER + r"$", re.I)
QUOTE = re.compile(r""""([^"\n]+)"|“([^”\n]+)”|‘([^’\n]+)’|(?<!\w)'([^'\n]+)'(?!\w)""")
SEPARATOR = re.compile(r"\s*,\s*(?:and\s+)?|\s+and\s+", re.I)
NUMBER = r"[+-]?[0-9]{1,9}"
ROW = re.compile(
    r"(?P<label>.+?)(?:(?:\s+(?:(?:has|at|to)\s+)?|\s*[:=]\s*)(?P<value>"
    + NUMBER
    + r")|\s*\((?P<paren>"
    + NUMBER
    + r")\))",
    re.I,
)
UNSUPPORTED = re.compile(
    r"\b(?:from|using|existing|current|worksheet|workbook|spreadsheet|instead|unless|before|after|then|"
    r"not|without|or|if|maybe|send|email|publish|download|upload|archive|pin|save|print|delete|rename|"
    r"sort|reverse|export|share|attach|open|fetch|load|move|merge|filter|execute|replace|overwrite|append|"
    r"line chart|pie chart|column chart|scatter plot|vertical|stacked)\b|n['’]t\b",
    re.I,
)


def extract_chart(request):
    if not isinstance(request, str) or len(request) > 2048 or not request.isprintable():
        return None
    text = request.strip()
    if text[-1:] in (".", "!", "?"):
        text = text[:-1].rstrip()
    masked = QUOTE.sub(lambda m: "_" * len(m[0]), text)
    if UNSUPPORTED.search(masked):
        return None
    preface = TOPIC.match(text)
    pos = preface.end() if preface else 0
    start = MAKE.match(text, pos) or SHOW.match(text, pos)
    if not start:
        return None
    lead = LEAD.match(text, start.end())
    if not lead:
        return None
    suffix = TAIL.search(masked, lead.end())
    end = suffix.start() if suffix else len(text)
    cuts = list(SEPARATOR.finditer(masked, lead.end(), end))
    if len(cuts) >= 12:
        return None
    items, labels = [], set()
    offset = lead.end()
    for stop, following in [(m.start(), m.end()) for m in cuts] + [(end, end)]:
        row = ROW.fullmatch(text[offset:stop].strip())
        offset = following
        if not row:
            return None
        label = row["label"]
        quoted = QUOTE.fullmatch(label)
        if quoted:
            label = next(value for value in quoted.groups() if value is not None)
        elif not re.fullmatch(r"[\w][\w '’\-]*", label) or re.search(
            r"(?<!\w)[0-9]+(?!\w)|\b(?:has|at|to|set|chart|graph)\b", label, re.I
        ):
            return None
        value = int(row["value"] or row["paren"])
        if (
            not re.fullmatch(r"[^=+@\-\s].{0,47}", label)
            or label != label.strip()
            or label.casefold() in labels
            or abs(value) > 10**8
        ):
            return None
        labels.add(label.casefold())
        items.append([label, value])
    for match in (start, lead):
        count = match.groupdict().get("count")
        if count:
            n = int(count) if count.isdigit() else COUNTS.index(count.lower()) + 1
            if n != len(items):
                return None
    return items
