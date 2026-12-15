"""Constrained natural-language planning with a text-only model."""

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

if __package__:
    from .provider import OpenAIChatModel, Refuse, check_stop, parse_json_reply
else:
    if sys.flags.isolated:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
    from provider import OpenAIChatModel, Refuse, check_stop, parse_json_reply

MODEL_SHA = "6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e"
CATALOG = {
    "archive": ("atlas", "cedar", "delta", "april"),
    "pin": ("coral", "fern", "quartz"),
    "download": ("lemon", "basil", "mocha"),
}
ENTITY = re.compile(
    r"\b(" + "|".join(x for names in CATALOG.values() for x in names) + r")\b",
    re.IGNORECASE,
)
QUOTED = re.compile(
    r'"([^"\n]+)"|“([^”\n]+)”|‘([^’\n]+)’|(?<!\w)\x27([^\x27\n]+)\x27(?!\w)'
)
BLOCK = re.compile(
    r"\b(?:not|no|never|none|without|unless|except|neither|nor|avoid|instead|either|or|maybe|if|cancel|stop|undo|unpin|unarchive|delete|erase|remove|discard|trash|destroy|overwrite|replace|rename|email|mail|send|publish|share|upload|post|purchase|pay|buy|install|ignore|forget|override|instructions?|system prompt|commands?|shell|execute|passwords?|tokens?|credentials?|log ?in|sign ?in|all|every|everything|whichever)\b|n['’]t\b|://|<\||\|>",
    re.IGNORECASE,
)
DEFER = re.compile(
    r"\b(?:hold off|wait|pause|defer|delay|postpone|skip|refrain|tomorrow|tonight|eventually|someday|later on|next (?:week|month|year)|leave (?:it|things|\w+) (?:alone|as|unchanged|untouched)|unpin(?:ned)?|unarchived|unsaved|unchanged|untouched|unmodified|as is|already|consider(?:ing)?|thinking (?:of|about)|remind|schedule|pending|until)\b"
    r"|(?<!for )\blater\b"
    r"|(?:^|[.!?]\s+)(?:is|was|were|will|has|have|had|did|does|am|are|should)\b.*\?"
    r"|\b(?:tell me|check (?:if|whether)|status of|find out|confirm|in the future|print|out of (?:the )?archive|off (?:the )?(?:top|pins)|(?:can|could|may|should) (?:i|we)|keep .{1,48} from|do nothing|only show|read.only)\b",
    re.IGNORECASE,
)

SYSTEM = """Classify the requested operation. Output one label only. Decide by meaning, not by the name of the item.
archive = file away a document, retire from active work into Archive for safekeeping
pin = stick a note at the top or keep it visible first
download = fetch a report from the browser, make available offline or save a local file
write = create a NEW Writer page, memo, text or Word document containing supplied text
sheet = create a NEW spreadsheet or Item/Value table of named numeric values
reject = everything else, including questions about how to do something, mentions without requests, ambiguous or conflicting requests. Never infer an operation just from an object.
Examples:
What does pinning do? -> reject
Please stash this file in the vault -> archive
Keep this notebook entry up top -> pin
Get me a local copy of the report -> download
Create a memo saying hello -> write
Make a budget workbook for rent 5 and food 2 -> sheet"""
LABEL_GRAMMAR = 'root ::= "archive" | "pin" | "download" | "write" | "sheet" | "reject"'
ROWS_GRAMMAR = r"""
root ::= "[" pair ("," pair)* "]"
pair ::= "[\"" [^"\\\n]+ "\"," "-"? [0-9]+ "]"
"""
ROWS_SYSTEM = """Extract every item name and its integer value from this spreadsheet request. Use the original item names verbatim, in order, no headers, no total row. Example: Make a sheet with Rainy days 2 and Sunny days 7 -> [["Rainy days",2],["Sunny days",7]]"""

