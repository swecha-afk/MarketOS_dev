import { LoaderCircle } from 'lucide-react'
import { useState } from 'react'
import { ErrorNote } from '../../components/ui'
import { apiRequest } from '../../lib/api'
import { message, percent, sentence } from '../../lib/format'
import { useProducts } from '../../products/product-context'

interface QualityResult {
  interpreter: string
  summary: Record<string, number>
  cases: Array<{ question: string; intent_correct: boolean; answer_correct: boolean; hypotheses_wrong: string[]; headline: string; latency_ms: number }>
  searches: Array<{ query: string; expected: string; first_relevant_rank: number | null }>
}

const MEASURES: Array<[string, string, string]> = [
  ['intent_accuracy', 'Questions understood', 'Metric, users, release and experiment all match the label'],
  ['answer_accuracy', 'Answers correct', 'The answer states the known result'],
  ['hypothesis_accuracy', 'Explanations judged correctly', 'Verdicts match what was planted in the data'],
  ['citation_coverage', 'Claims with evidence', 'Every claim points to a measurement'],
  ['unsupported_claim_rate', 'Claims not backed by data', 'Lower is better'],
  ['retrieval_hit_rate_at_3', 'Feedback searches answered', 'A relevant quote is in the top three'],
]

export default function Quality() {
  const { products, productId } = useProducts()
  const [result, setResult] = useState<QualityResult | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const isSample = products.find((item) => item.id === productId)?.slug === 'shopease'

  async function run() {
    setBusy(true)
    setError('')
    try {
      setResult(await apiRequest<QualityResult>(`/quality/run?product_id=${encodeURIComponent(productId)}`, { method: 'POST' }))
    } catch (requestError) {
      setError(message(requestError, 'Unable to run the check'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="page">
      <div className="page-head"><div><h2>Does it get the right answer?</h2>
        <p className="section-note">The ShopEase sample contains known problems. This asks 22 questions whose answers are known and scores the replies. The questions were written alongside the product, so expect lower scores on questions phrased in new ways.</p></div>
        <button className="pi-primary" disabled={busy || !isSample} onClick={() => void run()}>{busy ? <><LoaderCircle className="spin" size={15} /> Checking…</> : 'Run the check'}</button>
      </div>
      {!isSample && <p className="notice">Choose the ShopEase sample product to run this. Your own data has no known answers to compare with.</p>}
      <ErrorNote>{error}</ErrorNote>
      {result && (
        <>
          <div className="tiles three">{MEASURES.map(([key, label, detail]) => (
            <article key={key}><span>{label}</span><strong>{percent(result.summary[key], 0)}</strong><small>{detail}</small></article>
          ))}</div>
          <p className="section-note after-tiles">Typical time per question: {result.summary.median_latency_ms.toFixed(0)} ms. Questions were read by {result.interpreter.startsWith('marketos') ? 'the built-in rules' : result.interpreter}.</p>
          <h3 className="block-title">Questions</h3>
          <div className="table-wrap card"><table>
            <thead><tr><th>Question and answer</th><th>Understood</th><th>Answer</th></tr></thead>
            <tbody>{result.cases.map((item) => (
              <tr key={item.question}><td><strong>{item.question}</strong><br />{item.headline}{item.hypotheses_wrong.map((wrong) => <small key={wrong}><br />{sentence(wrong)}</small>)}</td>
                <td>{item.intent_correct ? 'Yes' : 'No'}</td><td>{item.answer_correct ? 'Correct' : 'Wrong'}</td></tr>
            ))}</tbody>
          </table></div>
          <h3 className="block-title">Feedback searches</h3>
          <div className="table-wrap card"><table>
            <thead><tr><th>Search</th><th>Should find</th><th>First match</th></tr></thead>
            <tbody>{result.searches.map((item) => <tr key={item.query}><td>{item.query}</td><td>{sentence(item.expected)}</td><td>{item.first_relevant_rank ? `Result ${item.first_relevant_rank}` : 'Not in the top 5'}</td></tr>)}</tbody>
          </table></div>
        </>
      )}
    </div>
  )
}
