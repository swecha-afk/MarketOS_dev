"""Deterministic statistics used by experiments, release impact and investigations.

Everything here is pure Python on purpose: the calculations are small, auditable and run
identically in every deployment target. No result from this module is a causal claim.
"""

import math
import random
from typing import Optional, Sequence

SIGNIFICANCE_LEVEL = 0.05
ADEQUATE_SAMPLE = 100
MINIMUM_SAMPLE = 30


def _validate_counts(count_a: int, conversions_a: int, count_b: int, conversions_b: int) -> None:
    if count_a <= 0 or count_b <= 0:
        raise ValueError("Sample sizes must be positive")
    if conversions_a < 0 or conversions_b < 0:
        raise ValueError("Conversions cannot be negative")
    if conversions_a > count_a or conversions_b > count_b:
        raise ValueError("Conversions cannot exceed sample size")


def two_sided_p_value(z_score: float) -> float:
    return math.erfc(abs(z_score) / math.sqrt(2))


def wilson_interval(successes: int, trials: int, z: float = 1.96) -> dict[str, float]:
    if trials <= 0:
        return {"lower": 0.0, "upper": 1.0}
    proportion = successes / trials
    denominator = 1 + z * z / trials
    centre = (proportion + z * z / (2 * trials)) / denominator
    margin = z * math.sqrt(proportion * (1 - proportion) / trials + z * z / (4 * trials * trials)) / denominator
    return {"lower": max(0.0, centre - margin), "upper": min(1.0, centre + margin)}


def sample_adequacy(*counts: int) -> str:
    smallest = min(counts) if counts else 0
    if smallest >= ADEQUATE_SAMPLE:
        return "adequate_for_exploratory_two_proportion_test"
    if smallest >= MINIMUM_SAMPLE:
        return "small_sample_use_with_caution"
    return "insufficient_for_reliable_inference"


def two_proportion_comparison(
    *,
    control_count: int,
    control_conversions: int,
    treatment_count: int,
    treatment_conversions: int,
) -> dict:
    _validate_counts(control_count, control_conversions, treatment_count, treatment_conversions)
    control_rate = control_conversions / control_count
    treatment_rate = treatment_conversions / treatment_count
    uplift = treatment_rate - control_rate
    relative = uplift / control_rate if control_rate else None

    pooled = (control_conversions + treatment_conversions) / (control_count + treatment_count)
    variance = pooled * (1 - pooled) * (1 / control_count + 1 / treatment_count)
    if variance == 0:
        z_score = 0.0
        p_value = 1.0
    else:
        z_score = uplift / math.sqrt(variance)
        p_value = two_sided_p_value(z_score)
    margin = 1.96 * math.sqrt(
        control_rate * (1 - control_rate) / control_count
        + treatment_rate * (1 - treatment_rate) / treatment_count
    )
    interval = {"lower": max(-1.0, uplift - margin), "upper": min(1.0, uplift + margin)}

    adequacy = sample_adequacy(control_count, treatment_count)
    reliable = adequacy != "insufficient_for_reliable_inference"
    significant = p_value < SIGNIFICANCE_LEVEL and reliable
    if significant:
        interpretation = "The treatment and control differences are statistically significant under a two-proportion test."
    elif not reliable:
        interpretation = (
            "At least one group has fewer than 30 participants, so this sample is too small to call the "
            "difference significant or not."
        )
    else:
        interpretation = "The observed difference is not statistically significant under the available sample and test assumptions."
    return {
        "control_rate": control_rate,
        "treatment_rate": treatment_rate,
        "absolute_uplift": uplift,
        "relative_uplift": relative,
        "confidence_interval_95": interval,
        "p_value": p_value,
        "statistically_significant": significant,
        "sample_size_adequacy": adequacy,
        "interpretation": interpretation,
        "z_score": z_score,
    }


def _log_choose(total: int, chosen: int) -> float:
    return math.lgamma(total + 1) - math.lgamma(chosen + 1) - math.lgamma(total - chosen + 1)


def fisher_exact_p_value(count_a: int, conversions_a: int, count_b: int, conversions_b: int) -> float:
    """Two-sided Fisher exact test (sum of tables no more likely than the observed one)."""
    _validate_counts(count_a, conversions_a, count_b, conversions_b)
    successes = conversions_a + conversions_b
    total = count_a + count_b
    denominator = _log_choose(total, successes)

    def log_probability(in_a: int) -> float:
        return _log_choose(count_a, in_a) + _log_choose(count_b, successes - in_a) - denominator

    observed = log_probability(conversions_a)
    lowest, highest = max(0, successes - count_b), min(successes, count_a)
    p_value = sum(
        math.exp(value)
        for value in (log_probability(in_a) for in_a in range(lowest, highest + 1))
        if value <= observed + 1e-7
    )
    return min(1.0, p_value)


def regularized_gamma_q(shape: float, value: float) -> float:
    """Upper regularized incomplete gamma, used for the chi-square survival function."""
    if value <= 0:
        return 1.0
    log_prefix = -value + shape * math.log(value) - math.lgamma(shape)
    if value < shape + 1:
        term = total = 1 / shape
        denominator = shape
        for _ in range(1000):
            denominator += 1
            term *= value / denominator
            total += term
            if abs(term) < abs(total) * 1e-15:
                break
        return max(0.0, 1 - total * math.exp(log_prefix))
    tiny = 1e-300
    b = value + 1 - shape
    c = 1 / tiny
    d = 1 / b
    fraction = d
    for index in range(1, 1000):
        a = -index * (index - shape)
        b += 2
        d = a * d + b
        d = 1 / (d if abs(d) > tiny else tiny)
        c = b + a / c
        c = c if abs(c) > tiny else tiny
        delta = d * c
        fraction *= delta
        if abs(delta - 1) < 1e-15:
            break
    return min(1.0, math.exp(log_prefix) * fraction)