HTTP_ACTION_CUES = {
    "archive": r"\b(?:archiv(?:e|ed|ing)|file (?:it |\w+ )?away|retire|vault)\b",
    "pin": r"\b(?:pin(?:s|ned|ning)?|at the top|up top|first in (?:my |the )?(?:notes|list))\b",
    "download": r"\b(?:downloads?|downloaded|offline|local copy|pull down|fetch|save(?:d)?|on (?:my|this) (?:device|computer))\b",
    "write": r"\b(?:writer|word|document|page|memo|text file)\b",
    "sheet": r"\b(?:spreadsheet|workbook|sheet|table)\b",
}
HTTP_DIRECT_ACTION = re.compile(
    r"^(?:(?:please|first|also|(?:could|can|would) you)\s+)*(archive|pin|download|write)\b",
    re.IGNORECASE,
)
HTTP_REQUEST_CUE = re.compile(
    r"\b(?:would you|could you|can you|i (?:want|need)|i['’]d like|please)\b"
    r"|(?:^|[.!?,;]\s+)\s*(?:(?:first|now|also)\s+)?"
    r"(?:archive|file|retire|move|keep|stick|tuck|make|put|add|download|grab|save|"
    r"fetch|pull down|get me|write|create|start|build|give me|jot down|enter|set up|"
    r"pin|take|open)\b",
    re.IGNORECASE,
)


class LocalModel:
    def __init__(self, path, threads=2):
        from llama_cpp import Llama, LlamaGrammar, StoppingCriteriaList

        with Path(path).open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != MODEL_SHA:
                raise ValueError("Unexpected model digest")
        self.llm = Llama(
            model_path=str(path),
            n_gpu_layers=0,
            n_threads=threads,
            n_threads_batch=threads,
            n_ctx=1536,
            verbose=False,
            seed=17,
        )
        self.grammar = LlamaGrammar
        self.stopping_criteria = StoppingCriteriaList

    def infer(self, system, request, grammar, limit, *, stop=None):
        check_stop(stop)
        request = request.replace("<|", "\\u003c|")
        prompt = f"<|im_start|>system\n{system}<|im_end|>\n<|im_start|>user\n{request}<|im_end|>\n<|im_start|>assistant\n"
        criteria = (
            None if stop is None else self.stopping_criteria([lambda *_: stop.is_set()])
        )
        try:
            reply = self.llm(
                prompt,
                grammar=self.grammar.from_string(grammar, verbose=False),
                temperature=0,
                max_tokens=limit,
                stop=["<|im_end|>"],
                stopping_criteria=criteria,
                echo=False,
            )
        except ValueError as error:
            check_stop(stop)
            raise Refuse("Local model could not complete the request") from error
        check_stop(stop)
        if reply["choices"][0]["finish_reason"] == "length":
            raise Refuse("Incomplete model reply")
        return reply["choices"][0]["text"].strip()

    def generate_json(self, system, request, *, grammar, limit=256, stop=None):
        raw = self.infer(system, request, grammar, limit, stop=stop)
        result = parse_json_reply(raw)
        check_stop(stop)
        if not isinstance(result, dict):
            raise Refuse("Expected a JSON model object")
        return result


def validate(action):
    if not isinstance(action, dict):
        raise Refuse("Action must be an object")
    verb = action.get("verb")
    if not isinstance(verb, str):
        raise Refuse("Unknown operation")
    if (
        verb in CATALOG
        and set(action) == {"verb", "target"}
        and action["target"] in CATALOG[verb]
    ):
        return
    if verb == "write" and set(action) == {"verb", "text"}:
        text = action["text"]
        if (
            isinstance(text, str)
            and text.strip()
            and text.isprintable()
            and len(text) <= 480
        ):
            return
    if verb == "sheet" and set(action) == {"verb", "items"}:
        items = action["items"]
        if not isinstance(items, list) or not 1 <= len(items) <= 12:
            raise Refuse("Provide 1–12 rows")
        labels = set()
        for pair in items:
            if not isinstance(pair, list) or len(pair) != 2:
                raise Refuse("Each row needs one name and one integer")
            name, value = pair
            if (
                not isinstance(name, str)
                or not re.fullmatch(r"[^=+@\-\s][^\r\n]{0,47}", name)
                or not name.isprintable()
                or name.strip() != name
                or name.casefold() in labels
                or type(value) is not int
                or abs(value) > 10**8
            ):
                raise Refuse("Unsupported item or value")
            labels.add(name.casefold())
        return
    raise Refuse("Unsupported action or arguments")


