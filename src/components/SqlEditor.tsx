// Lightweight SQL editor (Task 06): a plain <textarea> laid over a syntax-highlighted mirror. No dependency; the
// highlighting is cosmetic only — the server parses and authorises every query, whatever the editor shows.

import { useMemo, useRef, type KeyboardEvent } from 'react'

const KEYWORDS = new Set(
  `SELECT DISTINCT FROM WHERE AND OR NOT IN BETWEEN IS NULL LIKE AS JOIN INNER LEFT OUTER ON GROUP BY HAVING ORDER ASC DESC
  LIMIT OFFSET TRUE FALSE COUNT SUM AVG MIN MAX DATE YEAR MONTH`.split(/\s+/),
)
const TOKEN = /('(?:[^']|'')*'?)|(\b\d+(?:\.\d+)?\b)|(\b[A-Za-z_][A-Za-z0-9_]*\b)|(--[^\n]*|#[^\n]*|\/\*[\s\S]*?(?:\*\/|$))|([\s\S])/g

function highlight(sql: string): JSX.Element[] {
  const out: JSX.Element[] = []
  let m: RegExpExecArray | null
  let i = 0
  TOKEN.lastIndex = 0
  while ((m = TOKEN.exec(sql))) {
    const [text, str, num, word, comment] = m
    const cls = str ? 'tk-str' : num ? 'tk-num' : comment ? 'tk-bad' : word && KEYWORDS.has(word.toUpperCase()) ? 'tk-kw' : word ? 'tk-id' : ''
    out.push(cls ? <span key={i} className={cls}>{text}</span> : <span key={i}>{text}</span>)
    i += 1
  }
  return out
}

/** 1-based line and column of a character offset (for server error positions). */
export function lineCol(sql: string, pos: number): { line: number; col: number } {
  const before = sql.slice(0, Math.max(0, pos))
  const lines = before.split('\n')
  return { line: lines.length, col: lines[lines.length - 1].length + 1 }
}

export default function SqlEditor({
  value, onChange, onRun, label = 'SQL query', errorPos, rows = 10,
}: { value: string; onChange: (v: string) => void; onRun?: () => void; label?: string; errorPos?: number | null; rows?: number }) {
  const ref = useRef<HTMLTextAreaElement>(null)
  const mirror = useRef<HTMLPreElement>(null)
  const html = useMemo(() => highlight(value + (value.endsWith('\n') ? ' ' : '')), [value])

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
      e.preventDefault()
      onRun?.()
      return
    }
    if (e.key === 'Tab' && !e.shiftKey) {
      e.preventDefault()
      const el = e.currentTarget
      const { selectionStart: s, selectionEnd: end } = el
      const next = value.slice(0, s) + '  ' + value.slice(end)
      onChange(next)
      requestAnimationFrame(() => el.setSelectionRange(s + 2, s + 2))
    }
  }

  return (
    <div className="sql-editor" style={{ minHeight: rows * 20 + 20 }}>
      <pre ref={mirror} className="sql-mirror" aria-hidden="true">{html}</pre>
      <textarea
        ref={ref}
        className="sql-input"
        value={value}
        spellCheck={false}
        autoCapitalize="off"
        autoCorrect="off"
        aria-label={label}
        aria-invalid={errorPos != null}
        rows={rows}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={onKey}
        onScroll={(e) => {
          if (mirror.current) {
            mirror.current.scrollTop = e.currentTarget.scrollTop
            mirror.current.scrollLeft = e.currentTarget.scrollLeft
          }
        }}
      />
    </div>
  )
}
