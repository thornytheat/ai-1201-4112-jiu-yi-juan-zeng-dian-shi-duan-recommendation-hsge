from dataclasses import dataclass, replace
from math import ceil, dist

from ..contracts import Rejected, finite, identifier
from .contracts import NONE, STAY, SWITCH, ContinuationPlan

CONTINUATION_FIELDS = {'dropoff', 'walked_fraction'}


@dataclass(frozen=True)
class ContinuationNeed:
    """Resident-supplied continuation settings attached to an earlier receipt."""

    dropoff: str | None = None
    walked_fraction: float | None = None

    @classmethod
    def from_options(cls, options):
        raw = options.get('continuation', {})
        if not isinstance(raw, dict):
            raise Rejected('invalid-continuation', 'continuation must be an object')
        unknown = raw.keys() - CONTINUATION_FIELDS
        if unknown:
            raise Rejected('unknown-fields', 'unsupported continuation fields: ' + ', '.join(sorted(unknown)))
        dropoff = identifier(raw['dropoff'], 'continuation.dropoff') if 'dropoff' in raw else None
        fraction = finite(raw['walked_fraction'], 'walked_fraction', 0, 1) if 'walked_fraction' in raw else None
        return cls(dropoff, fraction)


def _minutes(meters, speed):
    return meters / (60 * speed)


def _arrival_fits(total_minutes, now, live_until):
    if live_until is None:
        return True
    return now + ceil(total_minutes * 60) < live_until


def _coordinates(value, label):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    try:
        return (finite(value[0], label, -100_000, 100_000), finite(value[1], label, -100_000, 100_000))
    except Rejected:
        return None


def _position(start, target, fraction):
    if start is None or target is None:
        return None
    return (start[0] + (target[0] - start[0]) * fraction,
            start[1] + (target[1] - start[1]) * fraction)


def _queue(match):
    return float(match.station_signals['recommend_observed_value']), float(match.station_signals['uncertainty'])


def _live_until(record):
    value = record.get('textile_intake_live_until')
    return value if type(value) is int else None


def receipt_origin_key(prior_result):
    for visit in prior_result.get('suggested_visits') or []:
        if isinstance(visit.get('dropoff'), str):
            return visit['dropoff']
    for item in prior_result.get('items') or []:
        if isinstance(item.get('donation_station'), str):
            return item['donation_station']
    return None


def _prior_walk(prior_result, origin_key):
    for item in prior_result.get('items') or []:
        walk = item.get('walk_m')
        if item.get('donation_station') == origin_key and isinstance(walk, (int, float)) and not isinstance(walk, bool):
            return float(walk)
    return None


