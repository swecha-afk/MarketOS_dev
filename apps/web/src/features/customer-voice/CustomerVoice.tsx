import { useState, type FormEvent } from 'react'
import { ErrorNote, Loading, NoProduct } from '../../components/ui'
import { useApi } from '../../components/useApi'
import { day, number, sentence } from '../../lib/format'
import { useProducts } from '../../products/product-context'

interface Feedback {
  id: string
  source: string
  text: string
  submitted_at: string
  is_synthetic: boolean
  sentiment: string
  feature_key: string | null
}
interface FeedbackPage { items: Feedback[]; total: number }
interface Hit { score: number; matched_words: boolean; matched_meaning: boolean; feedback: Feedback }
interface Cluster { id: string; primary_topic: string; dominant_sentiment: string; feedback_count: number; latest_at: string }

const PAGE = 25

export default function CustomerVoice() {
  const { products, productId, loading } = useProducts()
  const [sentiment, setSentiment] = useState('')
  const [topic, setTopic] = useState('')
  const [offset, setOffset] = useState(0)
  const [query, setQuery] = useState('')
  const product = `product_id=${encodeURIComponent(productId)}`
  const filters = `${product}${sentiment ? `&sentiment=${sentiment}` : ''}`
  const page = useApi<FeedbackPage>(productId && !query ? `/feedback?${filters}${topic ? `&topic=${encodeURIComponent(topic)}` : ''}&limit=${PAGE}&offset=${offset}` : null)
  const hits = useApi<Hit[]>(productId && query ? `/feedback/search?${filters}&q=${encodeURIComponent(query)}` : null)
  const clusters = useApi<Cluster[]>(productId ? `/feedback/clusters/list?${product}` : null)
  if (!loading && products.length === 0) return <div className="page"><NoProduct /></div>

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const text = String(new FormData(event.currentTarget).get('q')).trim()
    setQuery(text.length >= 2 ? text : '')
  }

  const rows = query ? hits.data?.map((hit) => hit.feedback) : page.data?.items
  return (
    <div className="page">
      <form className="search-row" onSubmit={search}>
        <input type="search" name="q" aria-label="Search feedback" placeholder="Search by meaning, for example “card was rejected”" maxLength={300}
          onChange={(event) => { if (!event.target.value) setQuery('') }} />
        <select aria-label="Sentiment" value={sentiment} onChange={(event) => { setSentiment(event.target.value); setOffset(0) }}>
          <option value="">Any sentiment</option><option value="negative">Negative</option><option value="neutral">Neutral</option><option value="positive">Positive</option>
        </select>
        <button className="pi-primary">Search</button>
      </form>
      <ErrorNote>{page.error || hits.error || clusters.error}</ErrorNote>
      <div className="voice-layout">
        <section className="card panel"><h3>Topics</h3>
          <ul className="topics">
            <li><button aria-pressed={!topic} onClick={() => { setTopic(''); setOffset(0) }}><span>All topics</span></button></li>
            {clusters.data?.map((cluster) => (
              <li key={cluster.id}><button aria-pressed={topic === cluster.primary_topic} disabled={Boolean(query)} onClick={() => { setTopic(cluster.primary_topic); setOffset(0) }}>
                <span>{sentence(cluster.primary_topic)}</span><small>{number(cluster.feedback_count)}, mostly {cluster.dominant_sentiment}</small></button></li>
            ))}
          </ul>
        </section>
        <section className="card panel"><h3>{query ? `Closest to “${query}”` : 'Feedback'}</h3>
          {!rows ? <Loading>Loading feedback…</Loading> : rows.length === 0 ? <p className="quiet">{query ? 'Nothing close to that was found.' : 'No feedback matches these filters.'}</p> : (
            <ul className="voices">{rows.map((item) => (
              <li key={item.id}><p>{item.text}</p><small><span className={`tone ${item.sentiment}`}>{sentence(item.sentiment)}</span> {sentence(item.source)}, {day(item.submitted_at)}{item.feature_key ? `, ${item.feature_key}` : ''}{item.is_synthetic ? ', synthetic' : ''}</small></li>
            ))}</ul>
          )}
          {!query && page.data && page.data.total > PAGE && (
            <div className="pager"><button disabled={offset === 0} onClick={() => setOffset(offset - PAGE)}>Newer</button>
              <span>{offset + 1}–{Math.min(offset + PAGE, page.data.total)} of {number(page.data.total)}</span>
              <button disabled={offset + PAGE >= page.data.total} onClick={() => setOffset(offset + PAGE)}>Older</button></div>
          )}
        </section>
      </div>
    </div>
  )
}
