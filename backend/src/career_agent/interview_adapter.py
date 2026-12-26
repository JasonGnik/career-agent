"""Publish a validated interview to Finder and the review deck in the same transaction."""
from .applications import _write
from .review_capacity import weekly_target
from .finder.options import ROLES, Selections, migrate, unique
from .finder.queue import parse_settings, stored_settings
from .finder.rule_profile import Profile


def publish(db, scope, profile, previous, picks, period, stamp, titles, nearby_roles, include_adjacent=True):
    saved = parse_settings(previous)
    settings = saved if isinstance(saved, Selections) else migrate(saved)
    rules = Profile.model_validate(profile['criteria'])
    settings = settings.model_copy(update=dict(rule_profile=rules, family_mode='auto' if titles else 'manual',
                                               nearby_roles=nearby_roles, include_adjacent=include_adjacent,
                                               role_categories=[t for t in titles if t in ROLES],
                                               custom_roles=[t for t in titles if t not in ROLES],
                                               role_list=unique([*titles, *settings.role_list])))
    _write(db, scope, 'settings', 'finder_profile', profile, stamp)
    _write(db, scope, 'settings', 'finder_criteria', dict(stored_settings(settings), from_interview=True), stamp)
    target = weekly_target(db, scope)
    limit = picks * (7 if period == 'day' else 1)
    _write(db, scope, 'settings', 'weekly_target',
           dict(limit=limit, revision=target['revision'] + 1, period=period), stamp)
