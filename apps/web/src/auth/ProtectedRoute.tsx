import { Navigate } from 'react-router-dom'
import type { ReactNode } from 'react'
import { useAuth } from './useAuth'

export function ProtectedRoute({ children }: { children: ReactNode }) {
  const { user, loading, initializationError } = useAuth()

  if (loading) {
    return <main className="auth-loading" aria-live="polite">Restoring your session…</main>
  }
  if (initializationError) {
    return (
      <main className="auth-loading">
        <p role="alert">{initializationError}</p>
        <button onClick={() => window.location.reload()}>Retry</button>
      </main>
    )
  }
  return user ? children : <Navigate to="/login" replace />
}
