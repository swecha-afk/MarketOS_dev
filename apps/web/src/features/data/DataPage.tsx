import { useState, type FormEvent } from 'react'
import { ErrorNote } from '../../components/ui'
import { useApi } from '../../components/useApi'
import { apiRequest } from '../../lib/api'
import { inBrowserDemo } from '../../lib/env'
import { dateTime, message, number, sentence } from '../../lib/format'
import type { Product } from '../../lib/types'
import { useProducts } from '../../products/product-context'

interface ApiKey { id: string; name: string; prefix: string; created_at: string; last_used_at: string | null; revoked_at: string | null }
interface AuditEntry { id: string; action: string; detail: Record<string, unknown>; created_at: string }
interface ImportResult { rows: number; inserted: number; duplicates: number; rejected: number; errors: string[] }

export default function DataPage() {
  const { products, productId, reload } = useProducts()
  const product = products.find((item) => item.id === productId)
  const audit = useApi<AuditEntry[]>('/audit-log?limit=20')
  const changed = audit.reload
  return (
    <div className="page data-page">
      <Products products={products} reload={async (id) => { await reload(id); changed() }} />
      {product && <CsvImport key={product.id} product={product} onDone={changed} />}
      <ApiKeys productId={productId} onChange={changed} />
      {inBrowserDemo ? (
        <section className="card panel"><h3>Releases from GitHub</h3><p>Not available in this browser demo, because the page can't reach GitHub. It works when MarketOS runs on a server.</p></section>
      ) : product && <GitHub key={`github-${product.id}`} product={product} onDone={changed} />}
      <section className="card panel"><h3>Recent activity</h3>
        {audit.data?.length ? (
          <ul className="activity">{audit.data.map((item) => (
            <li key={item.id}><span>{sentence(item.action.replace('.', ' '))}</span><small>{Object.entries(item.detail).filter(([name]) => !name.endsWith('_id')).map(([name, value]) => `${name.replaceAll('_', ' ')}: ${String(value)}`).join(', ')}</small><time>{dateTime(item.created_at)}</time></li>
          ))}</ul>
        ) : <p className="quiet">Nothing recorded yet.</p>}
      </section>
    </div>
  )
}

function Products({ products, reload }: { products: Product[]; reload: (id?: string) => Promise<void> }) {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const hasSample = products.some((item) => item.slug === 'shopease')

  async function attempt(action: () => Promise<string>) {
    setBusy(true)
    setError('')
    try { await reload(await action()) } catch (requestError) { setError(message(requestError, 'Unable to add the product')) } finally { setBusy(false) }
  }

  function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const name = String(new FormData(form).get('name')).trim()
    const slug = name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '')
    void attempt(async () => {
      const product = await apiRequest<Product>('/products', { method: 'POST', body: JSON.stringify({ name, slug }) })
      form.reset()
      return product.id
    })
  }

  return (
    <section className="card panel"><h3>Products</h3>
      <p>{products.length ? products.map((item) => item.name).join(', ') : 'No products yet.'}</p>
      <form className="inline-form" onSubmit={create}>
        <label>New product name<input name="name" minLength={2} maxLength={100} required /></label>
        <button disabled={busy}>Add product</button>
        {!hasSample && <button type="button" disabled={busy} onClick={() => void attempt(async () => (await apiRequest<{ product_id: string }>('/demo/seed', { method: 'POST' })).product_id)}>{busy ? 'Working…' : 'Load the ShopEase sample'}</button>}
      </form>
      <ErrorNote>{error}</ErrorNote>
    </section>
  )
}

