import pytest

from app.services.statistical_analysis import (
    benjamini_hochberg_adjust,
    bootstrap_uplift_interval,
    chi_square_test,
    difference_in_differences,
    fisher_exact_p_value,
    holm_adjust,
    required_sample_size_per_arm,
    two_proportion_comparison,
    wilson_interval,
)


def test_tiny_samples_are_never_reported_as_significant():
    # Regression: the adequacy label used to be compared with a boolean, so this returned True.
    result = two_proportion_comparison(control_count=4, control_conversions=0, treatment_count=4, treatment_conversions=4)
    assert result["statistically_significant"] is False


def test_large_difference_on_large_samples_is_significant():
    result = two_proportion_comparison(control_count=1000, control_conversions=500, treatment_count=1000, treatment_conversions=400)
    assert result["statistically_significant"] is True
    assert result["absolute_uplift"] == pytest.approx(-0.1)
    assert result["confidence_interval_95"]["upper"] < 0


def test_fisher_matches_the_lady_tasting_tea():
    # Published two-sided value for the 3/1/1/3 table.
    assert fisher_exact_p_value(4, 3, 4, 1) == pytest.approx(0.4857142857, abs=1e-9)
    assert fisher_exact_p_value(10, 5, 10, 5) == pytest.approx(1.0)


def test_chi_square_matches_reference_value():
    # 2x2 without continuity correction: statistic 20.2020, p = 6.97e-06.
    result = chi_square_test([(1000, 500), (1000, 400)])
    assert result["statistic"] == pytest.approx(20.20202, abs=1e-4)
    assert result["p_value"] == pytest.approx(6.9668e-06, rel=1e-3)
    assert result["degrees_of_freedom"] == 1


def test_wilson_interval_stays_inside_zero_and_one():
    interval = wilson_interval(0, 10)
    assert interval["lower"] == pytest.approx(0, abs=1e-12) and interval["upper"] == pytest.approx(0.27753, abs=1e-4)


def test_multiple_comparison_adjustments():
    assert holm_adjust([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06])
    assert benjamini_hochberg_adjust([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.04, 0.04])


def test_bootstrap_is_repeatable_and_brackets_the_estimate():
    arguments = dict(control_count=500, control_conversions=100, treatment_count=500, treatment_conversions=150)
    first = bootstrap_uplift_interval(**arguments)
    assert first == bootstrap_uplift_interval(**arguments)
    assert first["lower"] < 0.1 < first["upper"]


def test_required_sample_size_matches_the_standard_formula():
    # 20% to 25%, 80% power, 5% two-sided: about 1,090 a side.
    assert required_sample_size_per_arm(0.20, 0.05) == pytest.approx(1093, abs=6)
    assert required_sample_size_per_arm(0.20, 0) is None


def test_difference_in_differences_removes_a_shared_change():
    shared = difference_in_differences(
        affected_before=(1000, 500), affected_after=(1000, 400), comparison_before=(1000, 500), comparison_after=(1000, 400))
    assert shared["estimate"] == pytest.approx(0) and not shared["statistically_significant"]
