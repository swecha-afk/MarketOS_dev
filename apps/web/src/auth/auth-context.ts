import { createContext } from 'react'

export interface AuthUser {
  id: string
  email: string
  full_name: string
  is_active: boolean
  created_at: string
}

export interface Credentials {
  email: string
  password: string
}

export interface Registration extends Credentials {
  full_name: string
  workspace_name: string
}

export interface AuthContextValue {
  user: AuthUser | null
  loading: boolean
  initializationError: string | null
  login: (credentials: Credentials) => Promise<void>
  register: (registration: Registration) => Promise<void>
  startDemo: () => Promise<void>
  logout: () => Promise<void>
}

export const AuthContext = createContext<AuthContextValue | null>(null)
