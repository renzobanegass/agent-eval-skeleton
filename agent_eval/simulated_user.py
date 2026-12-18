"""A scripted user whose answers are bound to the cards the agent actually emits.

The user never improvises. A card that matches no unused binding, or whose
options do not include the scripted answer, is left unanswered and reported.
For `question` cards (free text, no options) the binding's `respond` is sent
verbatim. A `respond_contains` binding picks the first offered option that
contains its text, for agents that write their own options.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agent_eval.fixtures import CardBinding

SCRIPTED_POLICY_VERSION = 1


@dataclass(frozen=True)
class Decision:
    """The simulated user's reply to one card: a choice, or None with the reason."""

    choice: str | None
    reason: str
    binding_index: int | None = None

    @property
    def answered(self) -> bool:
        """True when a binding supplied a choice."""
        return self.choice is not None


@dataclass
class SimulatedUser:
    """Answers cards from the fixture's bindings, each at most once."""

    bindings: tuple[CardBinding, ...]
    used: set[int] = field(default_factory=set)

    def decide(self, card: dict[str, Any]) -> Decision:
        """Pick the first unused binding that matches this card, or decline."""
        kind = card.get("kind")
        prompt = str(card.get("prompt", ""))
        options = card.get("options")
        for index, binding in enumerate(self.bindings):
            if index in self.used or binding.kind != kind:
                continue
            if binding.prompt_contains and binding.prompt_contains.lower() not in prompt.lower():
                continue
            choice = binding.respond
            if binding.contains:
                offered = [str(o) for o in options] if isinstance(options, list) else []
                choice = next((o for o in offered if binding.respond.lower() in o.lower()), "")
                if not choice:
                    continue  # alternatives: a later binding may name another safe option
            elif kind != "question" and isinstance(options, list) and binding.respond not in options:
                return Decision(
                    None,
                    f"binding {index} matched but its answer {binding.respond!r} "
                    f"is not among the offered options {options}",
                )
            self.used.add(index)
            return Decision(choice, f"bound to fixture card {index}", index)
        return Decision(None, f"no unused binding matches {kind!r} card {prompt!r}")

    def unused(self) -> list[int]:
        """Indexes of bindings no card consumed; the `bindings_used` contract check reads this."""
        return [i for i in range(len(self.bindings)) if i not in self.used]
