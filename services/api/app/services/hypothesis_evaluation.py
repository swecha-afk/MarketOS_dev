"""Rule-based hypothesis evaluation, sufficiency, claims and claim verification.

Rules are explicit and deterministic. A hypothesis is:
  contradicted   if a required check points against it;
  supported      if every required check passes and the net support reaches the threshold;
  indeterminate  otherwise, with the missing evidence listed.
"Supported" always means "consistent with the evidence", never "proven cause".
"""

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional, Sequence

from app.schemas import (
    EvidenceSufficiency,
    HypothesisCheck,
    HypothesisEvaluation,
    InvestigationClaim,
    SufficiencyCheck,
)
from app.services.diagnostics import CONFOUNDER_DAYS, DiagnosticFacts, segment_label, step_label
from app.services.statistical_analysis import ADEQUATE_SAMPLE, MINIMUM_SAMPLE, required_sample_size_per_arm


def pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def points(value: float) -> str:
    return f"{value * 100:+.1f} points".replace("-", "−")


def sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


def p_text(value: float) -> str:
    return "p < 0.001" if value < 0.001 else f"p = {value:.3f}"


def funnel_name(steps: Sequence[str]) -> str:
    if steps[-1] == "payment_failed":
        return "Payment failure rate"
    if steps[-1] == "payment_completed":
        return {"payment_initiated": "Payment completion", "search_performed": "Search-to-purchase conversion"}.get(
            steps[0], "Checkout conversion")
    if steps[-1] == "onboarding_completed":
        return "Onboarding completion"
    return f"{step_label(steps[0]).capitalize()} to {step_label(steps[-1])} conversion"


@dataclass
class _Rule:
    kind: str
    text: str
    required: list[HypothesisCheck] = field(default_factory=list)
    optional: list[tuple[int, HypothesisCheck]] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    threshold: int = 2

    def need(self, outcome: str, statement: str, *evidence: Optional[str]) -> None:
        self.required.append(_check(outcome, statement, evidence))

    def weigh(self, outcome: str, statement: str, *evidence: Optional[str], weight: int = 1) -> None:
        self.optional.append((weight, _check(outcome, statement, evidence)))


def _check(outcome: str, statement: str, evidence: Sequence[Optional[str]]) -> HypothesisCheck:
    return HypothesisCheck(outcome=outcome, statement=statement, evidence_ids=[item for item in evidence if item])


def _score(rule: _Rule) -> int:
    total = sum(2 for check in rule.required if check.outcome == "supports")
    for weight, check in rule.optional:
        total += weight if check.outcome == "supports" else -weight if check.outcome == "contradicts" else 0
    return total


def _finish(rule: _Rule, origin: str = "system") -> HypothesisEvaluation:
    outcomes = {check.outcome for check in rule.required}
    score = _score(rule)
    if "contradicts" in outcomes:
        verdict, strength = "contradicted", "none"
    elif not rule.required or "inconclusive" in outcomes or score < rule.threshold:
        verdict, strength = "indeterminate", "none"
    else:
        verdict = "supported"
        strength = "strong" if score >= rule.threshold + 3 else "moderate" if score >= rule.threshold + 1 else "weak"
    return HypothesisEvaluation(
        kind=rule.kind, hypothesis=rule.text, origin=origin, verdict=verdict, strength=strength,
        checks=[*rule.required, *(check for _, check in rule.optional)], missing_evidence=rule.missing,
    )


def _moved(change: Optional[dict[str, Any]], sign: int) -> Optional[bool]:
    """True/False when the data can answer, None when the sample can't."""
    if change is None or min(change["before"]["entered_users"], change["after"]["entered_users"]) < MINIMUM_SAMPLE:
        return None
    return change["statistically_significant"] and change["absolute_change"] * sign > 0


def _adequate(change: Optional[dict[str, Any]]) -> bool:
    return bool(change) and min(change["before"]["entered_users"], change["after"]["entered_users"]) >= ADEQUATE_SAMPLE


