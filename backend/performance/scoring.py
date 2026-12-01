"""Pure scoring maths (no Django). Mirrors the EducationAI reference:

    measure_score    = min(100, 100 * credit / due)          # None if due == 0
    applicable       = measures with a score and weight > 0
    effective_weight = weight / sum(applicable weights) * 100
    overall          = sum(score * effective_weight / 100)
    band             = highest band whose min <= overall
    rank             = competition ranking (1, 2, 2, 4); no score -> unranked
    quickest_wins    = top 3 measures by lost points = effective_weight * (100 - score) / 100
"""

from .defaults import MEASURE_KEYS


def measure_score(due, credit):
    if not due:
        return None
    return min(100.0, 100.0 * credit / due)


def combine(scores, weights):
    """scores: {key: score|None}; weights: {key: number}.

    Returns (overall|None, {key: effective_weight|None}).
    """
    applicable = {k: float(weights.get(k, 0) or 0) for k, s in scores.items()
                  if s is not None and float(weights.get(k, 0) or 0) > 0}
    total = sum(applicable.values())
    effective = {k: (applicable[k] / total * 100.0 if k in applicable and total else None) for k in scores}
    if not total:
        return None, effective
    overall = sum(scores[k] * effective[k] / 100.0 for k in applicable)
    return overall, effective


def band_for(score, bands):
    if score is None:
        return None
    for band in sorted(bands, key=lambda b: -float(b['min'])):
        if score >= float(band['min']):
            return band
    return None


def quickest_wins(scores, effective, limit=3):
    lost = []
    for key, score in scores.items():
        weight = effective.get(key)
        if score is None or not weight:
            continue
        points = weight * (100.0 - score) / 100.0
        if points > 0.005:
            lost.append((points, key))
    lost.sort(key=lambda x: (-x[0], MEASURE_KEYS.index(x[1]) if x[1] in MEASURE_KEYS else 99))
    return [{'key': key, 'points': round(points, 1)} for points, key in lost[:limit]]


def competition_rank(values):
    """values: {id: score|None} -> {id: rank|None}; equal scores share a rank (1, 2, 2, 4)."""
    scored = sorted(((round(v, 2), k) for k, v in values.items() if v is not None), key=lambda x: -x[0])
    ranks = {k: None for k in values}
    previous, previous_rank = None, 0
    for position, (score, key) in enumerate(scored, start=1):
        rank = previous_rank if score == previous else position
        ranks[key] = rank
        previous, previous_rank = score, rank
    return ranks


# ============================================
# Validation (settings form)
# ============================================

def validate_weights(weights):
    """Return a list of error strings (empty if valid)."""
    errors = []
    if not isinstance(weights, dict):
        return ['Weights must be an object of {measure: number}.']
    unknown = set(weights) - set(MEASURE_KEYS)
    if unknown:
        errors.append(f'Unknown measures: {", ".join(sorted(unknown))}.')
    total = 0.0
    for key, value in weights.items():
        try:
            number = float(value)
        except (TypeError, ValueError):
            errors.append(f'Weight for {key} must be a number.')
            continue
        if number < 0:
            errors.append(f'Weight for {key} cannot be negative.')
        total += number
    if not errors and total <= 0:
        errors.append('At least one measure needs a weight above 0.')
    return errors


def normalised_weights(weights):
    """Weights are relative: scale them so they total 100."""
    total = sum(float(v or 0) for v in weights.values())
    return {k: (float(v or 0) * 100.0 / total if total else 0.0) for k, v in weights.items()}


def validate_bands(bands):
    errors = []
    if not isinstance(bands, list) or not bands:
        return ['Bands must be a non-empty list.']
    mins = []
    for band in bands:
        if not isinstance(band, dict) or not band.get('key') or not band.get('label'):
            errors.append('Each band needs a key and a label.')
            continue
        try:
            value = float(band.get('min'))
        except (TypeError, ValueError):
            errors.append(f'Band {band.get("label")} needs a numeric min.')
            continue
        if not 0 <= value <= 100:
            errors.append(f'Band {band["label"]} min must be between 0 and 100.')
        mins.append(value)
    if mins and 0 not in mins:
        errors.append('One band must start at 0.')
    if len(set(mins)) != len(mins):
        errors.append('Band minimums must be different.')
    return errors
