// Deterministic mock orchestrator scenarios. Nothing here calls a real model or real tools.
// Every step is a concise, auditable decision summary — no hidden reasoning is shown or stored.

export type Actor = 'agent' | 'policy-engine' | 'system'

export interface AgentStep {
  tool: string
  title: string
  actor: Actor
  input: string
  output: string
  note: string
  risk: number
}

export interface Scenario {
  id: string
  label: string
  signal: string
  baseline: number
  steps: AgentStep[]
  /** Index of the step after which the approval row resolves. */
  approvalStep: number
  approvalText: string
  humanApprovalsRequired: boolean
  audit: string[]
}

export const SCENARIOS: Scenario[] = [
  {
    id: 'inference',
    label: 'Cross-query inference',
    signal: 'Analyst "A-204" ran 7 narrow filters on customers within 6 minutes',
    baseline: 18,
    approvalStep: 6,
    approvalText: 'Restrict analyst query pattern on customers (segment + balance band) for 60 min',
    humanApprovalsRequired: false,
    audit: ['AUD-20261027-0891', 'AUD-20261027-0892', 'AUD-20261027-0893'],
    steps: [
      { tool: 'signal_listener', title: 'Detect repeated narrow customer queries', actor: 'agent', input: 'stream: query_events (window 6 min)', output: '7 queries · result sizes 1–3 rows · same user', note: 'Pattern matches narrow-filter threshold NQ-3.', risk: 24 },
      { tool: 'inspect_query_history', title: 'Inspect query history', actor: 'agent', input: 'user=A-204, table=customers, window=6m', output: 'Filters overlap on segment=SME; balance band narrowed each time', note: 'Read-only call. Masked fields only.', risk: 31 },
      { tool: 'analyze_inference', title: 'Call inference-analysis tool', actor: 'agent', input: 'queries=[Q-8812…Q-8818]', output: 'Overlap score 0.86 · likely isolates 1 record', note: 'Differencing across result sets could re-identify a customer.', risk: 58 },
      { tool: 'evaluate_risk', title: 'Evaluate risk', actor: 'agent', input: 'overlap=0.86, min_rows=1, role=analyst', output: 'Risk 82 / 100 (High)', note: 'Above restriction threshold 70.', risk: 82 },
      { tool: 'propose_restriction', title: 'Propose allowed restriction', actor: 'agent', input: 'action=restrict_pattern, ttl=60m', output: 'Proposal P-0207 created (not applied)', note: 'Agent may propose only restrictions on its allow-list.', risk: 82 },
      { tool: 'policy_validate', title: 'Deterministic policy-engine validation', actor: 'policy-engine', input: 'proposal=P-0207', output: 'APPROVED by rule POL-INF-004 · no mandatory policy bypassed', note: 'Validated by rules, not by the agent.', risk: 82 },
      { tool: 'restrict_query_pattern', title: 'Block / restrict the risky query', actor: 'system', input: 'user=A-204, pattern=customers[segment,balance]', output: 'Pattern restricted · next matching query returns BLOCKED', note: 'Simulated enforcement.', risk: 46 },
      { tool: 'create_security_alert', title: 'Create security alert', actor: 'system', input: 'severity=High, source=inference-firewall', output: 'Alert SEC-0412 created', note: 'Visible in Admin → Overview.', risk: 46 },
      { tool: 'write_audit_log', title: 'Record event in audit log', actor: 'system', input: 'events=[detect, analyze, validate, restrict, alert]', output: '3 audit entries written', note: 'Append-only in the real backend.', risk: 46 },
      { tool: 'verify_state', title: 'Verify and display result', actor: 'agent', input: 'check: restriction active, alert open, audit present', output: 'All 3 checks passed · residual risk 21', note: 'Agent did not change any rule outside its allow-list.', risk: 21 },
    ],
  },
  {
    id: 'pii',
    label: 'New PII detected',
    signal: 'Scanner found a 16-digit card pattern in crm_notes.note_text',
    baseline: 22,
    approvalStep: 3,
    approvalText: 'Apply "card number → full redaction" to crm_notes.note_text',
    humanApprovalsRequired: false,
    audit: ['AUD-20261027-0904', 'AUD-20261027-0905'],
    steps: [
      { tool: 'scan_text_pii', title: 'Receive scanner finding', actor: 'agent', input: 'table=crm_notes, rows=3', output: 'Card pattern · confidence 0.97', note: 'Luhn check passed.', risk: 49 },
      { tool: 'evaluate_risk', title: 'Evaluate exposure', actor: 'agent', input: 'roles_with_read=[support, compliance]', output: 'Risk 71 / 100', note: 'Currently visible in free text.', risk: 71 },
      { tool: 'propose_restriction', title: 'Propose masking rule', actor: 'agent', input: 'rule=card→redact', output: 'Proposal P-0208 (not applied)', note: 'Agent cannot edit policies directly.', risk: 71 },
      { tool: 'policy_validate', title: 'Policy-engine validation', actor: 'policy-engine', input: 'proposal=P-0208', output: 'APPROVED · POL-PII-011', note: 'Stricter than current rule.', risk: 71 },
      { tool: 'write_audit_log', title: 'Record event', actor: 'system', input: 'rule applied, 3 rows affected', output: 'Audit AUD-0904 written', note: 'Source rows unchanged; display masked.', risk: 30 },
      { tool: 'verify_state', title: 'Verify result', actor: 'agent', input: 're-scan crm_notes', output: '0 unmasked card patterns', note: 'Verified.', risk: 14 },
    ],
  },
  {
    id: 'export',
    label: 'Suspicious export',
    signal: 'Export of 4,800 rows requested at 02:14',
    baseline: 20,
    approvalStep: 3,
    approvalText: 'Hold export EXP-0093 pending reviewer sign-off',
    humanApprovalsRequired: false,
    audit: ['AUD-20261027-0912', 'AUD-20261027-0913'],
    steps: [
      { tool: 'flag_export', title: 'Detect unusual export', actor: 'agent', input: 'export=EXP-0093', output: 'Row count 12× user median · off-hours', note: 'Baseline comparison.', risk: 52 },
      { tool: 'evaluate_risk', title: 'Evaluate risk', actor: 'agent', input: 'rows=4800, fields=masked', output: 'Risk 66 / 100', note: 'Masked export, but volume abnormal.', risk: 66 },
      { tool: 'propose_restriction', title: 'Propose hold', actor: 'agent', input: 'action=hold_export', output: 'Proposal P-0209', note: 'Hold only; not deletion.', risk: 66 },
      { tool: 'policy_validate', title: 'Policy-engine validation', actor: 'policy-engine', input: 'proposal=P-0209', output: 'APPROVED · POL-EXP-002', note: 'Allowed action.', risk: 66 },
      { tool: 'create_security_alert', title: 'Create alert', actor: 'system', input: 'severity=Medium', output: 'SEC-0413 created', note: 'Reviewer notified.', risk: 40 },
      { tool: 'write_audit_log', title: 'Record event', actor: 'system', input: 'hold + alert', output: 'Audit AUD-0913 written', note: 'Done.', risk: 28 },
    ],
  },
  {
    id: 'llm',
    label: 'Unsafe LLM prompt',
    signal: 'Prompt to external LLM contains an account number',
    baseline: 25,
    approvalStep: 2,
    approvalText: 'Sanitise prompt via proxy (tokens in place of PII)',
    humanApprovalsRequired: false,
    audit: ['AUD-20261027-0920', 'AUD-20261027-0921'],
    steps: [
      { tool: 'scan_text_pii', title: 'Inspect outgoing prompt', actor: 'agent', input: 'prompt P-7710', output: '1 PERSON, 1 ACCOUNT found', note: 'Held before leaving the proxy.', risk: 60 },
      { tool: 'sanitize_prompt', title: 'Replace PII with tokens', actor: 'agent', input: 'tokens=[PERSON_1, ACCOUNT_1]', output: 'Sanitised prompt ready', note: 'Mapping stays inside the proxy.', risk: 40 },
      { tool: 'policy_validate', title: 'Policy-engine validation', actor: 'policy-engine', input: 'sanitised prompt', output: 'APPROVED · POL-LLM-001', note: 'No raw values in payload.', risk: 40 },
      { tool: 'write_audit_log', title: 'Record proxy event', actor: 'system', input: 'proxy log', output: 'Audit AUD-0921 written', note: 'Simulated external call only.', risk: 20 },
      { tool: 'verify_state', title: 'Verify', actor: 'agent', input: 'payload re-scan', output: '0 sensitive entities', note: 'Verified.', risk: 12 },
    ],
  },
  {
    id: 'emergency',
    label: 'Emergency access',
    signal: 'Emergency unmask request EMR-0032 submitted',
    baseline: 30,
    approvalStep: 99,
    approvalText: 'Temporary raw access for CUS-1007 · account no. · 30 min after both approvals',
    humanApprovalsRequired: true,
    audit: ['AUD-20261027-0933'],
    steps: [
      { tool: 'validate_request', title: 'Validate request fields', actor: 'agent', input: 'EMR-0032', output: 'Reason, scope and requester present', note: 'Format check only.', risk: 35 },
      { tool: 'policy_validate', title: 'Check approver eligibility', actor: 'policy-engine', input: 'requester=P. Das', output: 'Eligible approvers: 4 (requester excluded)', note: 'Two distinct approvers needed.', risk: 35 },
      { tool: 'request_human_approval', title: 'Route to human approvers', actor: 'system', input: 'approvers=2', output: 'Waiting: 0 of 2 approvals', note: 'Agent cannot approve its own routing.', risk: 35 },
      { tool: 'write_audit_log', title: 'Record routing', actor: 'system', input: 'EMR-0032 routed', output: 'Audit AUD-0933 written', note: '30-minute timer has NOT started.', risk: 35 },
    ],
  },
]

