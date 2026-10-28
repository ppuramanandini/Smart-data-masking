import '@testing-library/jest-dom/vitest'
import { afterEach, vi } from 'vitest'
import { cleanup } from '@testing-library/react'
import { setCsrfToken } from '../services/api'

// jsdom lacks matchMedia. Report "prefers-reduced-motion: reduce" so the app's own
// reduced-motion paths run: count-ups and scrambles settle instantly and the
// Agent Center steps every 300 ms instead of 1500 ms. No app code is changed.
if (!window.matchMedia) {
  window.matchMedia = (query: string): MediaQueryList =>
    ({
      matches: query.includes('prefers-reduced-motion'),
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }) as MediaQueryList
}

// Recharts' ResponsiveContainer needs ResizeObserver, which jsdom lacks.
if (!('ResizeObserver' in window)) {
  class RO {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  ;(window as unknown as { ResizeObserver: typeof RO }).ResizeObserver = RO
}

// jsdom does not implement scrollIntoView (used by the assistant panel).
if (!Element.prototype.scrollIntoView) Element.prototype.scrollIntoView = () => {}
// jsdom implements window.scrollTo only as a "not implemented" error log; silence it.
window.scrollTo = (() => {}) as typeof window.scrollTo

afterEach(() => {
  cleanup()
  sessionStorage.clear()
  localStorage.clear()
  setCsrfToken(null) // the API client keeps the CSRF token in module memory
  vi.unstubAllGlobals() // removes the fake fetch installed by installFakeApi
})
