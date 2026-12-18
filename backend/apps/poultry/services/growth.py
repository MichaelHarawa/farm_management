from __future__ import annotations

from statistics import median, stdev
from typing import Literal

from apps.poultry.models import Batch, BatchWeightSample, BroilerStrain


# As-hatched daily weights in grams, placement through day 42. See printed page 3
# of each 2022 performance supplement. Never extend day 42 to older birds.
# https://aa-intl.aviagen.com/assets/Tech_Center/Ross_Broiler/RossxRoss308-BroilerPerformanceObjectives2022-EN.pdf
ROSS308_TARGETS = {
    0: 44, 1: 62, 2: 81, 3: 102, 4: 125, 5: 151, 6: 181,
    7: 213, 8: 249, 9: 288, 10: 330, 11: 376, 12: 425, 13: 477,
    14: 533, 15: 592, 16: 655, 17: 720, 18: 789, 19: 860, 20: 935,
    21: 1012, 22: 1092, 23: 1174, 24: 1258, 25: 1345, 26: 1434, 27: 1524,
    28: 1616, 29: 1710, 30: 1805, 31: 1901, 32: 1999, 33: 2097, 34: 2196,
    35: 2296, 36: 2396, 37: 2496, 38: 2597, 39: 2697, 40: 2798, 41: 2898, 42: 2998,
}

# https://www.cobbgenetics.com/assets/Cobb-Files/2022-Cobb500-Broiler-Performance-Nutrition-Supplement.pdf
COBB500_TARGETS = {
    0: 42, 1: 55, 2: 71, 3: 90, 4: 112, 5: 138, 6: 168,
    7: 202, 8: 240, 9: 283, 10: 330, 11: 382, 12: 440, 13: 503,
    14: 570, 15: 639, 16: 711, 17: 786, 18: 864, 19: 945, 20: 1029,
    21: 1116, 22: 1205, 23: 1296, 24: 1390, 25: 1486, 26: 1583, 27: 1682,
    28: 1783, 29: 1886, 30: 1989, 31: 2094, 32: 2200, 33: 2306, 34: 2413,
    35: 2521, 36: 2629, 37: 2738, 38: 2846, 39: 2954, 40: 3062, 41: 3170, 42: 3278,
}

STRAIN_TARGETS: dict[str, dict[int, int]] = {
    BroilerStrain.ROSS_308: ROSS308_TARGETS,
    BroilerStrain.COBB_500: COBB500_TARGETS,
}


def get_broiler_strain_for_batch(batch: Batch) -> str:
    """Return effective strain. For non-broilers return 'n/a'."""
    if batch.bird_type != "broilers":
        return "n/a"
    return batch.broiler_strain or BroilerStrain.ROSS_308


def get_target_weight_g(age_days: int, strain: str) -> int | None:
    """Return expected weight in grams for the given day and strain."""
    return STRAIN_TARGETS.get(strain, {}).get(age_days)


Severity = Literal["ok", "watch", "action", "urgent"]
SEVERITIES = ("ok", "watch", "action", "urgent")


def deviation_percent(actual_g: int, target_g: int | None) -> float | None:
    if target_g is None or target_g <= 0:
        return None
    return ((actual_g - target_g) / target_g) * 100.0


def classify_deviation(pct: float | None) -> Severity:
    if pct is None:
        return "ok"
    if pct >= -3:
        return "ok"
    if pct >= -8:
        return "watch"
    if pct >= -15:
        return "action"
    return "urgent"


