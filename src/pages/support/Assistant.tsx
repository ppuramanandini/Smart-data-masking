import { useMemo } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Page, PageHeader } from '../../components/ui'
import { AssistantWorkspace, type AssistantClient } from '../../components/SupportAssistant'
import { useApi } from '../../services/useApi'
import { supportApi, type AssistMode } from '../../services/support'

const MODES: AssistMode[] = ['explain', 'analyze', 'draft_email']

export default function SupportAssistant() {
  const [params] = useSearchParams()
  const mode = MODES.find((m) => m === params.get('mode'))
  const taskId = Number(params.get('task')) || null
  // A task link attaches its customer record as context (read through the policy on the server, masked).
  const task = useApi((s) => (taskId ? supportApi.task(taskId, s) : Promise.resolve(null)), `assist-task-${taskId}`)
  const context = task.data ? { table: 'customers', record_id: task.data.customer_id } : null
  const prompt = task.data ? `Draft a short email to the customer about task T-${task.data.id}: ${task.data.title}` : undefined
  // Task 07: with a task attached, Summarize sends only the task id; the server adds that task's case and notes (masked).
  const client = useMemo<AssistantClient | undefined>(() => (task.data ? {
    modes: [['explain', 'Explain'], ['analyze', 'Analyze'], ['draft_email', 'Draft Email'], ['summarize', 'Summarize']],
    status: (s) => supportApi.assistantStatus(s),
    submit: (mode, text) => supportApi.assist({ mode: mode as AssistMode | 'summarize', prompt: text, table: 'customers', record_id: task.data!.customer_id, task_id: task.data!.id }),
    contextLabel: `task T-${task.data.id} (customer #${task.data.customer_id})`,
  } : undefined), [task.data])

  return (
    <Page>
      <PageHeader eyebrow="Customer Support · AI" title="AI Assistant"
        sub="Explain, analyse or draft with personal data replaced by placeholders before any model sees it. Results are drafts for your review; nothing is sent." />
      <section className="card">
        <AssistantWorkspace initialMode={mode} initialPrompt={prompt} initialContext={context} client={client} />
      </section>
    </Page>
  )
}
