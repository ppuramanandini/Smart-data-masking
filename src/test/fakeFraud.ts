// In-memory stand-in for the Fraud Investigator API (/api/v1/fraud, /api/v1/knowledge, /api/v1/admin/fraud-cases and
// /api/v1/notifications), used ONLY by isolated frontend tests through installFakeApi({ routes }). It returns what the
// real server would have PERSISTED (cases with server-computed eligibility, executions with recorded events, checks and
// results, batches with summaries); role checks and CSRF on writes are mirrored. The real worker, rules, policy,
// knowledge pipeline and MySQL behaviour are tested by pytest (backend/tests/mysql/test_mysql_fraud.py).

import type { FakeRoute } from './fakeApi'
import type { Batch, CaseDetail, Eligibility, Execution, FraudCase, KbDocument } from '../services/fraud'
import type { NotificationItem } from '../services/support'

const NOW = '2026-10-30T09:00:00'
const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
const err = (status: number, code: string, detail: string, extra: Record<string, unknown> = {}) => json(status, { detail, code, ...extra })
const OK: Eligibility = { label: 'agent_executable', reason: 'ok', explanation: 'All conditions for an automated investigation are met.' }
const HUMAN: Eligibility = { label: 'human_required', reason: 'critical_requires_human', explanation: 'Critical alerts are always investigated by a human.' }
const EVID: Eligibility = { label: 'awaiting_evidence', reason: 'no_linked_transaction', explanation: 'The alert is not linked to a transaction, so there is no evidence to check.' }

export function makeCase(id: number, patch: Partial<FraudCase> = {}): FraudCase {
  return {
    id, case_ref: `FC-${String(id).padStart(5, '0')}`, title: `Velocity alert FRA-D${String(id).padStart(5, '0')}`, priority: 'medium', status: 'open',
    assigned_to_user_id: 5, assignee_name: 'Pranav Das', retry_count: 0, created_at: NOW, updated_at: NOW, fraud_alert_id: 100 + id, customer_id: 200 + id,
    transaction_id: 300 + id, alert_ref: `FRA-D${String(id).padStart(5, '0')}`, category: 'velocity', customer_ref: `CUS-D${String(id).padStart(4, '0')}`,
    txn_ref: `TXN-D${String(id).padStart(6, '0')}`, evidence_restricted: false, eligibility: OK, latest_execution: null, ...patch,
  }
}

const EVENTS = ['execution.queued', 'execution.started', 'evidence.loading', 'evidence.loaded', 'knowledge.retrieval.started', 'knowledge.retrieval.completed',
  'check.started', 'check.completed', 'evaluation.started', 'evaluation.completed', 'human_review.required', 'ticket.updated', 'execution.completed']
const STEP: Record<string, string | null> = {
  'execution.queued': null, 'execution.started': null, 'evidence.loading': 'evidence', 'evidence.loaded': 'evidence', 'knowledge.retrieval.started': 'knowledge',
  'knowledge.retrieval.completed': 'knowledge', 'check.started': 'checks', 'check.completed': 'checks', 'evaluation.started': 'evaluation',
  'evaluation.completed': 'evaluation', 'human_review.required': 'evaluation', 'ticket.updated': 'finalize', 'execution.completed': 'finalize',
}

