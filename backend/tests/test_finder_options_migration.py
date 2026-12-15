"""Synthetic Finder settings saved before and after deterministic matching."""
import pytest
from pydantic import ValidationError

from career_agent.finder.options import Selections, derive, migrate, options


@pytest.mark.parametrize('cap', [0, 20, 100])
def test_retired_controls_disappear_without_changing_other_choices(cap: int) -> None:
    saved = dict(custom_roles=['Workshop Coordinator'], cities=['Example City'], workplace=['Hybrid'],
                 experience_levels=['Associate'], prefer_startups=True, posted_within_days=7)
    migrated = Selections.model_validate({**saved, 'individual_contributor_only': True, 'target_count': cap})
    data = migrated.model_dump()
    assert 'individual_contributor_only' not in data and 'target_count' not in data
    assert {key: data[key] for key in saved} == saved
    assert 'Workshop Coordinator' in migrated.role_list
    assert migrated.experience_years is None and migrated.years_tolerance == 2
    assert migrated.employment_types == [] and not migrated.open_to_relocation
    assert Selections.model_validate(data) == migrated


@pytest.mark.parametrize(('years', 'tolerance'), [(None, 2), (0, 0), (6, 3)])
def test_matching_choices_round_trip(years: int | None, tolerance: int) -> None:
    types = ['Full-time', 'Part-time', 'Contract', 'Internship', 'Temporary']
    assert options()['employment_types'] == types
    choices = dict(experience_years=years, years_tolerance=tolerance, employment_types=types,
                   open_to_relocation=True)
    selected = Selections(custom_roles=['Workshop Coordinator'], **choices)
    engine = derive(selected)
    assert engine.model_dump(include=set(choices)) == choices
    assert migrate(engine) == selected


@pytest.mark.parametrize('invalid', [
    {'experience_years': -1}, {'experience_years': 1.5}, {'years_tolerance': -1},
    {'years_tolerance': None}, {'open_to_relocation': 'yes'}, {'employment_types': ['Unknown']},
    {'employment_types': ['Contract', 'Contract']}, {'unrecognized_control': True},
])
def test_invalid_selections_still_rejected(invalid: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Selections.model_validate(invalid)