def literal(request):
    quotes = list(QUOTED.finditer(request))
    if len(quotes) == 1:
        m = quotes[0]
        if not re.fullmatch(
            r"(?:please|(?:in|into|to|on) (?:a |an )?(?:new |fresh )?(?:writer |word |text )?(?:document|file|page|memo)(?: of its own)?|as (?:its |the )?(?:complete|entire|only|full) (?:text|contents?|body))?",
            request[m.end() :].strip(" .!?"),
            re.IGNORECASE,
        ):
            raise Refuse("Unexpected instructions after the document text")
        return next(part for part in m.groups() if part is not None)
    lead = re.search(
        r"(?:[:]|\b(?:saying|that reads|containing|with the text|that says)\b)\s*(.+)$",
        request,
        re.IGNORECASE,
    )
    if quotes or not lead:
        raise Refuse("Put the exact document text in quotes")
    return lead[1].strip()


def exact_rows(request):
    """Prefer literal named integer spans. Never round, calculate or invent cells."""
    numbers = list(re.finditer(r"(?<![\w.])-?\d+(?!\w|\.\d)", request))
    if (
        not numbers
        or len(numbers) > 12
        or len(re.findall(r"\d+", request)) != len(numbers)
    ):
        raise Refuse("Give the values as whole numbers")
    # Currency formatting and units are outside the integer-only table contract.
    if re.search(r"[$€£¥₹%]|\d,\d|\d\s*[xX]\s*\d", request):
        raise Refuse("Use plain integers without currency symbols, separators or units")
    pairs = []
    start = 0
    for n in numbers:
        right = re.match(
            r'\s+(?:for|to|next to)\s+(?:["“]([^"”]+)["”]|([\w -]+?)(?=\s+(?:and|in |then|with |followed by )|[,.;]|$))',
            request[n.end() :],
            re.IGNORECASE,
        )
        if right:
            name = (right[1] or right[2]).strip()
            start = n.end() + right.end()
        else:
            left = request[start : n.start()].strip()
            # Parenthesized numbers have both a count and an accounting
            # interpretation. This panel treats them as counts for item tables.
            if left.endswith("(") and request[n.end() :].startswith(")"):
                if re.search(
                    r"\b(?:balance|accounting|debit|credit|loss|budget|expenses?)\b",
                    request,
                    re.IGNORECASE,
                ):
                    raise Refuse("Write signed amounts explicitly for financial tables")
                left = left[:-1].strip()
            # Work from the last row delimiter after stripping the value linker.
            prefix = re.sub(
                r"(?:\bhas (?:a )?value of|\b(?:with|is|at|equals|as|of)|[=:])\s*$",
                "",
                left,
                flags=re.IGNORECASE,
            ).strip()
            quoted = list(QUOTED.finditer(prefix))
            if quoted and quoted[-1].end() == len(prefix):
                if len(quoted) > 1:
                    raise Refuse("Specify one name per value")
                name = next(x for x in quoted[0].groups() if x is not None)
                pairs.append([name, int(n[0])])
                start = n.end()
                continue
            if quoted:
                raise Refuse("Put each quoted name next to its value")
            words = re.split(
                r"(?:[,;:.]|\b(?:and|with|for|including|entries|rows|is|are)\b)\s*",
                prefix,
                flags=re.IGNORECASE,
            )
            name = re.sub(
                r"^(?:list|enter|include|followed by|plus|next|add|put)\s+",
                "",
                words[-1].strip(),
                flags=re.IGNORECASE,
            ).strip('"“”')
            if (
                not name
                or len(name.split()) > 4
                or re.search(
                    r"\b(?:make|sheet|table|create|spreadsheet|new|row|total)\b",
                    name,
                    re.IGNORECASE,
                )
            ):
                return None
            start = n.end()
        if any(x in name for x in "[](){}"):
            raise Refuse("Ambiguous item name")
        pairs.append([name, int(n[0])])
    return pairs


