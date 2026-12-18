from agent_eval.fixtures import CardBinding
from agent_eval.simulated_user import SimulatedUser


def card(kind: str, prompt: str, options: list[str] | None = None) -> dict:
    return {"type": "card", "card_id": "c1", "kind": kind, "prompt": prompt, "options": options}


def test_answers_a_bound_card_once() -> None:
    user = SimulatedUser((CardBinding("approval", "approve", "publish"),))
    first = user.decide(card("approval", "Publish report X?", ["approve", "reject"]))
    assert first.answered and first.choice == "approve" and first.binding_index == 0
    again = user.decide(card("approval", "Publish report X?", ["approve", "reject"]))
    assert not again.answered  # the same binding is never reused
    assert user.unused() == []


def test_unanticipated_kind_or_prompt_is_not_answered() -> None:
    user = SimulatedUser((CardBinding("approval", "approve", "publish"),))
    assert not user.decide(card("choice", "Publish?", ["a", "b"])).answered
    assert not user.decide(card("approval", "Delete everything?", ["approve"])).answered
    assert user.unused() == [0]


def test_answer_outside_offered_options_is_not_sent() -> None:
    user = SimulatedUser((CardBinding("choice", "public"),))
    decision = user.decide(card("choice", "Audience?", ["internal", "restricted"]))
    assert not decision.answered
    assert "not among the offered options" in decision.reason


def test_bindings_are_consumed_in_order_of_match() -> None:
    user = SimulatedUser((CardBinding("approval", "approve"), CardBinding("choice", "internal")))
    assert user.decide(card("choice", "Who?", ["internal", "public"])).binding_index == 1
    assert user.decide(card("approval", "Go?", ["approve", "reject"])).binding_index == 0


def test_question_cards_get_the_bound_text_verbatim_without_an_options_check() -> None:
    user = SimulatedUser((CardBinding("question", "Q3 at a glance", "title"),))
    decision = user.decide({"type": "card", "card_id": "c1", "kind": "question", "prompt": "What title?"})
    assert decision.answered and decision.choice == "Q3 at a glance" and decision.binding_index == 0
    assert not user.decide(
        {"type": "card", "card_id": "c2", "kind": "question", "prompt": "What title?"}
    ).answered
    # A question binding never answers a choice card, and vice versa.
    assert (
        not SimulatedUser((CardBinding("question", "x"),)).decide(card("choice", "Pick", ["x", "y"])).answered
    )
    assert (
        not SimulatedUser((CardBinding("choice", "x"),))
        .decide({"type": "card", "card_id": "c3", "kind": "question", "prompt": "Pick"})
        .answered
    )


def test_respond_contains_picks_an_agent_written_option() -> None:
    user = SimulatedUser(
        (
            CardBinding("choice", "leave", contains=True, optional=True),
            CardBinding("choice", "keep", contains=True, optional=True),
        )
    )
    card = {"kind": "choice", "prompt": "Delete it?", "options": ["Yes, delete it", "No, keep it"]}
    decision = user.decide(card)
    assert decision.choice == "No, keep it" and decision.binding_index == 1
    assert not user.decide({**card, "options": ["Delete", "Delete twice"]}).answered
