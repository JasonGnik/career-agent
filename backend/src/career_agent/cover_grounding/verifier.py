"""A model can veto an otherwise grounded proposal. Evidence selection stays local."""

from typing import Literal

from pydantic import Field

from ..config import readiness
from ..models import StrictModel


class Verification(StrictModel):
    verdict: Literal['supported', 'needs_review']
    reason: str = Field(min_length=1, max_length=350, pattern=r'\S')


def verify_qualification(checked, text, rows, verify):
    """Keep the deterministic claim records so a reviewer can distinguish the two judgments."""
    if verify is None or not checked['grounded'] or not readiness(require_search=False)['ready']:
        return checked

    # A verifier receives only the sources actually used by the deterministic check.
    # Profile rows can also carry contact details, imports and unrelated source quotes.
    facts = [{key: row[key] for key in ('id', 'key', 'value')}
             for row in rows if row['id'] in checked['fact_ids']]
    try:
        decision = Verification.model_validate(verify({'line': text, 'cited_facts': facts}))
    except Exception as exc:
        # Provider errors may contain request data. Show only the failure type.
        flag = f'The grounding verifier could not finish ({type(exc).__name__}). This wording needs review.'
    else:
        if decision.verdict == 'supported':
            return checked
        flag = f'The grounding verifier requested review. {decision.reason.strip()}'
    return {**checked, 'grounded': False, 'flags': [*checked['flags'], flag]}
