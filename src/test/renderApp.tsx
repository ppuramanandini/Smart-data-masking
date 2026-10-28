import { render } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import App from '../App'
import { AuthProvider } from '../services/auth'
import type { RoleId } from '../data/roles'

/** Exposes the current router path to assertions. */
function PathProbe() {
  const loc = useLocation()
  return <output data-testid="path">{loc.pathname}</output>
}

/**
 * Renders the real <App/> (routes + guards + Shell) at `path`.
 * `as` pre-seeds the session exactly as the app stores it (sessionStorage key 'nishjay.session').
 */
export function renderApp(path: string, as?: RoleId | string) {
  if (as) sessionStorage.setItem('nishjay.session', as)
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <App />
        <PathProbe />
      </AuthProvider>
    </MemoryRouter>,
  )
}
