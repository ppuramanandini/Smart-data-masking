// The fraud investigator's view of the shared privacy gateway (Task 08): its modes and the endpoint that adds the
// attached case (masked by policy), its deterministic run results and access-checked Knowledge Base passages. The browser
// never sends case data as context: only the case id.

import type { AssistantClient } from '../../components/SupportAssistant'
import type { AssistResult } from '../../services/support'
import { fraudApi, type FraudAssistMode } from '../../services/fraud'

export const FRAUD_MODES: [FraudAssistMode, string][] = [
  ['explain_ticket', 'Explain ticket'], ['summarize_evidence', 'Summarize evidence'], ['explain_check', 'Explain checks'],
  ['policy', 'Company policy'], ['human_review', 'Why human review'], ['summarize_history', 'Summarize history'],
  ['explain_resolution', 'Explain resolution'], ['next_step', 'Next permitted step'],
]
const NO_CASE: FraudAssistMode[] = ['policy', 'next_step']

export function fraudAssistant(caseId: number | null = null, caseRef?: string | null, clear?: () => void): AssistantClient {
  return {
    modes: caseId ? FRAUD_MODES : FRAUD_MODES.filter(([m]) => NO_CASE.includes(m)),
    status: (signal) => fraudApi.assistantStatus(signal),
    // the shared workspace renders any mode string; the result shape is the gateway's (plus the cited sources)
    submit: (mode, prompt) => fraudApi.assist({ mode: mode as FraudAssistMode, prompt, case_id: caseId }) as unknown as Promise<AssistResult>,
    contextLabel: caseId ? `case ${caseRef ?? `#${caseId}`}` : null,
    clearContext: caseId ? clear : undefined,
  }
}
