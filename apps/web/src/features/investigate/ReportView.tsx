import { Check, CircleHelp, Copy, RefreshCw, ThumbsDown, ThumbsUp, Trash2, X } from 'lucide-react'
import { useState } from 'react'
import { apiRequest } from '../../lib/api'
import { dateTime, day, message, sentence, words } from '../../lib/format'
import type { Hypothesis, Report } from '../../lib/types'
import { EvidenceCard, SegmentConversion } from './evidence'
import { toMarkdown } from './markdown'

const VERDICTS = {
  supported: { label: 'Supported', Icon: Check },
  contradicted: { label: 'Contradicted', Icon: X },
  indeterminate: { label: 'Not settled', Icon: CircleHelp },
}
const SUFFICIENCY = { sufficient: 'Enough evidence', limited: 'Limited evidence', insufficient: 'Not enough evidence' }
const ORDER = { supported: 0, indeterminate: 1, contradicted: 2 }

interface Props {
  report: Report
  onRerun?: () => Promise<void>
  onDelete?: () => Promise<void>
}

export function ReportView({ report, onRerun, onDelete }: Props) {
  const [focused, setFocused] = useState('')

  function showEvidence(id: string) {
    setFocused(id)
    const card = document.getElementById(`evidence-${id}`) ?? document.getElementById('evidence-segments')
    card?.scrollIntoView?.({ behavior: 'smooth', block: 'center' })
    card?.focus({ preventScroll: true })
  }

  const cite = (ids: string[]) => ids.map((id) => (
    <button key={id} className="cite" onClick={() => showEvidence(id)} aria-label={`Show evidence ${id}`}>{id}</button>
  ))
  const hypotheses = [...(report.hypotheses ?? [])].sort((left, right) => ORDER[left.verdict] - ORDER[right.verdict])
  const segments = report.evidence.filter((item) => item.metric === 'segment_conversion')
  const cards = report.evidence.filter((item) => item.metric !== 'segment_conversion' || segments.length < 2)
  const intent = report.interpretation
  const proposed = report.hypothesis_evaluation === 'not_performed' ? intent?.hypotheses ?? [] : []
  const claims = report.claims ?? []

  return (
    <div className="report">
      <header className="report-head">
        <p className="report-question">{report.user_input.question}</p>
        <h2>{report.headline ?? (report.status === 'clarification_required' ? 'More detail is needed' : 'Results')}</h2>
        <Scope report={report} />
        <Actions report={report} onRerun={onRerun} onDelete={onDelete} />
      </header>

      {report.clarification_questions.length > 0 && (
        <section className="notice"><h3>To continue</h3><ul>{report.clarification_questions.map((item) => <li key={item}>{item}</li>)}</ul></section>
      )}

      {claims.length > 0 && (claims.length > 1 || claims[0].text !== report.headline) && (
        <section><h3>What the data shows</h3>
          <ul className="claims">{claims.map((claim) => <li key={claim.id}>{claim.text} {cite(claim.evidence_ids)}</li>)}</ul>
        </section>
      )}

      {(report.conflicts?.length ?? 0) > 0 && (
        <section className="notice"><h3>Evidence that conflicts</h3><ul>{report.conflicts!.map((item) => <li key={item}>{item}</li>)}</ul></section>
      )}

      {hypotheses.length > 0 && (
        <section><h3>Possible explanations</h3>
          <p className="section-note">“Supported” means the data fits this explanation. It does not prove the cause.</p>
          <div className="hypotheses">{hypotheses.map((item) => <HypothesisRow key={`${item.kind}-${item.hypothesis}`} item={item} cite={cite} />)}</div>
        </section>
      )}

      {proposed.length > 0 && (
        <section><h3>Explanations suggested by the model, not tested</h3>
          <ul>{proposed.map((item) => <li key={item.hypothesis}>{item.hypothesis}</li>)}</ul>
        </section>
      )}

      {(report.next_steps?.length ?? 0) > 0 && (
        <section><h3>What to do next</h3><ol>{report.next_steps!.map((item) => <li key={item}>{item}</li>)}</ol></section>
      )}

      {(report.citations?.length ?? 0) > 0 && (
        <section><h3>What customers said</h3>
          <div className="quotes">{report.citations!.map((item) => (
            <blockquote key={item.reference_id}><p>{item.text}</p><footer>{sentence(item.source)}, {day(item.submitted_at)}{item.is_synthetic ? ', synthetic' : ''}</footer></blockquote>
          ))}</div>
        </section>
      )}

      {report.sufficiency && (
        <section><h3>{SUFFICIENCY[report.sufficiency.level]}</h3>
          <ul className="checks">{report.sufficiency.checks.map((check) => (
            <li key={check.name}><span className={`check ${check.status}`}>{check.status === 'pass' ? 'OK' : check.status === 'warn' ? 'Caution' : 'Problem'}</span><div><strong>{check.name}</strong> {check.detail}</div></li>
          ))}</ul>
        </section>
      )}

      {report.evidence.length > 0 && (
        <section><h3>Evidence</h3>
          <div className="evidence-list">
            {segments.length >= 2 && (
              <article className="evidence-card" id="evidence-segments" tabIndex={-1}>
                <header><h4>{segments.map((item) => item.id && <span key={item.id} className="evidence-id">{item.id}</span>)}Conversion by {words(String(segments[0].value.dimension))}</h4></header>
                <SegmentConversion items={segments} />
              </article>
            )}
            {cards.map((item, index) => <EvidenceCard key={item.id ?? index} item={item} highlighted={Boolean(item.id) && item.id === focused} />)}
          </div>
        </section>
      )}

      {report.limitations.length > 0 && (
        <section><h3>Limits</h3><ul className="limits">{report.limitations.map((item) => <li key={item}>{item}</li>)}</ul></section>
      )}

      {(report.trace?.length ?? 0) > 0 && (
        <details className="trace"><summary>How this answer was produced</summary>
          <ol>{report.trace!.map((step) => <li key={step.sequence}><strong>{sentence(step.node)}</strong> {step.detail} <small>{step.duration_ms.toFixed(0)} ms</small></li>)}</ol>
        </details>
      )}
    </div>
  )
}

