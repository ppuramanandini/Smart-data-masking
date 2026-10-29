import { render } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import App from '../App'
import { AuthProvider } from '../services/auth'
import { installFakeApi, type FakeAccount, type FakeRoute } from './fakeApi'
import type { RoleId } from '../data/roles'

/** Exposes the current router path to assertions. */
function PathProbe() {
  const loc = useLocation()
  return <output data-testid="path">{loc.pathname}</output>
}

/**
 * Renders the real <App/> (routes + guards + Shell) at `path` against the fake auth API.
 * `as` makes the fake SERVER hold a session for that role (the browser stores nothing).
 */
export function renderApp(
  path: string,
  as?: RoleId | string,
  opts: { accounts?: FakeAccount[]; down?: boolean; sessionError?: string; routes?: FakeRoute } = {},
) {
  const fake = installFakeApi({ signedInAs: as, ...opts })
  const view = render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <App />
        <PathProbe />
      </AuthProvider>
    </MemoryRouter>,
  )
  return { ...view, fake }
}
