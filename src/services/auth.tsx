import { createContext, useContext, useState, type ReactNode } from 'react'
import { ALL_ROLES, roleById, type RoleDef, type RoleId } from '../data/roles'

// DEMO AUTH — frontend-only, session storage. Swap `authenticate` for a FastAPI call later.

interface AuthCtx {
  role: RoleDef | null
  login: (id: RoleId) => void
  logout: () => void
}

const KEY = 'nishjay.session'
const Ctx = createContext<AuthCtx>({ role: null, login: () => {}, logout: () => {} })

export function authenticate(id: RoleId, email: string, password: string): boolean {
  const r = ALL_ROLES.find((x) => x.id === id)
  return !!r && r.email === email.trim().toLowerCase() && r.password === password
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [role, setRole] = useState<RoleDef | null>(() => {
    try {
      const id = sessionStorage.getItem(KEY) as RoleId | null
      return id ? roleById(id) : null
    } catch {
      return null
    }
  })

  const login = (id: RoleId) => {
    try {
      sessionStorage.setItem(KEY, id)
    } catch {
      /* storage unavailable */
    }
    setRole(roleById(id))
  }
  const logout = () => {
    try {
      sessionStorage.removeItem(KEY)
    } catch {
      /* ignore */
    }
    setRole(null)
  }

  return <Ctx.Provider value={{ role, login, logout }}>{children}</Ctx.Provider>
}

export const useAuth = () => useContext(Ctx)
