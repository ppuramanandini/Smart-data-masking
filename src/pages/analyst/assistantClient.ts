// The analyst's view of the shared privacy gateway (Task 06): its modes, and the server endpoint that adds the
// permitted schema and, for an attached query run, the actual masked rows. The browser never sends data as context.

import type { AssistantClient } from '../../components/SupportAssistant'
import { analystApi, type AnalystAssistMode } from '../../services/analyst'

export const ANALYST_MODES: [AnalystAssistMode, string][] = [
  ['explain', 'Explain'], ['analyze', 'Analyze'], ['explain_sql', 'Explain SQL'], ['explain_result', 'Explain result'],
]

export function analystAssistant(context: { runId?: number | null; sql?: string | null } = {}, clear?: () => void): AssistantClient {
  const label = context.runId ? `query #${context.runId}` : context.sql ? 'the SQL in the editor' : null
  return {
    modes: ANALYST_MODES,
    status: (signal) => analystApi.assistantStatus(signal),
    submit: (mode, prompt) => analystApi.assist({ mode: mode as AnalystAssistMode, prompt, sql: context.sql ?? null, run_id: context.runId ?? null }),
    contextLabel: label,
    clearContext: label ? clear : undefined,
  }
}