function CsvImport({ product, onDone }: { product: Product; onDone: () => void }) {
  const [kind, setKind] = useState<'events' | 'feedback'>('events')
  const [result, setResult] = useState<ImportResult | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const file = new FormData(event.currentTarget).get('file')
    if (!(file instanceof File)) return
    setBusy(true)
    setError('')
    setResult(null)
    try {
      if (file.size > 7_500_000) throw new Error('The file is larger than 7.5 MB. Split it into smaller files.')
      setResult(await apiRequest<ImportResult>(`/imports/csv?product_id=${encodeURIComponent(product.id)}`, { method: 'POST', body: JSON.stringify({ kind, content: await file.text() }) }))
      onDone()
    } catch (requestError) {
      setError(message(requestError, 'Unable to import the file'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card panel"><h3>Import a CSV into {product.name}</h3>
      <p>{kind === 'events'
        ? <>Needs <code>event_name</code>, <code>event_timestamp</code>, <code>session_id</code> and either <code>user_id</code> or <code>anonymous_id</code>. Other columns are kept.</>
        : <>Needs <code>text</code> and <code>submitted_at</code>. <code>source</code> is optional.</>} Times without a time zone are read as UTC. Importing the same file twice adds nothing.</p>
      <form className="inline-form" onSubmit={(event) => void submit(event)}>
        <label>Contents<select value={kind} onChange={(event) => setKind(event.target.value as 'events' | 'feedback')}><option value="events">Events</option><option value="feedback">Customer feedback</option></select></label>
        <label>File<input type="file" name="file" accept=".csv,text/csv" required /></label>
        <button disabled={busy}>{busy ? 'Importing…' : 'Import'}</button>
      </form>
      <ErrorNote>{error}</ErrorNote>
      {result && <div role="status"><p>Added {number(result.inserted)} of {number(result.rows)} rows. {result.duplicates > 0 && `${number(result.duplicates)} were already there. `}{result.rejected > 0 && `${number(result.rejected)} could not be read.`}</p>
        {result.errors.length > 0 && <ul>{result.errors.map((item) => <li key={item}>{item}</li>)}</ul>}</div>}
    </section>
  )
}

function ApiKeys({ productId, onChange }: { productId: string; onChange: () => void }) {
  const keys = useApi<ApiKey[]>('/api-keys')
  const [created, setCreated] = useState('')
  const [error, setError] = useState('')

  async function attempt(action: () => Promise<void>) {
    setError('')
    try { await action(); keys.reload(); onChange() } catch (requestError) { setError(message(requestError, 'Unable to change API keys')) }
  }

  return (
    <section className="card panel"><h3>API keys</h3>
      <p>For sending events and feedback from your own servers. A key can add data but can't read anything.{inBrowserDemo && ' You can create and revoke keys in this browser demo, but nothing outside this tab can use them.'}</p>
      <form className="inline-form" onSubmit={(event) => {
        event.preventDefault()
        const form = event.currentTarget
        void attempt(async () => {
          const result = await apiRequest<{ key: string }>('/api-keys', { method: 'POST', body: JSON.stringify({ name: new FormData(form).get('name') }) })
          setCreated(result.key)
          form.reset()
        })
      }}>
        <label>Key name<input name="name" maxLength={100} required /></label><button>Create key</button>
      </form>
      <ErrorNote>{error || keys.error}</ErrorNote>
      {created && <div className="notice" role="status"><p>Copy this key now. It won't be shown again.</p><code className="secret">{created}</code>
        <pre>{`curl -X POST ${window.location.origin}/api/v1/events \\\n  -H "X-MarketOS-Key: ${created}" -H "Content-Type: application/json" \\\n  -d '{"product_id":"${productId || 'PRODUCT_ID'}","event_name":"app_opened","event_timestamp":"2026-01-31T12:00:00Z","user_id":"u1","session_id":"s1"}'`}</pre></div>}
      {(keys.data?.length ?? 0) > 0 && <div className="table-wrap"><table>
        <thead><tr><th>Name</th><th>Starts with</th><th>Last used</th><th></th></tr></thead>
        <tbody>{keys.data!.map((item) => (
          <tr key={item.id}><td>{item.name}</td><td><code>{item.prefix}…</code></td><td>{item.last_used_at ? dateTime(item.last_used_at) : 'Never'}</td>
            <td>{item.revoked_at ? 'Revoked' : <button className="link-button" onClick={() => void attempt(() => apiRequest(`/api-keys/${item.id}`, { method: 'DELETE' }))}>Revoke</button>}</td></tr>
        ))}</tbody></table></div>}
    </section>
  )
}

function GitHub({ product, onDone }: { product: Product; onDone: () => void }) {
  const [text, setText] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [webhook, setWebhook] = useState<{ path: string; secret: string; events: string } | null>(null)

  async function sync(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    setBusy(true)
    setError('')
    setText('')
    try {
      const result = await apiRequest<{ releases_added: number; pull_requests_added: number; note: string }>(`/integrations/github/sync?product_id=${encodeURIComponent(product.id)}`, {
        method: 'POST', body: JSON.stringify({ repository: form.get('repository'), token: form.get('token') || null }),
      })
      setText(`Added ${result.releases_added} releases and ${result.pull_requests_added} merged pull requests. ${result.note}`)
      onDone()
    } catch (requestError) {
      setError(message(requestError, 'Unable to read from GitHub'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card panel"><h3>Releases from GitHub</h3>
      <p>Reads the latest 100 releases and closed pull requests into {product.name}. An access token is only needed for private repositories, is used once and is not stored.</p>
      <form className="inline-form" onSubmit={(event) => void sync(event)}>
        <label>Repository<input name="repository" placeholder="owner/name" pattern="[A-Za-z0-9\-]+/[A-Za-z0-9._\-]+" required /></label>
        <label>Access token (optional)<input name="token" type="password" autoComplete="off" /></label>
        <button disabled={busy}>{busy ? 'Reading…' : 'Import'}</button>
      </form>
      <ErrorNote>{error}</ErrorNote>
      {text && <p role="status">{text}</p>}
      {webhook ? (
        <dl className="facts"><div><dt>Payload URL</dt><dd><code>{window.location.origin}{webhook.path}</code></dd></div><div><dt>Secret</dt><dd><code className="secret">{webhook.secret}</code></dd></div><div><dt>Content type</dt><dd>application/json</dd></div><div><dt>Events</dt><dd>{webhook.events}</dd></div></dl>
      ) : <button className="link-button" onClick={() => { apiRequest<typeof webhook>(`/integrations/github/webhook/${product.id}`).then(setWebhook).catch((requestError: unknown) => setError(message(requestError, 'Unable to load webhook settings'))) }}>Keep it up to date with a webhook</button>}
    </section>
  )
}
