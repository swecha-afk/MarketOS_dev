import { createContext, useContext } from 'react'
import type { Product } from '../lib/types'

export interface ProductContextValue {
  products: Product[]
  productId: string
  loading: boolean
  error: string
  select: (id: string) => void
  reload: (selectId?: string) => Promise<void>
}

export const ProductContext = createContext<ProductContextValue | null>(null)

export function useProducts() {
  const context = useContext(ProductContext)
  if (!context) throw new Error('useProducts must be used inside ProductProvider')
  return context
}
