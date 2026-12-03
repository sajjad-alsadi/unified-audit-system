from typing import NamedTuple

RANKS = {"low": 0, "medium": 1, "high": 2}

MATRIX_2026 = {
    ("high", "high"): ("high", "low", "critical", "annual_mandatory"),
    ("high", "medium"): ("medium", "low", "high", "annual"),
    ("medium", "medium"): ("medium", "medium", "medium", "every_18_months"),
    ("low", "low"): ("low", "high", "low", "as_needed"),
}


class PriorityResult(NamedTuple):
    defined: bool
    level: str | None
    appetite: str | None
    priority: str | None
    frequency: str | None
    proposed_level: str | None
    proposed_priority: str | None
    proposed_appetite: str | None


def resolve_priority(impact, likelihood):
    if impact not in RANKS or likelihood not in RANKS:
        raise ValueError(f"invalid impact/likelihood values: {impact!r}, {likelihood!r}")
    row = MATRIX_2026.get((impact, likelihood))
    if row is not None:
        level, appetite, priority, frequency = row
        return PriorityResult(True, level, appetite, priority, frequency, None, None, None)
    best = min(
        MATRIX_2026.items(),
        key=lambda item: (
            abs(RANKS[item[0][0]] - RANKS[impact]),
            -RANKS[item[1][0]],
        ),
    )
    level, appetite, priority, _ = best[1]
    return PriorityResult(False, None, None, None, None, level, priority, appetite)