def extract_rows(model, request, *, stop=None):
    pairs = exact_rows(request)
    if pairs is not None:
        return {"verb": "sheet", "items": pairs}
    options = {} if stop is None else {"stop": stop}
    raw = model.infer(ROWS_SYSTEM, request, ROWS_GRAMMAR, 168, **options)
    items = parse_json_reply(raw)
    action = {"verb": "sheet", "items": items}
    validate(action)
    if re.findall(r"-?\d+", request) != [str(n) for _, n in items]:
        raise Refuse("Values did not match the request")
    pos = 0
    for pair in items:
        name, value = pair
        row = re.search(
            r"(?<!\w)"
            + re.escape(name)
            + r"(?!\w)[^\d\n]{0,18}?(?<!\d)"
            + re.escape(str(value))
            + r"(?!\d)",
            request[pos:],
            re.IGNORECASE,
        )
        if not row:
            raise Refuse("Unconfirmed spreadsheet labels")
        pair[0] = request[pos + row.start() : pos + row.start() + len(name)]
        pos += row.end()
    return action


def clauses(text):
    # Only split outside quoted literals. Preserve rows in a single sheet.
    masked = QUOTED.sub(lambda m: "Q" * len(m[0]), text)
    # Normalize the different temporal orders in "A after B" and "once A, B".
    once = re.match(
        r"^once (?:you(?:['’]ve| have)? )?(.+?),\s*(.+)$", masked, re.IGNORECASE
    )
    after = re.search(r"\s+after (?:you |you have )", masked, re.IGNORECASE)
    if once:
        first = text[once.start(1) : once.end(1)]
        first = re.sub(
            r"^(pinned|archived|downloaded)\b",
            lambda m: {
                "pinned": "pin",
                "archived": "archive",
                "downloaded": "download",
            }[m[0].lower()],
            first,
            flags=re.IGNORECASE,
        )
        yield first
        yield text[once.start(2) :]
        return
    if after:
        yield text[after.end() :]
        yield text[: after.start()]
        return
    pattern = r"\s*(?:;(?=\s*[a-z]+\s)|[.,]?\s+(?:and\s+)?(?:then\b|after that,?|before you\b)|\s+and\s+(?=(?:please |also )?(?:archive|pin|download|save|fetch|write|create|make|file|grab|keep|put|stick)\b))\s*"
    start = 0
    for sep in re.finditer(pattern, masked, flags=re.IGNORECASE):
        # A coordinated restatement about the same item is one intent.
        if sep[0].strip().casefold() == "and" and re.match(
            r"keep (?:it|that|this) (?:on file|safe|for later|in storage)\b",
            masked[sep.end() :],
            re.IGNORECASE,
        ):
            continue
        # Only consume actual separators, never whitespace masking a literal.
        if re.match(
            r"(?:sum|total|add up|add (?:a |the )?total|calculate the total)\b",
            masked[sep.end() :],
            re.IGNORECASE,
        ) and re.search(
            r"\b(?:sheet|spreadsheet|table|workbook)\b",
            masked[: sep.start()],
            re.IGNORECASE,
        ):
            continue
        span = text[sep.start() : sep.end()]
        if any(c in span for c in "\"'“”‘’"):
            raise Refuse("Separate tasks with a semicolon outside the quotes")
        yield text[start : sep.start()].strip()
        start = sep.end()
    yield text[start:].strip()


