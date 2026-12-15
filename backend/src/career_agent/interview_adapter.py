"""Project a confirmed criteria profile onto the current Finder and application deck."""
from .applications import _write
from .apply_deck import weekly_target
from .finder.options import ROLES, Selections, migrate, unique
from .finder.queue import parse_settings, stored_settings
from .interview_schema import FIELDS, SCHEMA


def finder_settings(profile, picks, previous):
    saved = parse_settings(previous)
    settings = (saved if isinstance(saved, Selections) else migrate(saved)).model_dump()
    criteria = profile['criteria']
    places = [p for tier in criteria['locations']['tiers'] for p in tier]
    families = criteria['families']
    titles = {item['const']: item['x-title_words'][0].strip() for item in SCHEMA['$defs']['job_family']['oneOf']}
    roles = unique(titles[f] for f in families['wanted'] + families['nearby'])
    presets = {r.casefold(): r for r in ROLES}
    categories = [presets[r] for r in roles if r in presets]
    custom = [r for r in roles if r not in presets]
    window = criteria['posting_age']
    levels = {'entry_level': 'Entry', 'mid_senior_level': 'Mid-Senior'}
    settings.update(
        role_list=unique([*categories, *custom, *settings['role_list']]),
        role_categories=categories, custom_roles=custom,
        cities=[FIELDS['locations.tiers']['options'][p] for p in places if not p.startswith('remote_')],
        workplace=[FIELDS['work_modes']['options'][m] for m in criteria['work_modes']],
        remote_regions=[] if 'remote_worldwide' in places else ['US'],
        experience_levels=[levels.get(level, level.title()) for level in criteria['levels']['keep']],
        excluded_companies=unique(criteria['excluded_companies']),
        posted_within_days=None if window == 'any' else int(window[1:]),
        salary_min=min(300000, criteria['pay']['minimum_annual_usd']), target_count=picks,
    )
    return Selections.model_validate(settings)


def publish(db, scope, profile, settings, period, stamp):
    _write(db, scope, 'settings', 'finder_profile', profile, stamp)
    _write(db, scope, 'settings', 'finder_criteria', dict(stored_settings(settings), from_interview=True), stamp)
    target = weekly_target(db, scope)
    limit = settings.target_count * (7 if period == 'day' else 1)
    _write(db, scope, 'settings', 'weekly_target',
           dict(limit=limit, revision=target['revision'] + 1, period=period), stamp)
