import { useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Page, PageHeader } from '../../components/ui'
import { AssistantWorkspace } from '../../components/SupportAssistant'
import { analystAssistant } from './assistantClient'

export default function AnalystAssistant() {
  const [params] = useSearchParams()
  const [runId, setRunId] = useState<number | null>(Number(params.get('run')) || null)
  const client = useMemo(() => analystAssistant({ runId }, () => setRunId(null)), [runId])
  return (
    <Page>
      <PageHeader eyebrow="Data Analyst · AI" title="AI Assistant"
        sub="Explain SQL, results, masking and denials through the privacy gateway. It sees only the permitted schema and, for an attached query, the actual masked rows; it never runs queries itself." />
      <section className="card">
        <AssistantWorkspace client={client} initialMode={runId ? 'explain_result' : 'explain'} />
      </section>
    </Page>
  )
}