def assess_sufficiency(facts: DiagnosticFacts) -> EvidenceSufficiency:
    checks = []
    before = facts.primary["before"]["entered_users"] if facts.primary else 0
    after = facts.primary["after"]["entered_users"] if facts.primary else 0
    smallest = min(before, after)
    status = "pass" if smallest >= ADEQUATE_SAMPLE else "warn" if smallest >= MINIMUM_SAMPLE else "fail"
    checks.append(SufficiencyCheck(
        name="Sample size", status=status,
        detail=f"{before:,} users before and {after:,} after. {ADEQUATE_SAMPLE}+ on each side is preferred, {MINIMUM_SAMPLE} is the minimum.",
    ))
    broken = facts.tracking.get("silent_days") or facts.tracking.get("vanished_events")
    checks.append(SufficiencyCheck(
        name="Tracking continuity", status="fail" if facts.tracking.get("vanished_events") else "warn" if broken else "pass",
        detail=(
            f"Events that stopped arriving: {', '.join(facts.tracking['vanished_events'])}." if facts.tracking.get("vanished_events")
            else f"{len(facts.tracking['silent_days'])} day(s) with no funnel events." if broken
            else "Every funnel event kept arriving throughout the period."
        ),
    ))
    if facts.filters:
        share = facts.missing_dimension_share
        checks.append(SufficiencyCheck(
            name="Segment coverage", status="pass" if share < 0.05 else "warn" if share < 0.3 else "fail",
            detail=f"{pct(share)} of users have no value for the selected segment.",
        ))
    close = [d for d in facts.other_deployments if abs(d["days_from_boundary"]) <= CONFOUNDER_DAYS]
    checks.append(SufficiencyCheck(
        name="Competing changes", status="warn" if close else "pass",
        detail=(
            f"{len(close)} other production deployment(s) within {CONFOUNDER_DAYS} days: "
            + ", ".join(d["version"] for d in close) + "." if close
            else f"No other production deployment within {CONFOUNDER_DAYS} days."
        ),
    ))
    if facts.feedback is None:
        checks.append(SufficiencyCheck(name="Customer feedback", status="warn", detail="No feedback was recorded in this period."))
    else:
        total = facts.feedback["after"]["total_records"]
        checks.append(SufficiencyCheck(
            name="Customer feedback", status="pass" if total >= 10 else "warn",
            detail=f"{total} feedback records after the change.",
        ))
    statuses = {check.status for check in checks}
    level = "insufficient" if checks[0].status == "fail" else "limited" if (
        "fail" in statuses or checks[0].status == "warn") else "sufficient"
    return EvidenceSufficiency(level=level, checks=checks)