function completedExecution(id: number, c: FraudCase): Execution {
  return {
    id, case_id: c.id, batch_id: null, requested_by_user_id: 5, workflow_version: 'fraud-investigation/1.0', status: 'completed', outcome: 'human_review',
    prior_status: 'open', current_step: 'done', attempt: 1, cancel_requested: false, queued_at: NOW, started_at: NOW, heartbeat_at: NOW, deadline_at: NOW,
    finished_at: '2026-10-30T09:00:02', error_code: null, case_ref: c.case_ref, case_title: c.title, case_status: 'human_review', duration_ms: 1840, retry_permitted: false,
    events: EVENTS.map((t, i) => ({ id: i + 1, seq: i + 1, event_type: t, step: STEP[t], created_at: NOW, data: null,
      message: t === 'evidence.loaded' ? 'Loaded 6 evidence record(s).' : t === 'knowledge.retrieval.completed' ? 'Retrieved 1 passage(s): Fraud Investigation Policy v1 §4'
        : t === 'evaluation.completed' ? 'Outcome: human review (risk score 3).' : `${t}` })),
    checks: [
      { check_key: 'velocity', name: 'Unusual transaction frequency', rule_version: 'checks-2026.10', mandatory: true, result: 'flag', severity: 'high', explanation: '6 transactions within 60 minutes of the alerted one (threshold 5).', evidence_refs: ['transactions#301', 'transactions#302'], created_at: NOW },
      { check_key: 'location_consistency', name: 'Location consistency', rule_version: 'checks-2026.10', mandatory: false, result: 'not_applicable', severity: 'low', explanation: 'The system stores no transaction location or device data, so location consistency cannot be verified.', evidence_refs: [], created_at: NOW },
    ],
    result: {
      summary: `${c.case_ref}: Needs human review. Risk score 3 (1 flagged: Unusual transaction frequency). Evidence coverage 8/9 checks. Policy: Fraud Investigation Policy v1 §4.`,
      evidence_refs: ['fraud_alerts#101', 'transactions#301', 'customers#201'], evidence_missing: [],
      citations: [{ chunk_id: 9, document_id: 1, title: 'Fraud Investigation Policy', version: 1, category: 'fraud_policy', ordinal: 4, page: 4, section: '4 VELOCITY AND CARD TESTING', score: 3.2 }],
      evaluation: { outcome: 'human_review', risk_score: 3, risk_score_method: 'sum of flagged check weights (low 1, medium 2, high 3, critical 4); not a probability',
        coverage: { determined: 8, total: 9 }, reasons: ['Risk indicators found: Unusual transaction frequency.'], questions: ['Review the flagged checks and the evidence references, then record a decision.'],
        auto_resolution_conditions: { workflow_authorised_for_auto_resolution: true, required_evidence_available: true, mandatory_checks_passed: false, no_unresolved_contradiction: true, applicable_policy_cited: true, no_mandatory_human_approval: false },
        human_approval_required: true },
    },
    resolution: { id: 1, kind: 'agent', outcome: 'human_review', summary: 'Needs human review.', policy_refs: [], execution_id: id, created_at: NOW },
  }
}

export interface FakeFraudState {
  cases: FraudCase[]
  executions: Map<number, Execution>
  batch: Batch | null
  documents: KbDocument[]
  notifications: NotificationItem[]
  calls: { method: string; path: string; query: string; body: unknown; raw?: unknown }[]
}

