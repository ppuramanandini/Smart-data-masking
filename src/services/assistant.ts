// Mock assistant service. Replace `reply` with a backend call when a real LLM is connected.
// Replies respect the signed-in role: no raw values are ever returned.

import type { RoleId } from '../data/roles'
import { POLICY, LEVEL_LABEL } from './masking'

export const SUGGESTIONS = [
  'How is my data masked?',
  'Why was a query blocked?',
  'How does emergency unmasking work?',
  'What does the Agent Activity Center do?',
]

export function reply(question: string, role: RoleId): string {
  const q = question.toLowerCase()
  if (q.includes('mask')) {
    const p = POLICY[role]
    const lines = Object.entries(p).map(([f, l]) => `${f}: ${LEVEL_LABEL[l]}`)
    return `For your role, fields are shown as — ${lines.join(' · ')}. Source records are never changed; only the display value is masked.`
  }
  if (q.includes('block') || q.includes('inference') || q.includes('query')) {
    return 'Queries are blocked when the inference firewall sees overlapping narrow filters that could isolate one person. You can widen the filter or ask for an aggregated view. (Simulated explanation.)'
  }
  if (q.includes('emergency') || q.includes('unmask') || q.includes('raw')) {
    return 'Raw access needs a reason, a scoped record/field and two distinct approvers (neither the requester). The 30-minute timer starts only after the second approval. Expiry is simulated in this frontend until FastAPI enforces it.'
  }
  if (q.includes('agent')) {
    return 'The Agent Activity Center shows a deterministic, simulated orchestrator: signals in, tool calls, policy-engine validation, actions and audit references. The agent cannot approve its own requests or change mandatory policies.'
  }
  return 'I can help with masking, blocked queries, emergency access and the agent timeline. This is a mock assistant — no external LLM is connected and no raw data is available to it.'
}