def _release_rule(facts: DiagnosticFacts, moved: Optional[bool]) -> Optional[_Rule]:
    if facts.release is None:
        return None
    sign, ids, primary = facts.sign, facts.ids, facts.primary
    word = "raised" if sign > 0 else "lowered"
    name = f"{facts.release.name} ({facts.release.version})"
    rule = _Rule("release_change", f"{name} {word} {funnel_name(facts.steps).lower()} for {segment_label(facts.filters)}", threshold=4)
    if moved is None:
        rule.need("inconclusive", "Too few users on one side of the deployment to compare.", ids.get("primary"))
        rule.missing.append("More users in the before and after windows")
    elif moved:
        rule.need("supports", f"Conversion moved from {pct(primary['before']['conversion_rate'])} to "
                  f"{pct(primary['after']['conversion_rate'])} after the deployment ({p_text(primary['p_value'])}).", ids["primary"])
    else:
        rule.need("contradicts" if _adequate(primary) else "inconclusive",
                  f"No significant change in the expected direction after the deployment "
                  f"({pct(primary['before']['conversion_rate'])} to {pct(primary['after']['conversion_rate'])}, {p_text(primary['p_value'])}).",
                  ids["primary"])
    if moved:
        prior = _moved(facts.placebo, sign)
        if prior is None:
            rule.weigh("inconclusive", "Not enough earlier data to check whether the change was already under way.", ids.get("placebo"))
            rule.missing.append("A longer history before the release")
        elif prior:
            rule.weigh("contradicts", "Conversion was already moving the same way before the deployment.", ids["placebo"], weight=2)
        else:
            rule.weigh("supports", "There was no similar movement in the window before the deployment.", ids["placebo"])
        if facts.filters:
            if facts.did is None:
                rule.weigh("inconclusive", "No comparison group is available.")
            elif facts.did["statistically_significant"] and facts.did["estimate"] * sign > 0:
                rule.weigh("supports", f"{sentence(segment_label(facts.filters))} moved {points(facts.did['estimate'])} more than everyone else "
                           f"({p_text(facts.did['p_value'])}).", ids["did"])
            else:
                rule.weigh("inconclusive", "The change is not clearly different from what other users experienced, "
                           "so a product-wide cause remains possible.", ids["did"])
        context = facts.release_context or {}
        if facts.worst_step is None:
            rule.weigh("inconclusive", "No single funnel step stands out, so the release contents can't be matched to a step.", ids.get("steps"))
        elif context.get("relevant_pull_requests") or context.get("relevant_features"):
            numbers = ", ".join(f"#{n}" for n in context["relevant_pull_requests"]) or ", ".join(context["relevant_features"])
            rule.weigh("supports", f"The release changed the area where users are lost, {step_label(facts.worst_step['to_step'])} ({numbers}).",
                       ids.get("release"), ids.get("steps"))
        elif not context.get("features") and not context.get("pull_requests"):
            rule.weigh("inconclusive", "No features or pull requests are linked to this release, so its contents can't be checked.", ids.get("release"))
            rule.missing.append("The features and pull requests in the release")
        else:
            rule.weigh("contradicts", f"Nothing recorded in this release touches {step_label(facts.worst_step['to_step'])}, where the change happened.",
                       ids.get("release"), ids.get("steps"))
        if context.get("platform_touched") is False:
            rule.weigh("contradicts", f"The release's changes are not recorded as affecting {facts.filters['operating_system']}.", ids.get("release"))
        if facts.shift:
            matched = any(d["release_id"] == facts.release.id for d in facts.shift["deployments_nearby"])
            rule.weigh("supports" if matched else "inconclusive",
                       f"The daily series shifts most on {facts.shift['day']}, "
                       + ("within two days of the deployment." if matched else "which is not close to the deployment."), ids["shift"])
        _feedback_check(rule, facts)
        close = [d for d in facts.other_deployments if abs(d["days_from_boundary"]) <= CONFOUNDER_DAYS]
        if close:
            rule.weigh("contradicts", f"{', '.join(d['version'] for d in close)} also reached production within "
                       f"{CONFOUNDER_DAYS} days, so the two can't be separated.", ids.get("other_deployments"))
    rule.missing.append("A controlled comparison (rollback, holdout or A/B test) to establish cause")
    return rule


def _feedback_check(rule: _Rule, facts: DiagnosticFacts) -> None:
    data = facts.feedback
    if data is None or data["p_value"] is None:
        rule.weigh("inconclusive", "No customer feedback on both sides of the change.", facts.ids.get("feedback"))
        rule.missing.append("Customer feedback covering both periods")
        return
    before, after = data["before"], data["after"]
    rising = after["related_negative_share"] > before["related_negative_share"] and data["p_value"] < 0.05
    if facts.sign > 0 and facts.steps[-1] != "payment_failed":
        return
    rule.weigh(
        "supports" if rising else "inconclusive",
        f"Negative feedback about this step went from {before['related_negative']} of {before['total_records']} records to "
        f"{after['related_negative']} of {after['total_records']}"
        + (f" ({p_text(data['p_value'])})." if rising else ", which is not a clear rise."), facts.ids["feedback"])


