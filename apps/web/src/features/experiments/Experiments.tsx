import { useState, type FormEvent } from 'react'
import { ErrorNote, Loading, NoProduct, PageSkeleton } from '../../components/ui'
import { useApi } from '../../components/useApi'
import { apiRequest } from '../../lib/api'
import { day, message, words } from '../../lib/format'
import { useProducts } from '../../products/product-context'
import { ExperimentTable } from '../investigate/evidence'

interface Experiment {
  id: string
  experiment_key: string
  name: string
  hypothesis: string
  status: string
  primary_metric: string
  control_group: string
  treatment_groups: string[]
  start_at: string
  end_at: string | null
}
interface ExperimentReport extends Record<string, unknown> {
  verdict: 'improved' | 'regressed' | 'inconclusive'
  comparisons: Array<{ arm: string; required_sample_per_arm: number | null }>
  correction: string
  is_synthetic: boolean
}
const VERDICT = { improved: 'Improved', regressed: 'Got worse', inconclusive: 'No clear result' }

export default function Experiments() {
  const { products, productId, loading } = useProducts()
  const list = useApi<Experiment[]>(productId ? `/experiments?product_id=${encodeURIComponent(productId)}` : null)
  const [selectedId, setSelectedId] = useState('')
  if (!loading && products.length === 0) return <div className="page"><NoProduct /></div>
  if (list.error) return <div className="page"><ErrorNote>{list.error}</ErrorNote></div>
  if (!list.data) return <PageSkeleton>Loading experiments…</PageSkeleton>
  if (list.data.length === 0) return <div className="page"><p className="quiet">This product has no experiments. Add them through the API.</p></div>
  const selected = list.data.find((item) => item.id === selectedId) ?? list.data[0]
  return (
    <div className="page"><div className="voice-layout">
      <section className="card panel"><h3>Experiments</h3>
        <ul className="topics">{list.data.map((item) => (
          <li key={item.id}><button aria-pressed={item.id === selected.id} onClick={() => setSelectedId(item.id)}><span>{item.name}</span><small>{item.status}, {day(item.start_at)}{item.end_at ? `–${day(item.end_at)}` : ' onwards'}</small></button></li>
        ))}</ul>
      </section>
      <Detail key={selected.id} experiment={selected} />
    </div></div>
  )
}

function Detail({ experiment }: { experiment: Experiment }) {
  const report = useApi<ExperimentReport>(`/experiments/${experiment.id}/report`)
  const [editing, setEditing] = useState(false)
  const needed = report.data?.verdict === 'inconclusive' ? report.data.comparisons.map((item) => item.required_sample_per_arm).filter((item): item is number => item !== null) : []
  return (
    <section className="card panel"><h3>{experiment.name}</h3>
      <p>{experiment.hypothesis}</p>
      {report.loading ? <Loading>Loading results…</Loading> : report.data ? (
        <>
          <p className="verdict-line"><strong>{VERDICT[report.data.verdict]}</strong> on {words(experiment.primary_metric)}{report.data.is_synthetic ? '. These counts are synthetic.' : '.'}</p>
          <ExperimentTable value={report.data} />
          {needed.length > 0 && <p>If the measured difference is real, confirming it needs about {Math.max(...needed).toLocaleString('en-US')} users in each arm.</p>}
          <p className="section-note">Correction for several comparisons: {report.data.correction}.</p>
        </>
      ) : <p className="quiet">{report.error}</p>}
      {editing ? <OutcomeForm experiment={experiment} onSaved={() => { setEditing(false); report.reload() }} /> : <button className="link-button" onClick={() => setEditing(true)}>Record results</button>}
    </section>
  )
}

function OutcomeForm({ experiment, onSaved }: { experiment: Experiment; onSaved: () => void }) {
  const [error, setError] = useState('')
  const arms = [experiment.control_group, ...experiment.treatment_groups]

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    try {
      await apiRequest(`/experiments/${experiment.id}/outcomes`, {
        method: 'PUT',
        body: JSON.stringify({ arms: arms.map((arm, index) => ({ arm, participants: Number(form.get(`n${index}`)), conversions: Number(form.get(`c${index}`)) })) }),
      })
      onSaved()
    } catch (requestError) {
      setError(message(requestError, 'Unable to save the results'))
    }
  }

  return (
    <form className="outcomes" onSubmit={(event) => void submit(event)}>
      <p>Enter totals for each arm. This replaces the counts above.</p>
      {arms.map((arm, index) => (
        <fieldset key={arm}><legend>{words(arm)}</legend>
          <label>Users<input name={`n${index}`} type="number" min={1} required /></label>
          <label>Converted<input name={`c${index}`} type="number" min={0} required /></label></fieldset>
      ))}
      <ErrorNote>{error}</ErrorNote>
      <button className="pi-primary">Save results</button>
    </form>
  )
}
