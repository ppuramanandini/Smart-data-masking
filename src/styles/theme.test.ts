import { beforeAll, describe, expect, it } from 'vitest'

// Task 06: Admin, Customer Support and Data Analyst share ONE design system: the Admin dashboard's forest-green tokens.
// jsdom does not compute styles (and the test config disables CSS processing), so the stylesheet file itself is checked.

const NAVY_AND_TEAL = ['#14213d', '#1d2e52', '#0f1a31', '#2a3f68', '#9fb3c8', '#3f8f86', '#8cc5bd', '--teal']
let css = ''

beforeAll(async () => {
  const fs = (await import(/* @vite-ignore */ 'node:' + 'fs')) as { readFileSync: (p: string, enc: string) => string }
  const proc = (globalThis as { process?: { cwd: () => string } }).process
  css = fs.readFileSync((proc?.cwd() ?? '.') + '/src/styles/global.css', 'utf8') // vitest runs from the project root
})

describe('design system', () => {
  it('keeps the Admin tokens unchanged (source of truth)', () => {
    expect(css.length).toBeGreaterThan(1000)
    const start = css.indexOf(':root {')
    const root = css.slice(start, css.indexOf('}', start))
    for (const token of ['--forest: #183d32', '--forest-2: #214e40', '--forest-3: #2f6653', '--copper: #b47752', '--ivory: #f7f5ef', '--line: #e3ddd0']) {
      expect(root).toContain(token)
    }
    expect(css).toContain('.sidebar { background: linear-gradient(180deg, #153429 0%, #0f2b22 100%)')
    expect(css).toContain('.nav-pill { position: absolute !important; inset: 0; z-index: 0 !important; border-radius: 8px; background: rgba(255, 255, 255, 0.12); box-shadow: inset 3px 0 0 var(--copper-2); }')
  })

  it('has no navy/teal palette and no workspace-specific colour tokens left', () => {
    for (const c of NAVY_AND_TEAL) expect(css.toLowerCase()).not.toContain(c)
    expect(css).not.toMatch(/\.theme-(support|workspace)\s*\{[^}]*--/) // no token overrides for the workspaces
    expect(css).not.toContain('.theme-support')
    expect(css).not.toContain('assistant-fab.navy')
  })
})