def _segment_rule(facts: DiagnosticFacts, moved: Optional[bool]) -> _Rule:
    sign, ids = facts.sign, facts.ids
    top = next((s for s in facts.segments if s["versus_rest"] * sign > 0), None)
    if facts.filters:
        rule = _Rule("segment_concentration", f"The change is concentrated in {segment_label(facts.filters)}")
        if facts.did is None or facts.did["sample_size_adequacy"].startswith("insufficient"):
            rule.need("inconclusive", "Too few users in the segment or its comparison group.", ids.get("did"))
            rule.missing.append("More users in the segment and comparison group")
        elif facts.did["statistically_significant"] and facts.did["estimate"] * sign > 0:
            rule.need("supports", f"{sentence(segment_label(facts.filters))} changed by {points(facts.did['affected_change'])}; everyone else by "
                      f"{points(facts.did['comparison_change'])} ({p_text(facts.did['p_value'])}).", ids["did"])
        else:
            rule.need("contradicts" if facts.did["sample_size_adequacy"].startswith("adequate") else "inconclusive",
                      f"{sentence(segment_label(facts.filters))} changed by {points(facts.did['affected_change'])} and everyone else by "
                      f"{points(facts.did['comparison_change'])}, which is not a clear difference.", ids["did"])
    else:
        label = f"{top['dimension'].replace('_', ' ')} = {top['value']}" if top else "one segment"
        rule = _Rule("segment_concentration", f"The change is concentrated in {label}")
        if top is None:
            rule.need("inconclusive", "No segment has enough users to compare.", ids.get("segments"))
            rule.missing.append("Enough users per segment (30 in every group)")
        elif top["statistically_significant"]:
            rule.need("supports", f"{label} changed {points(top['versus_rest'])} more than other users "
                      f"(adjusted {p_text(top['adjusted_p_value'])}).", ids["segments"])
        else:
            rule.need("contradicts" if moved and top["p_value"] > 0.2 else "inconclusive",
                      f"After correcting for {len(facts.segments)} comparisons, no segment differs reliably from the rest.", ids["segments"])
    if top and facts.filters and top["statistically_significant"]:
        rule.weigh("supports", f"Within this group, {top['dimension'].replace('_', ' ')} = {top['value']} moved most.", ids["segments"])
    return rule


