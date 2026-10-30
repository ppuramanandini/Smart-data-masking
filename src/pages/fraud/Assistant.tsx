import { useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Page, PageHeader } from '../../components/ui'
import { AssistantWorkspace } from '../../components/SupportAssistant'
import { useApi } from '../../services/useApi'
import { fraudApi } from '../../services/fraud'
import { fraudAssistant } from './assistantClient'

export default function FraudAssistantPage() {
  const [params] = useSearchParams()
  const [caseId, setCaseId] = useState<number | null>(Number(params.get('case')) || null)
  const mine = useApi((s) => fraudApi.cases({ assigned: 'me', limit: 100 }, s), 'fraud-assist-cases')
  const ref = mine.data?.items.find((c) => c.id === caseId)?.case_ref
  const client = useMemo(() => fraudAssistant(caseId, ref, () => setCaseId(null)), [caseId, ref])
  return (
    <Page>
      <PageHeader eyebrow="Fraud Investigator · AI" title="AI Assistant"
        sub="Explain tickets, evidence, checks, resolutions and company policy through the privacy gateway. It sees only what the server gives it (masked case data, the deterministic run results, and access-checked policy passages); it cannot run queries, change tickets or approve anything." />
      <section className="card">
        <div className="toolbar">
          <label className="field-inline"><span>Attach ticket</span>
            <select value={caseId ?? ''} onChange={(e) => setCaseId(Number(e.target.value) || null)} aria-label="Attach ticket">
              <option value="">— none (policy questions only) —</option>
              {mine.data?.items.map((c) => <option key={c.id} value={c.id}>{c.case_ref} · {c.title}</option>)}
            </select></label>
        </div>
        <AssistantWorkspace key={caseId ?? 0} client={client} initialMode={caseId ? 'explain_ticket' : 'policy'} />
        <p className="muted small">Cited sources are the passages the server actually retrieved for your role; if none was retrieved the assistant says so.</p>
      </section>
    </Page>
  )
}
