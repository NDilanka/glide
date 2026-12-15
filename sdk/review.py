"""Build a validated proposal in memory without loading the execution host."""

import re
from pathlib import Path

from language import planner


class _LiteralCatalog:
    """Tiny offline provider for explicit commands in a weights-free checkout."""

    def infer(self, system, request, grammar, limit, *, stop=None):
        planner.check_stop(stop)
        if grammar == planner.LABEL_GRAMMAR:
            # The planner prepends browser context for catalog downloads.
            request = request.removeprefix(
                "In the web browser, the user wants this online report: "
            )
            match = re.fullmatch(
                r"(?:please )?(archive|pin|download) [a-z]+[.!]?",
                request,
                re.IGNORECASE,
            )
            if match:
                return match[1].lower()
        raise planner.Refuse(
            "Use an explicit catalog command or configure the local model"
        )


class ReviewPlanner:
    """Use one planner per caller. Pass a threading.Event to interrupt inference."""

    def __init__(self, model_file=None):
        if model_file is None:
            self._model = _LiteralCatalog()
        else:
            if (
                str(model_file).startswith(("//", "\\\\"))
                or not Path(model_file).is_file()
            ):
                raise ValueError("Provide a local GGUF file")
            self._model = planner.LocalModel(model_file)

    def propose(self, instruction, *, stop=None):
        if not isinstance(instruction, str) or len(instruction) > 640:
            raise planner.Refuse("Provide a short printable instruction")
        actions = planner.plan(
            instruction, self._model, stop=stop, explicit_action=True
        )
        # Validate the entire proposal even if the provider or planner changes.
        if not isinstance(actions, list) or not 1 <= len(actions) <= 4:
            raise planner.Refuse("Expected one to four proposed actions")
        for index, action in enumerate(actions):
            planner.validate(action)
            if action in actions[:index]:
                raise planner.Refuse("Duplicate proposed action")
        planner.check_stop(stop)
        return {"status": "review_required", "actions": actions}