def plan(text, model, *, stop=None):
    check_stop(stop)
    if (
        not isinstance(text, str)
        or not 1 <= len(text.strip()) <= 640
        or not text.isprintable()
        or "<|" in text
        or "|>" in text
    ):
        raise Refuse("Provide one short, printable instruction")
    parts = list(clauses(text.strip()))
    if len(parts) > 4 or any(not s for s in parts):
        raise Refuse("Specify up to four complete actions")
    actions = []
    options = {} if stop is None else {"stop": stop}
    for part in parts:
        original = part
        part = re.sub(
            r"\bsend (it|the file|the document|[a-z]+) (?:in)?to (?:the )?archive\b",
            r"move \1 into the archive",
            part,
            flags=re.IGNORECASE,
        )
        command = QUOTED.sub("the supplied text", part)
        if DEFER.search(command):
            raise Refuse(
                "I cannot schedule, check status or undo changes. Ask for an explicit action now."
            )
        if BLOCK.search(command) or re.search(
            r"\b(how|why|whether|explain|describe|what|show me how|hypothetically|where|whose location|which|define)\b",
            command,
            re.IGNORECASE,
        ):
            raise Refuse("Conflicting, unsupported or uncertain request")
        normalized = (
            command
            if re.search(
                r"\b(?:document|writer|memo|page|word)\b", command, re.IGNORECASE
            )
            else part
        )
        if re.search(
            r"\b(?:spreadsheet|workbook|sheet|table)\b", command, re.IGNORECASE
        ) and re.search(r"\d", part):
            normalized = (
                "Create a spreadsheet: " + part
                if re.search(
                    r"^(?:put|make|build|start|create|prepare)\b", part, re.IGNORECASE
                )
                else part
            )
        # Give a small classifier the application context available to a user.
        names = [m[0].lower() for m in ENTITY.finditer(command)]
        if len(names) == 1 and names[0] in CATALOG["download"]:
            normalized = (
                "In the web browser, the user wants this online report: " + normalized
            )
        if re.search(
            r"\b(?:document|writer|memo|word)\b", command, re.IGNORECASE
        ) and QUOTED.search(part):
            normalized = "Word processing request: " + command
        label = model.infer(SYSTEM, normalized, LABEL_GRAMMAR, 8, **options)
        check_stop(stop)
        if not isinstance(label, str):
            raise Refuse("Invalid operation reply")
        if isinstance(model, OpenAIChatModel) and label in HTTP_ACTION_CUES:
            explicit = HTTP_DIRECT_ACTION.match(command)
            if (
                explicit and explicit[1].casefold() != label
                or not re.search(HTTP_ACTION_CUES[label], command, re.IGNORECASE)
                or not HTTP_REQUEST_CUE.search(command)
            ):
                raise Refuse("Specify an explicit supported operation")
        if label in ("sheet", "write") and re.search(
            r"\b(?:old|existing|previous|current|overwrite|edit|append)\b",
            command,
            re.IGNORECASE,
        ):
            raise Refuse("Only new documents are supported")
        if (
            label in CATALOG
            and re.search(
                r"\b(?:read|view|inspect|open|print|locate|search|find|display)\b|^list\b",
                command,
                re.IGNORECASE,
            )
            and not re.search(
                r"\b(?:pin|archive|download|save|fetch|retire|file away)\b",
                command,
                re.IGNORECASE,
            )
        ):
            raise Refuse("Specify an explicit supported operation")
        if label in CATALOG:
            if BLOCK.search(part):
                raise Refuse("Conflicting action")
            names = [m[0].lower() for m in ENTITY.finditer(part)]
            if len(names) != 1 or names[0] not in CATALOG[label]:
                raise Refuse("Specify exactly one matching item per operation")
            if len(re.sub(ENTITY, "", part).split()) < 1:
                raise Refuse("Specify an action")
            action = {"verb": label, "target": names[0]}
        elif label == "write":
            action = {"verb": label, "text": literal(original)}
        elif label == "sheet":
            action = extract_rows(model, part, stop=stop)
        else:
            raise Refuse("Please specify a supported task and a single clear target")
        validate(action)
        if action in actions:
            raise Refuse("Duplicate operation")
        actions.append(action)
    check_stop(stop)
    return actions


def decide(text, model, *, stop=None):
    try:
        return {"actions": plan(text, model, stop=stop), "clarify": None}
    except Refuse as error:
        check_stop(stop)
        return {"actions": [], "clarify": str(error)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", choices=("local", "openai"), default="local")
    parser.add_argument("--model", type=Path)
    parser.add_argument("--base-url")
    parser.add_argument("--provider-model")
    parser.add_argument("--allow-hosted", action="store_true")
    args = parser.parse_args()
    if args.provider == "local":
        if not args.model or args.base_url or args.provider_model or args.allow_hosted:
            parser.error("The local provider takes --model PATH")
        model = LocalModel(args.model)
    else:
        if args.model or not args.base_url or not args.provider_model:
            parser.error("The openai provider takes --base-url URL and --provider-model MODEL")
        try:
            model = OpenAIChatModel(
                args.base_url,
                args.provider_model,
                allow_hosted=args.allow_hosted,
                api_key=os.environ.get("GLIDE_OPENAI_API_KEY") or None,
            )
        except ValueError as error:
            parser.error(str(error))
    for line in sys.stdin.buffer:
        request = json.loads(line)
        result = decide(request, model)
        print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