def evaluate_hypotheses(
    facts: DiagnosticFacts, proposed: Sequence[str] = ()
) -> list[HypothesisEvaluation]:
    sign, ids, primary = facts.sign, facts.ids, facts.primary
    moved = _moved(primary, sign)
    rules = [rule for rule in (_release_rule(facts, moved), _segment_rule(facts, moved)) if rule]

    if len(facts.steps) > 2:
        worst = facts.worst_step
        rule = _Rule("funnel_step", f"Users are being {'lost' if sign < 0 else 'helped'} at one step: "
                     + (f"{step_label(worst['from_step'])} to {step_label(worst['to_step'])}" if worst else "not yet identified"))
        if worst:
            rule.need("supports", f"{step_label(worst['from_step']).capitalize()} to {step_label(worst['to_step'])} went from "
                      f"{pct(worst['before']['conversion_rate'])} to {pct(worst['after']['conversion_rate'])} "
                      f"(adjusted {p_text(worst['adjusted_p_value'])}).", ids["steps"])
            _feedback_check(rule, facts)
        else:
            rule.need("contradicts" if moved is False and _adequate(primary) else "inconclusive",
                      "No individual step changed significantly after correcting for multiple steps.", ids.get("steps"))
        rules.append(rule)

    if facts.steps[-1] != "payment_failed":
        rule = _Rule("payment_failures", "Payment failures increased" if sign < 0 else "Payment failures decreased")
        if not facts.payment_available:
            rule.need("inconclusive", "This product doesn't record both payment_initiated and payment_failed.")
            rule.missing.append("payment_initiated and payment_failed events")
        elif facts.payment is None:
            rule.need("inconclusive", "No users started a payment in one of the windows.")
        else:
            payment = facts.payment
            text = (f"Failures affected {pct(payment['before']['conversion_rate'])} of paying users before and "
                    f"{pct(payment['after']['conversion_rate'])} after ({p_text(payment['p_value'])}).")
            state = _moved(payment, -sign)
            rule.need("supports" if state else "inconclusive" if state is None or not _adequate(payment) and payment["absolute_change"] * -sign > 0.03
                      else "contradicts", text, ids["payment"])
            if state is None:
                rule.missing.append("More users reaching payment")
        rules.append(rule)

    rule = _Rule("traffic_mix", "The mix of visitors changed, rather than how any group behaves")
    if not moved or facts.mix is None:
        rule.need("inconclusive" if facts.mix is None or moved is None else "contradicts",
                  "There is no significant overall change for a traffic shift to explain." if moved is False
                  else "Too few users to separate traffic mix from behaviour.", ids.get("mix"), ids.get("primary"))
    else:
        share = facts.mix["share_of_change"]
        text = (f"At most {pct(max(share, 0))} of the change comes from traffic mix "
                f"(largest for {facts.mix['dimension'].replace('_', ' ')}); the rest is behaviour within groups.")
        rule.need("supports" if share >= 0.5 else "contradicts" if share < 0.2 else "inconclusive", text, ids["mix"])
    rules.append(rule)

    rule = _Rule("existing_trend", "The metric was already moving this way before the change")
    prior = _moved(facts.placebo, sign)
    if facts.placebo is None:
        rule.need("inconclusive", "There is no earlier window to compare.")
        rule.missing.append("A longer history before the change")
    else:
        rule.need("supports" if prior else "contradicts" if prior is False and _adequate(facts.placebo) else "inconclusive",
                  f"One window earlier, conversion went from {pct(facts.placebo['before']['conversion_rate'])} to "
                  f"{pct(facts.placebo['after']['conversion_rate'])} ({p_text(facts.placebo['p_value'])}).", ids["placebo"])
    rules.append(rule)

    rule = _Rule("tracking_gap", "Event tracking broke, so the metric only appears to have changed")
    volume = facts.tracking.get("entry_volume_change")
    if facts.tracking.get("vanished_events") or facts.tracking.get("silent_days"):
        broken = facts.tracking["vanished_events"] or facts.tracking["silent_days"]
        rule.need("supports", f"Tracking gaps were found: {', '.join(broken[:5])}.", ids["tracking"])
    elif volume is None:
        rule.need("inconclusive", "There is no earlier event volume to compare.", ids["tracking"])
    elif volume < -0.5:
        rule.need("inconclusive", f"Funnel entries fell {pct(-volume)} per day, which could be a tracking fault.", ids["tracking"])
        rule.missing.append("Server-side order counts to cross-check event tracking")
    else:
        rule.need("contradicts", "Every funnel event kept arriving daily, with entry volume at "
                  f"{facts.tracking['entries_per_day_before']} per day before and {facts.tracking['entries_per_day_after']} after.",
                  ids["tracking"])
    rules.append(rule)

    rule = _Rule("experiment_exposure", "A live experiment changed the experience")
    harmful = [
        (item, effect) for item in facts.experiments for effect in item["effects"]
        if effect["statistically_significant"] and effect["absolute_change"] * sign > 0
    ]
    if not facts.experiments:
        rule.need("contradicts", "No experiment was live after the change.", ids["experiments"])
    elif harmful:
        item, effect = harmful[0]
        rule.need("supports", f"{item['name']} moved {item['primary_metric'].replace('_', ' ')} by {points(effect['absolute_change'])} "
                  f"in its treatment arm ({p_text(effect['p_value'])}).", ids["experiments"])
        rule.weigh("supports" if item["started_after_boundary"] else "inconclusive",
                   "It started around the time of the change." if item["started_after_boundary"]
                   else "It was already running before the change.", ids["experiments"])
        rule.threshold = 3
    else:
        rule.need("inconclusive", f"{len(facts.experiments)} experiment(s) overlap: "
                  + ", ".join(item["name"] for item in facts.experiments[:3])
                  + ". None has a recorded significant effect in this direction.", ids["experiments"])
        rule.missing.append("Outcomes for the overlapping experiments, split by exposure")
    rules.append(rule)

    # Match model-proposed hypotheses to testable kinds; never pretend to test the others.
    by_kind = {rule.kind: rule for rule in rules}
    origins: dict[str, str] = {}
    unmatched = []
    for text in proposed:
        kind = classify_hypothesis(text)
        if kind in by_kind and kind not in origins:
            origins[kind] = "model"
        elif kind not in by_kind:
            unmatched.append(HypothesisEvaluation(
                kind="unmapped", hypothesis=text, origin="model", verdict="indeterminate", strength="none",
                checks=[HypothesisCheck(outcome="inconclusive", statement="No deterministic check covers this hypothesis yet.")],
                missing_evidence=["A measurable prediction for this hypothesis"],
            ))
    scores = {rule.kind: _score(rule) for rule in rules}
    evaluated = [_finish(rule, origins.get(rule.kind, "system")) for rule in rules]
    order = {"supported": 0, "indeterminate": 1, "contradicted": 2}
    evaluated.sort(key=lambda item: (order[item.verdict], -scores[item.kind]))
    return evaluated + unmatched


