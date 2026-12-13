"""Opt-in supply planning over an already scored inventory. No searches or writes."""
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from .criteria import Criteria


@dataclass(frozen=True)
class Rung:
    name: str
    criteria: Criteria


@dataclass(frozen=True)
class Supply:
    name: str
    count: int
    reached: bool


def widen(target: int, rungs: Iterable[Rung], qualified_keys: Callable[[Criteria], Iterable[str]]) -> list[Supply]:
    """Stop on the first approved search with enough distinct weekly requisitions."""
    if target < 1:
        raise ValueError('Choose a positive weekly target')
    results = []
    for rung in rungs:
        count = len(set(qualified_keys(rung.criteria)))
        results.append(Supply(rung.name, count, count >= target))
        if count >= target:
            break
    return results
