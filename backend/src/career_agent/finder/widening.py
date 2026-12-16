"""Plan requests in location order. Board sources return all tiers in one feed."""
from .criteria import Criteria
from .options import with_profile


def search_tiers(criteria: Criteria) -> list[Criteria]:
    """Scope source requests to one ranked group while grading against the full profile."""
    profile = criteria.rule_profile
    if not profile or len(profile.locations.tiers) < 2:
        return [criteria]
    return [with_profile(criteria, profile.model_copy(update={
        'locations': profile.locations.model_copy(update={'tiers': [places]})
    })) for places in profile.locations.tiers]
