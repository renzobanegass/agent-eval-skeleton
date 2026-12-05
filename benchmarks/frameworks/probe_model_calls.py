"""Probe 5: model calls per fixture and per card round-trip.

The scripted model is wrapped at the framework's model interface (`WrapperModel`,
`BaseChatModel._generate`, `Model.get_response`), so a count is one request the
framework made to its model. The per-card table reads the count at the moment each
card was posted.
"""

from __future__ import annotations

from benchmarks.frameworks._common import FRAMEWORKS, LABELS, Table, run_fixtures


def run() -> list[Table]:
    per_fixture = Table(
        "5a. Model calls per fixture (scripted model)",
        ["Fixture", *(LABELS[f] for f in FRAMEWORKS), "Cards"],
        note=(
            "Every fixture costs the same number of model calls in the three frameworks: one per tool step "
            "plus one for the answer. Answering a card adds no model call of its own; the resumed turn "
            "is the one that would have followed the tool anyway."
        ),
    )
    per_card = Table(
        "5b. Where the calls fall around the cards",
        ["Fixture", "Framework", "Before card 1", "Between cards", "After the last card", "Total"],
    )
    records = {f: run_fixtures(f) for f in FRAMEWORKS}
    for index, record in enumerate(records[FRAMEWORKS[0]]):
        fixture_id = record.fixture.id
        row = [fixture_id]
        for framework in FRAMEWORKS:
            row.append(records[framework][index].model_calls)
        row.append(len(record.transcript.cards()))
        per_fixture.rows.append(row)
        if record.transcript.cards():
            for framework in FRAMEWORKS:
                r = records[framework][index]
                marks = r.marks
                between = "-" if len(marks) < 2 else str(marks[1] - marks[0])
                per_card.rows.append(
                    [
                        fixture_id,
                        LABELS[framework],
                        marks[0] if marks else "-",
                        between,
                        r.model_calls - marks[-1] if marks else "-",
                        r.model_calls,
                    ]
                )
    return [per_fixture, per_card]