function Scope({ report }: { report: Report }) {
  const intent = report.interpretation
  const definition = report.evidence.find((item) => item.definition?.before)?.definition as { before?: string[]; after?: string[] } | undefined
  const items: Array<[string, string]> = []
  if (intent?.metrics.length) items.push(['Measured', intent.metrics.map(words).join(', ')])
  if (intent?.segments.length) items.push(['Users', intent.segments.map((item) => item.value ? words(item.value) : `by ${words(item.dimension)}`).join(', ')])
  if (definition?.before && definition.after) {
    items.push(['Compared', `${day(definition.before[0])}–${day(definition.before[1])} with ${day(definition.after[0])}–${day(definition.after[1])}`])
  } else if (report.period) {
    items.push(['Period', `${day(report.period.start_at)}–${day(report.period.end_at)}${report.period_source === 'model_interpreted' ? '' : ' (default)'}`])
  }
  if (intent?.funnel_steps.length) items.push(['Funnel', intent.funnel_steps.map(words).join(' → ')])
  if (report.created_at) items.push(['Run', dateTime(report.created_at)])
  if (items.length === 0) return null
  return <dl className="scope">{items.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>
}

function HypothesisRow({ item, cite }: { item: Hypothesis; cite: (ids: string[]) => React.ReactNode }) {
  const { label, Icon } = VERDICTS[item.verdict]
  return (
    <details className="hypothesis" open={item.verdict === 'supported'}>
      <summary>
        <span className={`verdict ${item.verdict}`}><Icon size={14} aria-hidden="true" /> {label}</span>
        <span className="hypothesis-text">{item.hypothesis}</span>
        {item.verdict === 'supported' && <span className="strength">{item.strength} support</span>}
      </summary>
      <ul>{item.checks.map((check, index) => (
        <li key={index}><span className={`mark ${check.outcome}`}>{check.outcome === 'supports' ? 'For' : check.outcome === 'contradicts' ? 'Against' : 'Unclear'}</span><span>{check.statement} {cite(check.evidence_ids)}</span></li>
      ))}</ul>
      {item.missing_evidence.length > 0 && <p><strong>Would help:</strong> {item.missing_evidence.join('; ')}.</p>}
      {item.origin === 'model' && <p>Suggested by the language model, then tested against the data.</p>}
    </details>
  )
}

function Actions({ report, onRerun, onDelete }: Props) {
  const [rating, setRating] = useState(report.rating ?? null)
  const [copied, setCopied] = useState('')
  const [busy, setBusy] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [error, setError] = useState('')
  if (!report.id) return null

  async function attempt(action: () => Promise<void>) {
    setBusy(true)
    setError('')
    try { await action() } catch (requestError) { setError(message(requestError, 'That did not work. Try again.')) } finally { setBusy(false) }
  }

  const rate = (value: 'useful' | 'not_useful') => attempt(async () => {
    const next = rating === value ? null : value
    await apiRequest(`/investigations/${report.id}`, { method: 'PATCH', body: JSON.stringify({ rating: next }) })
    setRating(next)
  })
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(toMarkdown(report))
      setCopied('Copied')
    } catch {
      setCopied('Copying is blocked here')
    }
    window.setTimeout(() => setCopied(''), 2500)
  }

  return (
    <div className="actions">
      <button onClick={() => void copy()}><Copy size={15} /> {copied || 'Copy report'}</button>
      {onRerun && report.interpretation && <button disabled={busy} onClick={() => void attempt(onRerun)}><RefreshCw size={15} className={busy ? 'spin' : ''} /> Run again</button>}
      <button aria-pressed={rating === 'useful'} onClick={() => void rate('useful')}><ThumbsUp size={15} /> Useful</button>
      <button aria-pressed={rating === 'not_useful'} onClick={() => void rate('not_useful')}><ThumbsDown size={15} /> Not useful</button>
      {onDelete && (confirming
        ? <span className="confirm">Delete this report? <button className="danger" disabled={busy} onClick={() => void attempt(onDelete)}>Delete</button><button onClick={() => setConfirming(false)}>Keep</button></span>
        : <button onClick={() => setConfirming(true)}><Trash2 size={15} /> Delete</button>)}
      {error && <p role="alert" className="shell-error">{error}</p>}
    </div>
  )
}

