from collections.abc import Iterable
from typing import TypedDict


class ReviewCard(TypedDict):
    finder_id: int
    status: str


def review_ids(ranked_ids: Iterable[int], cards: Iterable[ReviewCard]) -> list[int]:
    eligible = {card['finder_id'] for card in cards if card['status'] in ('ready', 'needs_you')}
    return [job_id for job_id in dict.fromkeys(ranked_ids) if job_id in eligible]
