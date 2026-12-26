export interface Product { id: string; name: string; slug: string }

export type Verdict = 'supported' | 'contradicted' | 'indeterminate'

export interface Evidence {
  id?: string | null
  source: string
  metric: string
  label: string
  value: Record<string, unknown>
  definition?: Record<string, unknown>
  reference_ids: string[]
  status: 'observed' | 'insufficient_evidence'
}

export interface Hypothesis {
  kind: string
  hypothesis: string
  origin: 'model' | 'system'
  verdict: Verdict
  strength: 'none' | 'weak' | 'moderate' | 'strong'
  causal_status: string
  checks: Array<{ outcome: 'supports' | 'contradicts' | 'inconclusive'; statement: string; evidence_ids: string[] }>
  missing_evidence: string[]
}

export interface Intent {
  objective: string
  product_area: string | null
  metrics: string[]
  event_names: string[]
  funnel_steps: string[]
  segments: Array<{ dimension: string; value: string | null }>
  cohorts: string[]
  release_ids: string[]
  hypotheses: Array<{ hypothesis: string; evidence_to_check: string[] }>
}

export interface Finding {
  event_name: string
  day: string
  observed_value: number
  baseline_mean: number
  z_score: number | null
  direction: 'increase' | 'decrease'
}

export interface Report {
  id?: string | null
  created_at?: string | null
  interpreter?: string | null
  duration_ms?: number | null
  headline?: string | null
  status: 'completed' | 'clarification_required' | 'insufficient_evidence'
  user_input: { product_id: string; question: string }
  interpretation: Intent | null
  period: { start_at: string; end_at: string } | null
  period_source: string | null
  evidence: Evidence[]
  statistical_findings: Finding[]
  clarification_questions: string[]
  hypothesis_evaluation: 'performed' | 'not_performed'
  hypotheses?: Hypothesis[]
  sufficiency?: { level: 'sufficient' | 'limited' | 'insufficient'; checks: Array<{ name: string; status: 'pass' | 'warn' | 'fail'; detail: string }> } | null
  conflicts?: string[]
  claims?: Array<{ id: string; text: string; kind: string; evidence_ids: string[]; supported: boolean }>
  citations?: Array<{ reference_id: string; text: string; source: string; submitted_at: string; sentiment: string; is_synthetic: boolean }>
  next_steps?: string[]
  trace?: Array<{ sequence: number; node: string; status: string; detail: string; duration_ms: number }>
  rating?: 'useful' | 'not_useful' | null
  limitations: string[]
}

export interface InvestigationSummary {
  id: string
  product_id: string
  question: string
  status: Report['status']
  headline: string | null
  duration_ms: number
  rating: string | null
  created_at: string
}
