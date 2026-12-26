from datetime import date
from statistics import mean, pstdev
from typing import Optional, Sequence


def detect_rolling_anomalies(
    *,
    days: Sequence[date],
    values: Sequence[Optional[float]],
    detection_start: date,
    rolling_window_days: int,
    minimum_baseline_periods: int,
    z_threshold: float,
) -> tuple[list[dict], list[dict]]:
    if len(days) != len(values):
        raise ValueError("days and values must have equal lengths")
    if rolling_window_days < 1:
        raise ValueError("rolling_window_days must be at least 1")
    if not 1 <= minimum_baseline_periods <= rolling_window_days:
        raise ValueError("minimum_baseline_periods must be within the rolling window")

    points = []
    anomalies = []
    for index, (day, value) in enumerate(zip(days, values)):
        history = [
            historical_value
            for historical_value in values[max(0, index - rolling_window_days):index]
            if historical_value is not None
        ]
        baseline_mean: Optional[float] = None
        is_anomaly = False
        if day >= detection_start and len(history) >= minimum_baseline_periods:
            baseline_mean = mean(history)
            if value is not None:
                deviation = pstdev(history)
                z_score = (value - baseline_mean) / deviation if deviation else None
                is_anomaly = (
                    abs(z_score) >= z_threshold
                    if z_score is not None
                    else value != baseline_mean
                )
                if is_anomaly:
                    anomalies.append(
                        {
                            "day": day,
                            "observed_value": value,
                            "baseline_mean": baseline_mean,
                            "baseline_stddev": deviation,
                            "z_score": z_score,
                            "direction": "increase" if value > baseline_mean else "decrease",
                            "classification": "observed_anomaly",
                            "confirmed_product_issue": False,
                        }
                    )
        points.append(
            {
                "day": day,
                "value": value,
                "baseline_mean": baseline_mean,
                "is_anomaly": is_anomaly,
            }
        )
    return points, anomalies
