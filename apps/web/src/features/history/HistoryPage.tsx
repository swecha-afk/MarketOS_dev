import { useDeferredValue, useState } from 'react'
import { Link } from 'react-router-dom'
import { ErrorNote, Loading } from '../../components/ui'
import { useApi } from '../../components/useApi'
import { dateTime } from '../../lib/format'
import type { InvestigationSummary } from '../../lib/types'
import { useProducts } from '../../products/product-context'

const PAGE = 20
const STATUS = { completed: '', clarification_required: 'Needed more detail', insufficient_evidence: 'Not enough data' }

export default function HistoryPage() {
  const { products } = useProducts()
  const [search, setSearch] = useState('')
  const [offset, setOffset] = useState(0)
  const query = useDeferredValue(search.trim())
  const parameters = new URLSearchParams({ limit: String(PAGE), offset: String(offset) })
  if (query) parameters.set('search', query)
  const { data, error } = useApi<{ items: InvestigationSummary[]; total: number }>(`/investigations?${parameters.toString()}`)

  return (
    <div className="page">
      <div className="page-head"><h2>Past investigations</h2>
        <input type="search" aria-label="Search questions" placeholder="Search questions" value={search} onChange={(event) => { setSearch(event.target.value); setOffset(0) }} />
      </div>
      <ErrorNote>{error}</ErrorNote>
      {!data ? !error && <Loading>Loading history…</Loading> : data.items.length === 0 ? (
        <p className="quiet">{query ? 'No question matches that search.' : <>Nothing here yet. <Link to="/">Ask your first question</Link>.</>}</p>
      ) : (
        <ul className="history">{data.items.map((item) => (
          <li key={item.id}><Link to={`/investigations/${item.id}`}>
            <strong>{item.question}</strong>
            <span>{item.headline}</span>
            <small>{dateTime(item.created_at)} · {products.find((product) => product.id === item.product_id)?.name ?? 'Product'}
              {STATUS[item.status] && ` · ${STATUS[item.status]}`}{item.rating && ` · Marked ${item.rating === 'useful' ? 'useful' : 'not useful'}`}</small>
          </Link></li>
        ))}</ul>
      )}
      {data && data.total > PAGE && (
        <div className="pager">
          <button disabled={offset === 0} onClick={() => setOffset(offset - PAGE)}>Newer</button>
          <span>{offset + 1}–{Math.min(offset + PAGE, data.total)} of {data.total}</span>
          <button disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)}>Older</button>
        </div>
      )}
    </div>
  )
}
