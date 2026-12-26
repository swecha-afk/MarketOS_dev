import type { Report } from '../../lib/types'

const side = (entered: number, converted: number) => ({ entered_users: entered, converted_users: converted, conversion_rate: converted / entered })

export const report: Report = {
  id: 'inv-1',
  created_at: '2026-12-20T10:00:00Z',
  headline: 'Conversion fell from 50.0% to 30.0% after 2.9.0.',
  status: 'completed',
  user_input: { product_id: 'product-1', question: 'Why did checkout conversion decrease?' },
  interpretation: {
    objective: 'x', product_area: 'Checkout', metrics: ['funnel_conversion'], event_names: [], funnel_steps: ['app_opened', 'payment_completed'],
    segments: [{ dimension: 'operating_system', value: 'Android' }], cohorts: [], release_ids: ['r1'], hypotheses: [],
  },
  period: { start_at: '2026-12-01T00:00:00Z', end_at: '2026-12-20T00:00:00Z' },
  period_source: 'model_interpreted',
  evidence: [
    { id: 'E1', source: 'releases', metric: 'release_impact', label: 'Conversion before and after New address form', status: 'observed', reference_ids: ['release:r1'],
      definition: { before: ['2026-12-01T00:00:00Z', '2026-12-10T00:00:00Z'], after: ['2026-12-10T00:00:00Z', '2026-12-20T00:00:00Z'] },
      value: { before: side(200, 100), after: side(200, 60), absolute_change: -0.2, p_value: 0.00004, statistically_significant: true, version: '2.9.0', daily: [] } },
    { id: 'E2', source: 'events', metric: 'step_conversion', label: 'Conversion at each funnel step', status: 'observed', reference_ids: [],
      value: { steps: [{ from_step: 'app_opened', to_step: 'payment_completed', before: side(200, 100), after: side(200, 60), absolute_change: -0.2, p_value: 0.00004, adjusted_p_value: 0.0002, statistically_significant: true }] } },
  ],
  statistical_findings: [],
  clarification_questions: [],
  hypothesis_evaluation: 'performed',
  hypotheses: [
    { kind: 'mix_shift', hypothesis: 'Different users visited.', origin: 'system', verdict: 'contradicted', strength: 'none', causal_status: 'association_only',
      checks: [{ outcome: 'contradicts', statement: 'The mix explains 1% of the change.', evidence_ids: ['E2'] }], missing_evidence: [] },
    { kind: 'release_regression', hypothesis: 'The 2.9.0 release lowered conversion.', origin: 'system', verdict: 'supported', strength: 'strong', causal_status: 'association_only',
      checks: [{ outcome: 'supports', statement: 'Conversion moved after the deployment.', evidence_ids: ['E1'] }], missing_evidence: ['A rollback'] },
  ],
  sufficiency: { level: 'limited', checks: [{ name: 'Sample size', status: 'pass', detail: '200 users on each side.' }] },
  conflicts: ['iOS did not change.'],
  claims: [{ id: 'C1', text: 'The payment step lost the most users.', kind: 'measurement', evidence_ids: ['E2'], supported: true }],
  citations: [{ reference_id: 'feedback_record:1', text: 'The address page keeps rejecting my postcode.', source: 'app_store', submitted_at: '2026-12-15T00:00:00Z', sentiment: 'negative', is_synthetic: true }],
  next_steps: ['Roll back 2.9.0 for a small share of users.'],
  trace: [{ sequence: 1, node: 'validate_and_measure', status: 'completed', detail: 'Measured 2 metrics.', duration_ms: 12 }],
  rating: null,
  limitations: ['Timing alone does not prove cause.'],
}
