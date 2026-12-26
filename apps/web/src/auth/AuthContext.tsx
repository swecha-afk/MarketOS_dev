import { useEffect, useState, type ReactNode } from 'react'
import { apiRequest, ApiError, setCsrfToken } from '../lib/api'
import {
  AuthContext,
  type AuthUser,
  type Credentials,
  type Registration,
} from './auth-context'

interface AuthResponse {
  user: AuthUser
  workspace: { id: string; name: string; slug: string }
  csrf_token: string
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null)
  const [loading, setLoading] = useState(true)
  const [initializationError, setInitializationError] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    const handleUnauthorized = () => setUser(null)
    window.addEventListener('marketos:unauthorized', handleUnauthorized)
    apiRequest<{ csrf_token: string }>('/auth/csrf')
      .then(({ csrf_token }) => {
        setCsrfToken(csrf_token)
        return apiRequest<AuthUser>('/auth/me')
      })
      .then((currentUser) => {
        if (active) setUser(currentUser)
      })
      .catch((error: unknown) => {
        if (!active) return
        if (error instanceof ApiError && error.status === 401) {
          setUser(null)
        } else {
          setInitializationError(error instanceof Error ? error.message : 'Unable to restore your session')
        }
      })
      .finally(() => {
        if (active) setLoading(false)
      })

    return () => {
      active = false
      window.removeEventListener('marketos:unauthorized', handleUnauthorized)
    }
  }, [])

  async function login(credentials: Credentials) {
    const response = await apiRequest<AuthResponse>('/auth/login', {
      method: 'POST',
      body: JSON.stringify(credentials),
      headers: { 'X-MarketOS-Cookie-Auth': 'true' },
    })
    setCsrfToken(response.csrf_token)
    setUser(response.user)
    setInitializationError(null)
  }

  async function register(registration: Registration) {
    const response = await apiRequest<AuthResponse>('/auth/register', {
      method: 'POST',
      body: JSON.stringify(registration),
      headers: { 'X-MarketOS-Cookie-Auth': 'true' },
    })
    setCsrfToken(response.csrf_token)
    setUser(response.user)
    setInitializationError(null)
  }

  async function startDemo() {
    const response = await apiRequest<AuthResponse>('/demo/session', { method: 'POST' })
    setCsrfToken(response.csrf_token)
    setUser(response.user)
    setInitializationError(null)
  }

  async function logout() {
    await apiRequest<void>('/auth/logout', { method: 'POST' })
    setCsrfToken(null)
    setUser(null)
    // Signing out clears the CSRF cookie, so fetch a new pair for the next sign-in.
    apiRequest<{ csrf_token: string }>('/auth/csrf').then(({ csrf_token }) => setCsrfToken(csrf_token)).catch(() => undefined)
  }

  return (
    <AuthContext.Provider value={{ user, loading, initializationError, login, register, startDemo, logout }}>
      {children}
    </AuthContext.Provider>
  )
}
