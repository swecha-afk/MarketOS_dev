import { LoaderCircle } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { apiRequest } from '../lib/api'
import { message } from '../lib/format'
import { useProducts } from '../products/product-context'

export function Loading({ children }: { children: ReactNode }) {
  return <div className="pi-loading" role="status"><LoaderCircle className="spin" size={18} /> {children}</div>
}

/** Holds a page's shape while its data loads, so nothing jumps when it arrives. */
export function PageSkeleton({ children }: { children: ReactNode }) {
  return (
    <div className="page skeleton" role="status"><span className="visually-hidden">{children}</span>
      <div className="tiles" aria-hidden="true"><i /><i /><i /><i /></div><i className="tall" aria-hidden="true" /><i className="tall" aria-hidden="true" />
    </div>
  )
}

export function ErrorNote({ children }: { children: ReactNode }) {
  return children ? <div className="ri-error" role="alert">{children}</div> : null
}

/** Shown on every page that needs a product while there is none. */
export function NoProduct() {
  const { reload, error } = useProducts()
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState('')

  async function load() {
    setBusy(true)
    setFailure('')
    try {
      const result = await apiRequest<{ product_id: string }>('/demo/seed', { method: 'POST' })
      await reload(result.product_id)
    } catch (requestError) {
      setFailure(message(requestError, 'Unable to load the sample product'))
      setBusy(false)
    }
  }

  return (
    <section className="pi-empty">
      <h2>Start with a product</h2>
      <p>
        Load ShopEase, a made-up online shop with 90 days of activity, releases, feedback and experiments. Or add
        your own data under Data.
      </p>
      <ErrorNote>{failure || error}</ErrorNote>
      <button className="pi-primary" disabled={busy} onClick={() => void load()}>
        {busy ? <><LoaderCircle className="spin" size={15} /> Loading sample data…</> : 'Load the ShopEase sample'}
      </button>
    </section>
  )
}