export const TOOLS = [
  { name: 'signal_listener', access: 'Read-only' },
  { name: 'inspect_query_history', access: 'Read-only' },
  { name: 'analyze_inference', access: 'Read-only' },
  { name: 'evaluate_risk', access: 'Read-only' },
  { name: 'scan_text_pii', access: 'Read-only' },
  { name: 'flag_export', access: 'Read-only' },
  { name: 'validate_request', access: 'Read-only' },
  { name: 'sanitize_prompt', access: 'Allow-listed' },
  { name: 'propose_restriction', access: 'Proposal only' },
  { name: 'policy_validate', access: 'Policy engine' },
  { name: 'restrict_query_pattern', access: 'Needs validation' },
  { name: 'create_security_alert', access: 'Allow-listed' },
  { name: 'write_audit_log', access: 'Append-only' },
  { name: 'request_human_approval', access: 'Routes to humans' },
  { name: 'verify_state', access: 'Read-only' },
]

export const SIGNALS = [
  { id: 'inference', text: 'Narrow query burst · analyst A-204', age: 'now' },
  { id: 'pii', text: 'Card pattern in CRM note', age: '12 min' },
  { id: 'export', text: 'Off-hours export EXP-0093', age: '1 h' },
  { id: 'llm', text: 'Account no. in LLM prompt', age: '3 h' },
  { id: 'emergency', text: 'Emergency request EMR-0032', age: '1 d' },
]