def classify_hypothesis(text: str) -> str:
    lowered = text.lower()
    for kind, pattern in (
        ("tracking_gap", r"track|instrument|logging|analytics bug|data (quality|loss|gap)"),
        ("experiment_exposure", r"experiment|a/b|variant"),
        ("traffic_mix", r"traffic|mix|campaign|acquisition|audience|quality of (users|visitors)"),
        ("payment_failures", r"payment.{0,20}(fail|error|declin)|gateway|provider outage"),
        ("existing_trend", r"season|already|trend|holiday|pre-existing"),
        ("release_change", r"release|deploy|version|update|regression|introduced"),
        ("segment_concentration", r"android|ios|segment|platform|first-time|new users|returning|country|device"),
        ("funnel_step", r"address|cart|checkout|step|form|friction|payment"),
    ):
        if re.search(pattern, lowered):
            return kind
    return "unmapped"


def find_conflicts(evaluated: Sequence[HypothesisEvaluation], facts: DiagnosticFacts) -> list[str]:
    conflicts = []
    for item in evaluated:
        if item.verdict == "supported":
            against = [check for check in item.checks if check.outcome == "contradicts"]
            conflicts.extend(f"“{item.hypothesis}” is supported overall, but: {check.statement}" for check in against)
    supported = {item.kind for item in evaluated if item.verdict == "supported"}
    if {"release_change", "existing_trend"} <= supported:
        conflicts.append("Both the release and an earlier trend fit the data. They can't be separated from this evidence alone.")
    if {"release_change", "experiment_exposure"} <= supported:
        conflicts.append("A release and a live experiment both fit the timing.")
    if "tracking_gap" in supported and len(supported) > 1:
        conflicts.append("Tracking gaps overlap the change, so other supported explanations may be artefacts.")
    return conflicts


def build_claims(facts: DiagnosticFacts, evaluated: Sequence[HypothesisEvaluation]) -> list[InvestigationClaim]:
    claims: list[tuple[str, str, list[str]]] = []
    primary = facts.primary
    if primary:
        interval = primary["confidence_interval_95"]
        claims.append((
            "statistical",
            f"{funnel_name(facts.steps)} for {segment_label(facts.filters)} went from {pct(primary['before']['conversion_rate'])} "
            f"({primary['before']['converted_users']:,} of {primary['before']['entered_users']:,}) to "
            f"{pct(primary['after']['conversion_rate'])} ({primary['after']['converted_users']:,} of {primary['after']['entered_users']:,}). "
            f"The 95% interval for the change is {points(interval['lower'])} to {points(interval['upper'])}.",
            [facts.ids["primary"]],
        ))
    for item in evaluated:
        if item.verdict != "supported":
            continue
        for check in item.checks:
            if check.outcome == "supports" and check.evidence_ids:
                claims.append(("hypothesis", check.statement, check.evidence_ids))
    # One claim per set of evidence: hypotheses often restate the same measurement.
    unique: dict[tuple[str, ...], tuple[str, str, list[str]]] = {}
    for claim in claims:
        unique.setdefault(tuple(sorted(claim[2])), claim)
    evidence = {item["id"]: item for item in facts.evidence}
    return [
        InvestigationClaim(
            id=f"C{index}", kind=kind, text=text, evidence_ids=ids, supported=claim_is_supported(text, [evidence[i] for i in ids]),
        )
        for index, (kind, text, ids) in enumerate(unique.values(), start=1)
    ]


def _numbers_in(value: Any, found: set[str], strings: list[str]) -> None:
    if isinstance(value, dict):
        for name, item in value.items():
            strings.append(str(name))
            _numbers_in(item, found, strings)
    elif isinstance(value, (list, tuple)):
        found.add(str(len(value)))
        for item in value:
            _numbers_in(item, found, strings)
    elif isinstance(value, bool) or value is None:
        return
    elif isinstance(value, (int, float)):
        number = abs(value)
        found.update({f"{number:.0f}", f"{number:.1f}", f"{number:.3f}", f"{number * 100:.1f}", f"{number:g}"})
    elif isinstance(value, (str, datetime)):
        strings.append(str(value))