def plan_continuation(*, edition, query, candidates, recalled, prior_result, prior_origin, prior_at, need):
    """Decide whether a resident already walking should stay or switch.

    The origin keeps its recommendation only while it still accepts the
    amended request.  It must survive the same recall and eligibility stages
    the ordinary ranking uses, so a category newly added to the request that
    the origin does not take rules it out.  An alternate replaces the origin
    only when it beats the origin even after the alternate's own estimate
    error is added back; a marginal forecast advantage never justifies
    trading a half-finished walk for a longer detour and wait.
    """
    origin_key = need.dropoff or receipt_origin_key(prior_result)
    if origin_key is None:
        return ContinuationPlan(NONE, reason='no-origin-in-receipt',
                                notes=('previous receipt records no dropoff to continue',))

    speed = finite(query.donation_drop_need.options.get('walk_mps', 1), 'walk_mps', 0.1, 5)
    now = query.donation_drop_need.station_as_of
    start = _coordinates(prior_origin, 'origin')
    record = next((row for row in edition.textile_intake_records if row['id'] == origin_key), None)
    notes = []

    target = _coordinates(record.get('location'), 'location') if record is not None else None
    walk_m = _prior_walk(prior_result, origin_key)
    if walk_m is None and start is not None and target is not None:
        walk_m = dist(start, target)
    if walk_m is None and record is not None:
        walk_m = finite(record.get('default_walk_m', 1000), 'default_walk_m', 0, 100_000)

    fraction = need.walked_fraction
    if fraction is None:
        if prior_at is None:
            raise Rejected('invalid-continuation', 'previous receipt has no decision time')
        if walk_m is None:
            fraction = 0.0
        else:
            covered = max(0.0, (now - prior_at) * speed)
            fraction = min(1.0, covered / max(walk_m, 0.001))
    current = _position(start, target, fraction)

    pool = {candidate.key: candidate for candidate in candidates}
    recalled_keys = {candidate.key for candidate in recalled}
    origin_match = pool.get(origin_key)
    origin_reason = None
    if origin_match is None:
        if record is None:
            origin_reason = 'origin-not-in-catalog'
        elif origin_key not in recalled_keys:
            origin_reason = 'origin-fails-recall-for-amended-request'
        else:
            origin_reason = 'origin-does-not-accept-amended-request'
    elif not _arrival_fits(_minutes(max(0.0, (walk_m or 0.0) * (1 - fraction)), speed)
                           + _queue(origin_match)[0] + _queue(origin_match)[1], now, _live_until(record)):
        origin_match, origin_reason = None, 'origin-closes-before-arrival'

    if origin_reason:
        notes = [origin_reason]
    origin_total = origin_floor = None
    if origin_match is not None:
        wait, error = _queue(origin_match)
        remaining = _minutes(max(0.0, (walk_m or 0.0) * (1 - fraction)), speed)
        origin_total = remaining + wait
        origin_floor = remaining + max(0.0, wait - error)
    alternates = []
    for candidate in candidates:
        if candidate.key == origin_key:
            continue
        point = _coordinates(candidate.textile_intake.get('location'), 'location')
        if current is not None and point is not None:
            meters = dist(current, point)
        elif isinstance(candidate.station_signals.get('distance'), (int, float)) \
                and not isinstance(candidate.station_signals.get('distance'), bool):
            meters = float(candidate.station_signals['distance'])
        else:
            continue
        wait, error = _queue(candidate)
        walk = _minutes(finite(meters, 'distance', 0, 100_000), speed)
        total = walk + wait
        robust = total + error
        if not _arrival_fits(robust, now, _live_until(candidate.textile_intake)):
            notes.append('alternate-closes-before-arrival')
            continue
        alternates.append({'key': candidate.key, 'total': total, 'robust': robust,
                           'row_version': candidate.textile_intake['_revision']})
    alternates.sort(key=lambda entry: (entry['robust'], entry['key']))
    best = alternates[0] if alternates else None
    version = {'origin_row_version': record.get('_revision') if record is not None else None}
    if best is not None:
        version['alternate_row_version'] = best['row_version']

    def plan(decision, reason, extra_notes=(), **fields):
        return replace(ContinuationPlan(decision, origin=origin_key, reason=reason,
                                        notes=tuple(notes) + tuple(extra_notes), **fields), **version)

    if origin_match is None:
        if best is None:
            return plan(NONE, origin_reason)
        return plan(SWITCH, origin_reason, alternate=best['key'],
                    alternate_remaining_minutes=round(best['total'], 2))
    if best is None:
        return plan(STAY, None, ('no-usable-alternate',),
                    origin_remaining_minutes=round(origin_total, 2))
    if best['robust'] < origin_floor:
        return plan(SWITCH, 'alternate-finishes-earlier-within-tolerance', alternate=best['key'],
                    origin_remaining_minutes=round(origin_total, 2),
                    alternate_remaining_minutes=round(best['total'], 2))
    return plan(STAY, 'stay-despite-alternate-estimate', ('alternate-gain-within-estimate-error',),
                alternate=best['key'],
                origin_remaining_minutes=round(origin_total, 2),
                alternate_remaining_minutes=round(best['total'], 2))