def weight_spread(sample: BatchWeightSample, target_g: int | None) -> dict | None:
    """Assess this sample independently of the strain target, even for non-broilers."""
    weights = sample.individual_weights_g
    n = sample.sample_size
    low, high = sample.min_weight_g, sample.max_weight_g
    if n < 2 or low is None or high is None:
        return None

    # A range alone cannot identify how many birds are light, or give a CV.
    # Use the exact mean when available, including for the inclusive ±10% band.
    total = sum(weights) if weights else sample.average_weight_g * n
    max_deviation_pct = max(total - low * n, high * n - total) * 100 / total
    spread = {
        "min_g": low, "max_g": high, "median_g": None,
        "cv_percent": None, "uniformity_percent": None,
        "below_count": None, "within_count": None, "above_count": None,
        "over_15_pct_below_target_count": None,
        "severity": "ok",
    }
    if weights:
        below = sum(10 * n * w < 9 * total for w in weights)
        above = sum(10 * n * w > 11 * total for w in weights)
        within = n - below - above
        cv = stdev(weights) * 100 * n / total
        spread.update(
            median_g=median(weights), cv_percent=round(cv, 2),
            uniformity_percent=round(100 * within / n, 2),
            below_count=below, within_count=within, above_count=above,
            over_15_pct_below_target_count=(
                sum(100 * w < 85 * target_g for w in weights) if target_g else None
            ),
        )
        # Screening thresholds, not diagnoses. Use unrounded statistics. A single
        # extreme reading can be hidden by a low CV in an otherwise uniform sample.
        if cv >= 12:
            spread["severity"] = "action"
        elif cv >= 10 or 100 * within < 60 * n:
            spread["severity"] = "watch"
    elif max_deviation_pct >= 20:
        spread["severity"] = "watch"
    if max_deviation_pct >= 30:
        spread["severity"] = "action"
    return spread


def growth_status(sample: BatchWeightSample, strain: str) -> dict:
    """One assessment for the history, latest weigh-in and poultry dashboard."""
    target = get_target_weight_g(sample.age_in_days, strain)
    average = sample.average_weight_g
    pct = deviation_percent(average, target)
    mean_severity = classify_deviation(pct)
    spread = weight_spread(sample, target)
    spread_severity = spread["severity"] if spread else "ok"
    severity = max(mean_severity, spread_severity, key=SEVERITIES.index)

    messages, actions = [], []
    if spread_severity != "ok":
        messages.append(f"Uneven weights ({spread['min_g']:,}–{spread['max_g']:,} g).")
        actions.extend([
            "Check the scale zero and units. Reweigh the lightest and heaviest birds today.",
            "Check whether smaller birds can reach feed and water in each area of the house.",
        ])
    if pct is None:
        messages.append("No age and strain target applies.")
    elif mean_severity != "ok":
        messages.append(f"Sample average is {abs(pct):.1f}% below the day {sample.age_in_days} target.")
        actions.append("Verify the batch, placement date and strain. Review feed intake and house conditions.")
        if mean_severity in ("action", "urgent"):
            actions.append("Review growth, mortality and signs of illness with a poultry professional promptly.")
    elif spread_severity == "ok":
        messages.append(f"Average {average:,} g against a target of {target:,} g.")

    if spread is None or spread["cv_percent"] is None:
        messages.append("Uniformity is unknown.")
        actions.append("Record individual weights for at least two birds to measure uniformity.")
    if severity != "ok" or sample.sample_size < 20:
        actions.append(
            "Confirm with a larger random sample from several areas if more birds are available. "
            "These results describe only the birds weighed."
        )

    return {
        "sample_id": sample.pk,
        "age_in_days": sample.age_in_days,
        "sampled_at": sample.sampled_at.isoformat(),
        "average_weight_g": average,
        "sample_size": sample.sample_size,
        "target_weight_g": target,
        "deviation_percent": round(pct, 2) if pct is not None else None,
        "severity": severity,
        "mean_severity": mean_severity if target else None,
        "spread": spread,
        "message": " ".join(messages),
        "recommended_actions": actions,
        "strain": strain,
    }


def growth_series_point(status: dict) -> dict:
    return {
        "sample_id": status["sample_id"],
        "age_in_days": status["age_in_days"],
        "sampled_at": status["sampled_at"],
        "actual_g": status["average_weight_g"],
        "target_g": status["target_weight_g"],
        "deviation_pct": status["deviation_percent"],
        "sample_size": status["sample_size"],
        "severity": status["severity"],
        "spread": status["spread"],
    }
