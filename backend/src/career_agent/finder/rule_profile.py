"""Validated Finder settings. The picker and API share the same option vocabulary."""
import json
from pathlib import Path
from typing import Annotated, Literal, TypeVar

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

SCHEMA = json.loads(Path(__file__).with_name('criteria-schema.json').read_text(encoding='utf-8'))
OPTIONS = {
    name: {option['const']: option for option in spec['oneOf']}
    for name, spec in SCHEMA['$defs'].items()
}
FAMILIES = OPTIONS['job_family']
PLACES = OPTIONS['place']
LEVELS = tuple(OPTIONS['level'])
CLEARANCES = tuple(OPTIONS['clearance_level'])
DEGREES = tuple(OPTIONS['degree_level'])
BUCKETS = tuple(OPTIONS['travel_bucket'])
TRAVEL_LIMITS = tuple(int(key.split('_')[1]) for key in BUCKETS)

City = Annotated[str, StringConstraints(max_length=125, pattern=r'^city:\S(?:[^\r\n]*\S)?$')]
Place = Literal[*PLACES] | City
Family = Literal[*FAMILIES]
Level = Literal[*LEVELS]
Bucket = Literal[*BUCKETS]
RangeReading = Literal[*OPTIONS['range_reading']]
Company = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Specialty = Annotated[str, StringConstraints(min_length=1, max_length=120, pattern=r'^\S(?:.*\S)?$')]


def distinct(items):
    if len(items) != len(set(items)):
        raise ValueError('Select each option only once.')
    return items


T = TypeVar('T')
Choices = Annotated[list[T], AfterValidator(distinct)]
Selection = Annotated[Choices[T], Field(min_length=1)]


class Settings(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, hide_input_in_errors=True)


def place_title(place: Place) -> str:
    return place.removeprefix('city:') if place.startswith('city:') else PLACES[place]['title']


class Locations(Settings):
    tiers: list[Selection[Place]] = []

    @model_validator(mode='after')
    def distinct_places(self):
        titles = [place_title(place) for tier in self.tiers for place in tier]
        if any(not any(c.isalnum() for c in title) or not title.isprintable() for title in titles):
            raise ValueError('Enter a city name.')
        distinct([' '.join(title.casefold().split()) for title in titles])
        return self


class Travel(Settings):
    cut_above: Bucket = 't61_100'
    rank_lower_above: Bucket = 't61_100'
    # Preserve saved interview answers on round trip. Finder always uses the low end.
    read_range_as: RangeReading = 'low_end'

    @model_validator(mode='after')
    def check_order(self):
        if BUCKETS.index(self.rank_lower_above) > BUCKETS.index(self.cut_above):
            raise ValueError('The preferred travel limit cannot exceed the maximum.')
        return self


class Years(Settings):
    experience: float = Field(ge=0, le=40, multiple_of=0.5)
    stretch: float = Field(default=2, ge=0, le=10, multiple_of=0.5)
    read_range_as: RangeReading = 'low_end'


class FamilyLimit(Settings):
    family: Family
    max_level: Level


class Levels(Settings):
    keep: Selection[Level] = list(LEVELS)
    family_limits: list[FamilyLimit] = []

    @model_validator(mode='after')
    def distinct_families(self):
        distinct([limit.family for limit in self.family_limits])
        return self


class Families(Settings):
    wanted: Choices[Family] = []
    nearby: Choices[Family] = []
    excluded: Choices[Family] = []
    unlisted_action: Literal[*OPTIONS['unlisted_action'], 'cut', 'keep_ranked_last'] = 'rank_lower'

    @model_validator(mode='after')
    def disjoint(self):
        distinct(self.wanted + self.nearby + self.excluded)
        return self


class Pay(Settings):
    minimum_annual_usd: int = Field(default=0, ge=0, le=500000, multiple_of=1)


class Authorization(Settings):
    status: Literal[*OPTIONS['authorization_status']]
    needs_sponsorship: bool


class Clearance(Settings):
    held: Literal[*CLEARANCES]
    will_obtain: bool


class Degree(Settings):
    held: Literal[*DEGREES]
    equivalent_experience_ok: bool


class Ranking(Settings):
    order: Selection[Literal[*OPTIONS['rank_key']]] = [
        'family_stance', 'location_tier', 'less_travel', 'newer_posting',
    ]


class Profile(Settings):
    locations: Locations = Locations()
    work_modes: Selection[Literal[*OPTIONS['mode']]] = list(OPTIONS['mode'])
    travel: Travel = Travel()
    years: Years | None = None
    management_experience: Literal[*OPTIONS['management_experience']] | None = Field(
        default=None, exclude_if=lambda value: value is None)
    skills: Choices[Specialty] = Field(default_factory=list, max_length=100, exclude_if=lambda values: not values)
    domains: Choices[Specialty] = Field(default_factory=list, max_length=100, exclude_if=lambda values: not values)
    levels: Levels = Levels()
    families: Families = Families()
    pay: Pay = Pay()
    work_authorization: Authorization | None = None
    clearance: Clearance | None = None
    degree: Degree | None = None
    employment_types: Selection[Literal[*OPTIONS['employment_type']]] = list(OPTIONS['employment_type'])
    posting_age: Literal[*OPTIONS['posted_window']] = 'any'
    skip: Choices[Literal[*OPTIONS['skip_status']]] = ['declined', 'applied']
    company_history_tags: Choices[Literal[*OPTIONS['history_tag']]] = ['applied_before']
    excluded_companies: Choices[Company] = Field(default_factory=list, max_length=50)
    ranking: Ranking = Ranking()

    @field_validator('skip', 'company_history_tags')
    @classmethod
    def migrate_history(cls, value, info):
        # Validate old profiles but discard the retired picker choices.
        return cls.model_fields[info.field_name].get_default()