def chi_square_test(arms: Sequence[tuple[int, int]]) -> dict:
    """Pearson chi-square test of equal conversion across two or more (count, conversions) arms."""
    if len(arms) < 2:
        raise ValueError("At least two arms are required")
    for count, conversions in arms:
        if count <= 0 or not 0 <= conversions <= count:
            raise ValueError("Each arm needs a positive count and valid conversions")
    total = sum(count for count, _ in arms)
    converted = sum(conversions for _, conversions in arms)
    degrees = len(arms) - 1
    if converted in (0, total):
        return {"statistic": 0.0, "degrees_of_freedom": degrees, "p_value": 1.0, "expected_counts_ok": False}
    statistic = 0.0
    smallest_expected = float("inf")
    for count, conversions in arms:
        for observed, overall in ((conversions, converted), (count - conversions, total - converted)):
            expected = count * overall / total
            smallest_expected = min(smallest_expected, expected)
            statistic += (observed - expected) ** 2 / expected
    return {
        "statistic": statistic,
        "degrees_of_freedom": degrees,
        "p_value": regularized_gamma_q(degrees / 2, statistic / 2),
        "expected_counts_ok": smallest_expected >= 5,
    }


def bootstrap_uplift_interval(
    *,
    control_count: int,
    control_conversions: int,
    treatment_count: int,
    treatment_conversions: int,
    iterations: int = 2000,
    seed: int = 42,
) -> dict:
    """Percentile bootstrap interval for the absolute uplift.

    Resampling n binary outcomes with replacement is exactly a binomial draw, so arm-level
    counts are enough and no per-user data is needed.
    """
    _validate_counts(control_count, control_conversions, treatment_count, treatment_conversions)
    if iterations < 100:
        raise ValueError("At least 100 bootstrap iterations are required")
    rng = random.Random(seed)
    control_rate = control_conversions / control_count
    treatment_rate = treatment_conversions / treatment_count
    samples = sorted(
        rng.binomialvariate(treatment_count, treatment_rate) / treatment_count
        - rng.binomialvariate(control_count, control_rate) / control_count
        for _ in range(iterations)
    )
    return {
        "lower": samples[int(0.025 * iterations)],
        "upper": samples[min(iterations - 1, int(0.975 * iterations))],
        "iterations": iterations,
        "seed": seed,
    }


def holm_adjust(p_values: Sequence[float]) -> list[float]:
    """Holm step-down adjusted p-values (controls the family-wise error rate)."""
    order = sorted(range(len(p_values)), key=lambda index: p_values[index])
    adjusted = [0.0] * len(p_values)
    running = 0.0
    for rank, index in enumerate(order):
        running = max(running, min(1.0, (len(p_values) - rank) * p_values[index]))
        adjusted[index] = running
    return adjusted


def benjamini_hochberg_adjust(p_values: Sequence[float]) -> list[float]:
    """Benjamini-Hochberg adjusted p-values (controls the false discovery rate)."""
    total = len(p_values)
    order = sorted(range(total), key=lambda index: p_values[index], reverse=True)
    adjusted = [0.0] * total
    running = 1.0
    for position, index in enumerate(order):
        running = min(running, p_values[index] * total / (total - position))
        adjusted[index] = running
    return adjusted


def difference_in_differences(
    *,
    affected_before: tuple[int, int],
    affected_after: tuple[int, int],
    comparison_before: tuple[int, int],
    comparison_after: tuple[int, int],
) -> Optional[dict]:
    """DiD on conversion proportions from (entered, converted) pairs.

    Returns None if any cell is empty. Reading the estimate causally needs a parallel-trends
    assumption, which this function neither checks nor implies.
    """
    cells = (affected_before, affected_after, comparison_before, comparison_after)
    if any(count <= 0 for count, _ in cells):
        return None
    rates = [converted / count for count, converted in cells]
    affected_change = rates[1] - rates[0]
    comparison_change = rates[3] - rates[2]
    estimate = affected_change - comparison_change
    # Agresti-Caffo style +1/+2 smoothing keeps the variance non-zero at 0% and 100%.
    variance = sum(
        ((converted + 1) / (count + 2)) * (1 - (converted + 1) / (count + 2)) / (count + 2)
        for count, converted in cells
    )
    error = math.sqrt(variance)
    z_score = estimate / error
    p_value = two_sided_p_value(z_score)
    return {
        "affected_change": affected_change,
        "comparison_change": comparison_change,
        "estimate": estimate,
        "standard_error": error,
        "confidence_interval_95": {"lower": estimate - 1.96 * error, "upper": estimate + 1.96 * error},
        "z_score": z_score,
        "p_value": p_value,
        "sample_size_adequacy": sample_adequacy(*(count for count, _ in cells)),
        "statistically_significant": p_value < SIGNIFICANCE_LEVEL
        and min(count for count, _ in cells) >= MINIMUM_SAMPLE,
    }


def required_sample_size_per_arm(baseline_rate: float, minimum_effect: float) -> Optional[int]:
    """Per-arm sample for 80% power at two-sided alpha 0.05 to detect an absolute change."""
    target = baseline_rate + minimum_effect
    if not 0 < baseline_rate < 1 or not 0 < target < 1 or minimum_effect == 0:
        return None
    pooled = (baseline_rate + target) / 2
    numerator = (
        1.959964 * math.sqrt(2 * pooled * (1 - pooled))
        + 0.841621 * math.sqrt(baseline_rate * (1 - baseline_rate) + target * (1 - target))
    ) ** 2
    return math.ceil(numerator / minimum_effect**2)
