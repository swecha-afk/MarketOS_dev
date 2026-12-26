import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { apiRequest } from '../lib/api'
import { message } from '../lib/format'
import type { Product } from '../lib/types'
import { ProductContext } from './product-context'

export function ProductProvider({ children }: { children: ReactNode }) {
  const [products, setProducts] = useState<Product[]>([])
  const [productId, setProductId] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const reload = useCallback(async (selectId?: string) => {
    try {
      const items = await apiRequest<Product[]>('/products')
      setProducts(items)
      setProductId((current) => selectId ?? (items.some((item) => item.id === current) ? current : items[0]?.id ?? ''))
      setError('')
    } catch (requestError) {
      setError(message(requestError, 'Unable to load products'))
    } finally {
      setLoading(false)
    }
  }, [])

  // oxlint-disable-next-line react-hooks/set-state-in-effect -- state is only set after the request resolves
  useEffect(() => { void reload() }, [reload])

  const value = useMemo(
    () => ({ products, productId, loading, error, select: setProductId, reload }),
    [products, productId, loading, error, reload],
  )
  return <ProductContext.Provider value={value}>{children}</ProductContext.Provider>
}