export function fakeFraud(seed: Partial<Pick<FakeFraudState, 'cases'>> = {}) {
  const state: FakeFraudState = {
    cases: seed.cases ?? [
      makeCase(1), makeCase(2, { priority: 'high', category: 'card_testing', title: 'Card-testing alert FRA-D00002' }),
      makeCase(3, { priority: 'critical', eligibility: HUMAN }), makeCase(4, { transaction_id: null, txn_ref: null, eligibility: EVID }),
    ],
    executions: new Map(),
    batch: null,
    documents: [{ id: 1, doc_key: 'fraud-investigation-policy', version: 1, title: 'Fraud Investigation Policy', category: 'fraud_policy', status: 'indexed', filename: 'fraud-investigation-policy.pdf',
      extension: '.pdf', mime_type: 'application/pdf', size_bytes: 2048, sha256: 'a'.repeat(64), page_count: 5, chunk_count: 5, pii_redactions: 0, injection_flags: 0, allowed_roles: ['admin', 'fraud'],
      error_code: null, processing_attempts: 1, embedding_model: 'hashing-bm25-v1', uploaded_by_user_id: 1, indexed_at: NOW, archived_at: null, created_at: NOW, updated_at: NOW }],
    notifications: [{ id: 41, category: 'investigation', message: 'FC-00001 needs your review: risk indicators, a contradiction or a policy condition require a human.', link_type: 'execution', link_id: 1, created_at: NOW, read_at: null }],
    calls: [],
  }
  let next = 10
  const detail = (c: FraudCase): CaseDetail => ({
    ...c, alert: { alert_ref: c.alert_ref, alert_type: c.category, severity: c.priority, risk_score: 72, _strategies: { alert_ref: 'none', risk_score: 'none' } },
    transaction: c.txn_ref ? { txn_ref: c.txn_ref, amount: '4500.00', _strategies: { txn_ref: 'none', amount: 'none' } } : null,
    timeline: [{ id: 1, occurred_at: NOW, actor_user_id: 1, actor_name: 'Asha Verma', kind: 'created', from_status: null, to_status: 'open', execution_id: null, detail: `from alert ${c.alert_ref}` }],
    executions: [...state.executions.values()].filter((x) => x.case_id === c.id).map((x) => ({ id: x.id, status: x.status, outcome: x.outcome, workflow_version: x.workflow_version, attempt: x.attempt, batch_id: x.batch_id, queued_at: x.queued_at, started_at: x.started_at, finished_at: x.finished_at, error_code: x.error_code })),
    resolutions: [], masked_evidence_fields: [], can_execute: c.eligibility.label === 'agent_executable', can_decide: c.status === 'human_review', can_claim: c.assigned_to_user_id === null,
  })

  const route: FakeRoute = ({ method, url, body, rawBody, csrfOk, role }) => {
    const p = url.pathname
    const mine = p.startsWith('/api/v1/fraud/') || p.startsWith('/api/v1/knowledge') || p.startsWith('/api/v1/admin/fraud-cases') || p.startsWith('/api/v1/notifications')
    if (!mine) return undefined
    state.calls.push({ method, path: p, query: url.search, body, raw: rawBody })
    if (!role) return err(401, 'not_authenticated', 'Please sign in to continue.')
    if (p.startsWith('/api/v1/fraud/') && role !== 'fraud') return err(403, 'forbidden', 'You do not have permission to perform this action.')
    if (p.startsWith('/api/v1/knowledge') && !['fraud', 'admin'].includes(role)) return err(403, 'forbidden', 'You do not have permission to perform this action.')
    if (p.startsWith('/api/v1/admin/') && role !== 'admin') return err(403, 'forbidden', 'You do not have permission to perform this action.')
    if (method !== 'GET' && !csrfOk) return err(403, 'csrf_failed', 'Security check failed. Reload the page and try again.')
    const b = (body ?? {}) as Record<string, unknown>
    const F = '/api/v1/fraud'
    let m: RegExpMatchArray | null

    if (p.startsWith('/api/v1/notifications')) return json(200, { items: state.notifications, unread_count: state.notifications.filter((n) => !n.read_at).length, has_more: false })
    if (p === `${F}/overview`) {
      return json(200, {
        kpis: { open_cases: state.cases.length, critical_alerts: 1, in_progress: 0, awaiting_review: 1, agent_resolved: 2, escalated: 0, awaiting_evidence: 1, closed: 0 },
        min_group_size: 5, alert_trend: [{ label: '2026-09', value: 17, suppressed: false }, { label: '2026-10', value: null, suppressed: true }],
        by_severity: [{ label: 'critical', value: null, suppressed: true }, { label: 'high', value: 9, suppressed: false }, { label: 'medium', value: 14, suppressed: false }, { label: 'low', value: null, suppressed: true }],
        by_category: [{ label: 'velocity', value: 11, suppressed: false }], outcomes: [{ label: 'human_review', value: 3 }],
        executions: [{ date: '2026-10-30', succeeded: 2, failed: 1, human_review: 3 }], recent: state.cases.slice(0, 2),
      })
    }
    if (p === `${F}/cases`) {
      const e = url.searchParams.get('eligibility')
      const items = state.cases.filter((c) => !e || c.eligibility.label === e)
      const counts: Record<string, number> = {}
      state.cases.forEach((c) => { counts[c.eligibility.label] = (counts[c.eligibility.label] ?? 0) + 1 })
      return json(200, { items, limit: 25, offset: 0, has_more: false, total: items.length, eligibility_counts: counts, masked_evidence_fields: [] })
    }
    if ((m = p.match(/^\/api\/v1\/fraud\/cases\/(\d+)(\/(execute|claim|decision))?$/))) {
      const c = state.cases.find((x) => x.id === Number(m![1]))
      if (!c) return err(404, 'not_found', 'Case not found.')
      if (method === 'GET') return json(200, detail(c))
      if (m[3] === 'execute') {
        if (!/^[A-Za-z0-9_-]{8,64}$/.test(String(b.idempotency_key))) return err(422, 'validation_error', 'Invalid request.')
        if (c.eligibility.label !== 'agent_executable') return err(409, 'conflict', c.eligibility.explanation, { errors: [{ loc: ['case'], code: c.eligibility.reason, message: c.eligibility.label }] })
        const id = ++next
        const ex = completedExecution(id, c) // what the worker will have persisted when the panel loads it
        state.executions.set(id, ex)
        c.status = 'human_review'; c.eligibility = { label: 'human_required', reason: 'awaiting_decision', explanation: 'The case waits for an investigator\'s decision.' }
        c.latest_execution = { id, status: 'completed', outcome: 'human_review', current_step: 'done', finished_at: NOW }
        return json(202, { ...ex, status: 'queued', outcome: null, events: ex.events.slice(0, 1), checks: [], result: null, replayed: false })
      }
      if (m[3] === 'decision') { c.status = 'closed'; return json(200, detail(c)) }
      if (m[3] === 'claim') { c.assigned_to_user_id = 5; return json(200, detail(c)) }
    }
    if ((m = p.match(/^\/api\/v1\/fraud\/executions\/(\d+)$/))) {
      const ex = state.executions.get(Number(m[1]))
      return ex ? json(200, ex) : err(404, 'not_found', 'Execution not found.')
    }
    if (p === `${F}/batches/validate`) {
      const ids = (b.case_ids as number[]) ?? []
      const cs = ids.map((i) => state.cases.find((c) => c.id === i)!).filter(Boolean)
      const ok = cs.filter((c) => c.eligibility.label === 'agent_executable')
      const bad = cs.filter((c) => c.eligibility.label !== 'agent_executable')
      return json(200, { selected: ids.length, eligible: ok.length, skipped: bad.length, blocked: 0, human_required: bad.filter((c) => c.eligibility.label === 'human_required').length,
        awaiting_evidence: bad.filter((c) => c.eligibility.label === 'awaiting_evidence').length,
        order: ok.map((c, i) => ({ position: i + 1, case_id: c.id, case_ref: c.case_ref, priority: c.priority })),
        excluded: bad.map((c) => ({ case_id: c.id, case_ref: c.case_ref, priority: c.priority, ...c.eligibility })) })
    }
    if (p === `${F}/batches` && method === 'POST') {
      const ids = (b.case_ids as number[]) ?? []
      const items = ids.map((i, n) => {
        const c = state.cases.find((x) => x.id === i)!
        const ok = c.eligibility.label === 'agent_executable'
        return { id: n + 1, case_id: c.id, position: n + 1, status: ok ? 'done' : 'skipped', skip_reason: ok ? null : c.eligibility.reason, execution_id: ok ? 50 + n : null,
          case_ref: c.case_ref, priority: c.priority, case_status: c.status, execution_status: ok ? 'completed' : null, outcome: ok ? (n === 0 ? 'agent_resolved' : 'failed') : null,
          current_step: null, started_at: ok ? NOW : null, finished_at: ok ? NOW : null, duration_ms: ok ? 1200 : null, risk_score: ok ? 0 : null, coverage: ok ? '8/9' : null }
      })
      const executed = items.filter((i) => i.execution_id).length
      state.batch = { id: 7, status: 'completed', requested_by_user_id: 5, total_selected: ids.length, eligible_count: executed, skipped_count: ids.length - executed, pause_requested: false,
        cancel_requested: false, created_at: NOW, updated_at: NOW, finished_at: '2026-10-30T09:00:09', items: items as Batch['items'], completed: executed, remaining: 0, current: null, progress: 100,
        summary: { selected: ids.length, executed, agent_resolved: 1, human_review: 0, awaiting_evidence: 0, escalated: 0, failed: executed - 1, blocked: 0, skipped: ids.length - executed, cancelled: 0 } }
      return json(202, { ...state.batch, replayed: false })
    }
    if (p === `${F}/batches`) return json(200, state.batch ? [state.batch] : [])
    if ((m = p.match(/^\/api\/v1\/fraud\/batches\/(\d+)$/))) return state.batch ? json(200, state.batch) : err(404, 'not_found', 'Batch not found.')
    if (p === `${F}/sources`) {
      return json(200, [{ id: 'nishjay_business', label: 'NISHJAY business data (MySQL)', synthetic: true, description: 'Synthetic demo data.', tables: [
        { name: 'transactions', label: 'Transactions', visible_columns: 3, columns: [
          { field: 'id', kind: 'number', sensitivity: null, allowed: true, strategy: 'none', searchable: true },
          { field: 'amount', kind: 'number', sensitivity: null, allowed: true, strategy: 'none', searchable: true },
          { field: 'counterparty', kind: 'text', sensitivity: 'low', allowed: true, strategy: 'none', searchable: true }] },
        { name: 'customers', label: 'Customers', visible_columns: 2, columns: [
          { field: 'id', kind: 'number', sensitivity: null, allowed: true, strategy: 'none', searchable: true },
          { field: 'phone', kind: 'phone', sensitivity: 'high', allowed: true, strategy: 'phone', searchable: false }] },
      ] }])
    }
    if (p === `${F}/records`) {
      return json(200, { source: 'nishjay_business', table: url.searchParams.get('table'), columns: ['id', 'amount', 'counterparty'], strategies: { id: 'none', amount: 'none', counterparty: 'none' },
        items: [{ id: 301, amount: '4500.00', counterparty: 'Harbour Electronics' }], limit: 25, offset: 0, has_more: false })
    }
    if (p === `${F}/access-requests/requestable`) return json(200, [{ resource: 'customers', fields: ['phone', 'email'] }, { resource: 'transactions', fields: ['counterparty'] }])
    if (p === `${F}/access-requests` && method === 'GET') return json(200, { items: [], limit: 20, offset: 0, has_more: false })
    if (p === `${F}/access-requests` && method === 'POST') {
      return json(201, { id: 61, requester_user_id: 5, resource: b.table, record_id: b.record_id, fields: b.fields, reason: b.reason, ticket_id: null, fraud_case_id: b.fraud_case_id,
        requested_minutes: b.minutes, status: 'pending', requested_at: NOW, approver1_user_id: null, approver1_decision: null, approver1_at: null, approver2_user_id: null,
        approver2_decision: null, approver2_at: null, decision_reason: null, granted_at: null, expires_at: null, revoked_at: null, revoked_by_user_id: null, approvals: 0, active: false, seconds_remaining: 0 })
    }
    if (p === `${F}/assistant/status`) return json(200, { model_configured: true, model: 'groq:openai/gpt-oss-20b', detector: 'deterministic patterns + pattern-based names (not NER)', email_service: null })
    if (p === `${F}/assistant`) {
      return json(200, { mode: b.mode, status: 'completed', sanitized_prompt: 'What does policy say about [CARD_1]?', output: 'Per [1], velocity cases need human review.', engine: 'groq:openai/gpt-oss-20b',
        detections: { CARD: 1 }, warnings: [], created_at: NOW, sent: false, case_id: b.case_id ?? null,
        stages: [{ key: 'detect', label: 'PII detection', status: 'done', detail: '1 card' }],
        sources: b.mode === 'policy' ? [{ document_id: 1, title: 'Fraud Investigation Policy', version: 1, ordinal: 4, page: 4, section: '4 VELOCITY', score: 3.1 }] : null })
    }
    if (p === `${F}/activity`) return json(200, { items: [{ id: 9, occurred_at: NOW, event_type: 'investigation_run', outcome: 'success', resource: 'fraud_cases', operation: 'complete', record_id: '11', reason: 'human_review:risk:3', request_id: null }], next_before_id: null })
    if (p.startsWith(`${F}/masking/`)) return json(200, { table: 'transactions', example_note: 'Examples apply the policy to a fixed synthetic sample.', fields: [] })

    // knowledge
    if (p === '/api/v1/knowledge' && method === 'GET') return json(200, { items: state.documents, limit: 25, offset: 0, has_more: false, status_counts: { indexed: state.documents.filter((d) => d.status === 'indexed').length } })
    if (p === '/api/v1/knowledge' && method === 'POST') {
      const name = url.searchParams.get('filename') ?? ''
      if (!/\.(pdf|docx|txt)$/i.test(name)) return err(422, 'document_rejected', 'The file was rejected and nothing was stored.', { reason: 'unsupported_type', filename: name })
      const doc: KbDocument = { ...state.documents[0], id: state.documents.length + 1, title: name.replace(/\.[^.]+$/, ''), filename: name, status: 'uploaded', chunk_count: 0, indexed_at: null, category: url.searchParams.get('category') as KbDocument['category'] }
      state.documents.unshift(doc)
      return json(201, { filename: name, error: null, document: doc })
    }
    if (p === '/api/v1/knowledge/search') {
      const q = String(b.query ?? '')
      const hits = /velocity|card/i.test(q) ? [{ chunk_id: 9, document_id: 1, title: 'Fraud Investigation Policy', version: 1, category: 'fraud_policy', ordinal: 4, page: 4, section: '4 VELOCITY AND CARD TESTING', score: 3.2, flagged: false, text: 'Five or more transactions within one hour indicate velocity abuse.' }] : []
      return json(200, { hits, searched_passages: 13, model: 'hashing-bm25-v1', min_matched_words: 2 })
    }
    if ((m = p.match(/^\/api\/v1\/knowledge\/(\d+)$/))) {
      const d = state.documents.find((x) => x.id === Number(m![1]))
      return d ? json(200, { document: d, chunks: [{ ordinal: 1, page: 1, section: '1 PURPOSE', text: 'This synthetic policy...', token_count: 20, flagged: false }], versions: [{ id: d.id, version: d.version, status: d.status, created_at: NOW }], history: [] }) : err(404, 'not_found', 'Document not found.')
    }

    // admin oversight
    if (p === '/api/v1/admin/fraud-cases' && method === 'GET') return json(200, { items: state.cases, limit: 25, offset: 0, has_more: false, total: state.cases.length, eligibility_counts: {}, masked_evidence_fields: [] })
    if (p === '/api/v1/admin/fraud-cases/investigators') return json(200, [{ id: 5, full_name: 'Pranav Das', email: 'fraud@nishjay.demo' }])
    if (p === '/api/v1/admin/fraud-cases' && method === 'POST') return json(200, b.confirm ? { would_create: 3, created: 3, investigators: 1, case_ids: [11, 12, 13] } : { would_create: 3, created: 0, investigators: 1, case_ids: [] })
    if ((m = p.match(/^\/api\/v1\/admin\/fraud-cases\/(\d+)$/)) && method === 'PATCH') {
      const c = state.cases.find((x) => x.id === Number(m![1]))!
      if (b.priority) c.priority = b.priority as FraudCase['priority']
      return json(200, detail(c))
    }
    return err(404, 'not_found', 'Not found.')
  }
  return { state, route }
}