def claim_is_supported(text: str, evidence: Sequence[dict[str, Any]]) -> bool:
    """Every number in a claim must be present in, or a standard rounding of, its cited evidence."""
    if not evidence:
        return False
    found: set[str] = set()
    strings: list[str] = []
    for item in evidence:
        _numbers_in(item["value"], found, strings)
        _numbers_in(item.get("definition", {}), found, strings)
        strings.append(item["label"])
    corpus = " ".join(strings)
    found.update(re.findall(r"\d+(?:\.\d+)*", corpus))
    checked = re.sub(r"p < 0\.001|95% interval|\b\d{4}-\d{2}-\d{2}\b", lambda m: m[0] if m[0][:4].isdigit() and m[0] not in corpus else " ", text)
    return all(number in found for number in re.findall(r"\d+(?:\.\d+)*", checked.replace(",", "")))


def build_headline(
    facts: DiagnosticFacts, evaluated: Sequence[HypothesisEvaluation], sufficiency: EvidenceSufficiency
) -> str:
    name, who, primary = funnel_name(facts.steps), segment_label(facts.filters), facts.primary
    when = f"after {facts.release.name} ({facts.release.version})" if facts.release else "between the two periods"
    if primary is None or sufficiency.level == "insufficient":
        return f"There isn't enough data to say whether {name.lower()} for {who} changed {when}."
    rates = f"from {pct(primary['before']['conversion_rate'])} to {pct(primary['after']['conversion_rate'])}"
    expected = "drop" if facts.sign < 0 else "rise"
    if not _moved(primary, facts.sign):
        if primary["statistically_significant"]:
            return f"The data shows the opposite: {name.lower()} for {who} went {rates} {when}, not a {expected}."
        text = f"The data doesn't show a significant {expected} in {name.lower()} for {who} {when} ({rates}, {p_text(primary['p_value'])})."
        worst = facts.worst_step
        if facts.sign < 0 and worst and any(item.kind == "funnel_step" and item.verdict == "supported" for item in evaluated):
            text += (f" One step did get worse, though: {step_label(worst['from_step'])} to {step_label(worst['to_step'])}, "
                     f"from {pct(worst['before']['conversion_rate'])} to {pct(worst['after']['conversion_rate'])}.")
        return text
    verb = "fell" if facts.sign < 0 else "rose"
    return f"{name} for {who} {verb} {rates} {when}."


def build_next_steps(
    facts: DiagnosticFacts, evaluated: Sequence[HypothesisEvaluation], sufficiency: EvidenceSufficiency
) -> list[str]:
    steps: list[str] = []
    supported = {item.kind: item for item in evaluated if item.verdict == "supported"}
    primary = facts.primary
    if sufficiency.level != "sufficient" and primary and 0 < primary["before"]["conversion_rate"] < 1:
        rate = primary["before"]["conversion_rate"]
        needed = required_sample_size_per_arm(rate, facts.sign * min(0.05, rate / 2, (1 - rate) / 2))
        if needed:
            steps.append(f"Collect more data. About {needed:,} users per side are needed to detect a 5-point change reliably.")
    if "tracking_gap" in supported:
        steps.append("Check event tracking against server-side records before acting on any other explanation.")
    if "release_change" in supported and facts.release:
        context = facts.release_context or {}
        pulls = context.get("relevant_pull_requests")
        if pulls:
            steps.append(f"Review {', '.join('#' + str(n) for n in pulls)} in {facts.release.version} with the owning team.")
        verb = "Roll back or feature-flag" if facts.sign < 0 else "Hold back"
        steps.append(f"{verb} {facts.release.version} for a random share of {segment_label(facts.filters)} and compare. That is what would establish cause.")
    if "funnel_step" in supported and facts.worst_step:
        steps.append(f"Watch session recordings of users who reach {step_label(facts.worst_step['from_step'])} and don't continue.")
    if "payment_failures" in supported or facts.steps[-1] == "payment_failed" and _moved(primary, facts.sign):
        steps.append("Break payment_failed down by provider and error code, and ask the provider about incidents.")
    if "traffic_mix" in supported and facts.mix:
        steps.append(f"Compare {facts.mix['dimension'].replace('_', ' ')} volumes with marketing activity in the same period.")
    if facts.citations:
        steps.append("Read the cited feedback and contact those customers for detail.")
    for item in evaluated:
        if item.verdict == "indeterminate":
            steps.extend(f"To test “{item.hypothesis}”, gather: {need[0].lower() + need[1:]}." for need in item.missing_evidence[:1])
    if not steps:
        steps.append("No action is indicated by this evidence. Keep monitoring the metric.")
    return list(dict.fromkeys(steps))[:7]
