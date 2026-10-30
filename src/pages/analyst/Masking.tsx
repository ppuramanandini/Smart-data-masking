import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Lock } from 'lucide-react'
import { Badge, Page, PageHeader } from '../../components/ui'
import { LoadState, RefreshButton, fmtDate } from '../../components/admin'
import { useApi } from '../../services/useApi'
import { analystApi } from '../../services/analyst'
import { Requests } from '../support/MaskingAccess'

const yes = (v: boolean) => (v ? <Badge tone="green">yes</Badge> : <Badge tone="neutral">no</Badge>)

export default function AnalystMasking() {
  const [params, setParams] = useSearchParams()
  const tab = params.get('tab') === 'requests' ? 'requests' : 'masking'
  return (
    <Page>
      <PageHeader eyebrow="Data Analyst · Privacy" title="Masking & Access"
        sub="The administrator's policy as it applies to you: what you may query, aggregate and export, and your temporary access requests." />
      <div className="tabs" role="tablist" aria-label="Masking and access">
        <button role="tab" aria-selected={tab === 'masking'} className={`tab${tab === 'masking' ? ' on' : ''}`} onClick={() => setParams({}, { replace: true })}>Effective Masking</button>
        <button role="tab" aria-selected={tab === 'requests'} className={`tab${tab === 'requests' ? ' on' : ''}`} onClick={() => setParams({ tab: 'requests' }, { replace: true })}>Access Requests</button>
      </div>
      {tab === 'masking' ? <Effective /> : <Requests client={analystApi} showCase={false} openNew={params.get('new') === '1'} highlight={Number(params.get('request')) || null} />}
    </Page>
  )
}

function Effective() {
  const sources = useApi((s) => analystApi.sources(s), 'analyst-sources')
  const tables = sources.data?.[0]?.tables ?? []
  const [table, setTable] = useState('')
  const current = table || tables[0]?.name || ''
  const m = useApi((s) => (current ? analystApi.masking(current, s) : Promise.resolve(null)), `amask-${current}`)
  return (
    <section className="card">
      <LoadState loading={sources.loading && !sources.data} error={sources.error} onRetry={sources.reload} empty={!!sources.data && !tables.length} label="permitted tables">
        <div className="toolbar">
          <label className="field-inline"><span>Database</span><select disabled aria-label="Database"><option>{sources.data?.[0]?.label}</option></select></label>
          <label className="field-inline"><span>Table</span>
            <select value={current} onChange={(e) => setTable(e.target.value)} aria-label="Table">{tables.map((t) => <option key={t.name} value={t.name}>{t.label}</option>)}</select>
          </label>
          <RefreshButton onClick={m.reload} loading={m.loading} />
        </div>
        <LoadState loading={m.loading && !m.data} error={m.error} onRetry={m.reload} label="effective masking">
          {m.data && (
            <>
              {m.data.fields.every((f) => !f.allowed) && (
                <div className="unavailable"><Lock size={14} /><div><strong>No policy for your role on this table</strong><div className="muted small">Every field is denied by default until an administrator adds rules.</div></div></div>
              )}
              <div className="table-wrap">
                <table className="table compact" aria-label="Effective masking">
                  <thead><tr><th>Field</th><th>Example (synthetic)</th><th>Masking</th><th>Query</th><th>Filter / aggregate</th><th>Export</th><th>Why</th><th>Policy updated</th></tr></thead>
                  <tbody>
                    {m.data.fields.map((f) => (
                      <tr key={f.field}>
                        <td className="mono small">{f.field}{f.sensitivity && <> <Badge tone="copper">{f.sensitivity}</Badge></>}</td>
                        <td className="mono small">{f.example ?? '—'}</td>
                        <td className="small">{f.allowed ? (f.strategy === 'none' ? 'none (full value)' : f.strategy) : 'denied'}{f.rule_id ? <div className="muted">rule #{f.rule_id}</div> : null}</td>
                        <td>{yes(f.query_permitted)}</td>
                        <td>{yes(f.aggregate_permitted)}</td>
                        <td>{yes(f.export_permitted)}{f.export_strategy && <div className="muted small">{f.export_strategy}</div>}</td>
                        <td className="small">{f.explanation}<div className="muted">{f.classification}</div></td>
                        <td className="small nowrap">{fmtDate(f.policy_updated_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="muted small">{m.data.example_note} Read rules never imply export: each exported field needs its own export rule.</p>
            </>
          )}
        </LoadState>
      </LoadState>
    </section>
  )
}
