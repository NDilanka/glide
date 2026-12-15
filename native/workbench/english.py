"""Compile explicit English requests against one inspected workbench snapshot."""

import json
import re

COMMAND = re.compile(
    r'(?:please\s+)?(?:'
    r'(?:set (?:the )?(?:document )?text to|replace (?:the )?document (?:text )?with)\s+'
    r'(?P<text>"(?:[^"\\]|\\.)*")'
    r'|move\s+(?P<source>Draft|Review|Done)\s+(?:immediately\s+)?before\s+(?P<dest>Draft|Review|Done)'
    r'|scroll\s+(?:the document\s+)?(?P<direction>up|down)\s+(?P<distance>[1-9][0-9]{0,2})\s+pixels?)',
    re.IGNORECASE,
)
SEP = re.compile(r'\s*(?:;\s*(?:then\s+)?|,\s*then\s+|\s+then\s+)', re.IGNORECASE)


def compile_request(request, snapshot):
    if not isinstance(request, str) or len(request) > 1000 or not request.isprintable():
        raise ValueError("Use a short, printable request.")
    request = request.strip()
    order = snapshot["order"].copy()
    text, scroll = snapshot["text"], snapshot["scroll"]
    slots, paper = snapshot["slots"], snapshot["paper_at"]
    actions = []
    pos = count = 0
    while True:
        match = COMMAND.match(request, pos)
        if not match or count >= 4:
            raise ValueError('Use Set text to "…", Move Done before Draft, or Scroll down 100 pixels.')
        count += 1
        if match["text"] is not None:
            text = json.loads(match["text"])
            if not text.isprintable() or not 1 <= len(text) <= 500:
                raise ValueError("Supply 1–500 printable characters inside double quotes.")
            actions.extend([{"op": "click", "at": paper}, {"op": "select_all"}, {"op": "type", "text": text}])
            scroll = 0
        elif match["source"]:
            src, dst = match["source"].title(), match["dest"].title()
            if src == dst:
                raise ValueError("Choose two different task cards.")
            actions.append({"op": "drag", "from": slots[order.index(src)], "to": slots[order.index(dst)]})
            order.remove(src)
            order.insert(order.index(dst), src)
        else:
            dy = int(match["distance"]) * (-1 if match["direction"].lower() == "up" else 1)
            if abs(dy) > 800:
                raise ValueError("Scroll by 1–800 pixels.")
            scroll = max(0, min(snapshot["max_scroll"], scroll + dy))
            actions.append({"op": "scroll", "at": paper, "dy": dy})
        remaining = request[match.end():]
        if remaining.strip() in ("", "."):
            break
        separator = SEP.match(request, match.end())
        if not separator:
            raise ValueError("Separate complete commands with 'then' or a semicolon.")
        pos = separator.end()
    return {"actions": actions, "expect": {"text": text, "order": order, "scroll": scroll}}
