import { useEffect, useMemo, useState } from 'react'
import { Plus, ShieldCheck } from 'lucide-react'
import { ApiError } from '../../services/api'
import { adminApi, type PolicyCatalog, type PolicyInput, type PolicyRule, type RoleCode } from '../../services/admin'
import { useApi } from '../../services/useApi'
import { Badge, Page, PageHeader } from '../../components/ui'
import { Confirm, Drawer, ErrorBox, fmtDate, LoadState, Pager, RefreshButton } from '../../components/admin'

// Privacy Policy Studio (backend: app/services/policy_admin.py). The form only offers values the backend
// catalog declares, but the SERVER validates every rule with the same function the privacy engine uses,
// so its answer (and its error list) is what is shown. Nothing here is stored in the browser.

const LIMIT = 50
const ROLE_LABEL: Record<string, string> = { admin: 'Administrator', support: 'Customer Support', analyst: 'Data Analyst', fraud: 'Fraud Investigator', loan: 'Loan / Credit Officer' }

export function describeRule(r: Pick<PolicyRule, 'effect' | 'strategy' | 'reveal_first' | 'reveal_last'>): string {
  if (r.effect === 'deny') return 'deny'
  const reveal = [r.reveal_first != null ? `first ${r.reveal_first}` : '', r.reveal_last != null ? `last ${r.reveal_last}` : ''].filter(Boolean).join(', ')
  return `allow · ${r.strategy}${reveal ? ` (${reveal})` : ''}`
}

export default function Policies() {
  const [role, setRole] = useState('')
  const [resource, setResource] = useState('')
  const [field, setField] = useState('')
  const [active, setActive] = useState('')
  const [effect, setEffect] = useState('')
  const [offset, setOffset] = useState(0)
  const [editing, setEditing] = useState<PolicyRule | 'new' | null>(null)
  const [toggle, setToggle] = useState<PolicyRule | null>(null)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [toggleError, setToggleError] = useState<ApiError | null>(null)
  const catalog = useApi((s) => adminApi.policyCatalog(s), 'catalog')
  const query = { role, resource, field, is_active: active, effect, limit: LIMIT, offset }
  const rules = useApi((s) => adminApi.policies(query, s), JSON.stringify(query))
  useEffect(() => setOffset(0), [role, resource, field, active, effect])
  useEffect(() => setField(''), [resource])
  const fields = catalog.data?.resources.find((r) => r.resource === resource)?.fields ?? []

  const flip = async () => {
    if (!toggle) return
    setBusy(true)
    setToggleError(null)
    try {
      const r = await adminApi.setPolicyActive(toggle.id, !toggle.is_active)
      setNotice(`Rule #${r.id} is now ${r.is_active ? 'active' : 'inactive'}. The change applies to the next request.`)
      rules.reload()
    } catch (e) {
      setToggleError(e instanceof ApiError ? e : new ApiError(0, 'client_error', 'The request failed.'))
    } finally {
      setBusy(false)
      setToggle(null)
    }
  }

  return (
    <Page>
      <PageHeader
        eyebrow="Privacy control · Administrator"
        title="Policy Studio"
        sub="Field-level rules for each role, dataset and operation. Stored in MySQL and enforced by the backend privacy engine on every read."
        right={
          <div className="row gap-sm">
            <RefreshButton onClick={rules.reload} loading={rules.loading} />
            <button className="btn btn-primary" onClick={() => setEditing('new')} disabled={!catalog.data}><Plus size={15} /> New rule</button>
          </div>
        }
      />

      <section className="card">
        <div className="row gap-sm"><ShieldCheck size={16} /><strong>Default deny</strong></div>
        <p className="small" style={{ marginTop: 6 }}>
          A field is returned only if an <em>active allow</em> rule exists for that exact role, dataset, field and operation, and the role can reach the
          dataset at all. Everything else, including fields with no rule and inactive rules, is denied by the server. Read rules never imply export: the
          analyst's CSV/Excel export needs a separate <em>export</em> rule for every field, and personal data cannot be exported unmasked. Filtering,
          sorting and aggregating are allowed only on fields a role sees unmasked. Changes apply to the next request without a restart.
        </p>
      </section>

      {notice && <div className="ok-box" role="status" style={{ marginBottom: 14 }}>{notice}</div>}
      {toggleError && <div style={{ marginBottom: 14 }}><ErrorBox error={toggleError} /></div>}

      {catalog.data && <RoleComparison catalog={catalog.data} onEdit={(r) => setEditing(r)} tick={rules.data} />}

      <section className="card">
        <div className="toolbar">
          <label className="field">
            <span>Role</span>
            <select className="input" value={role} onChange={(e) => setRole(e.target.value)} aria-label="Filter by role">
              <option value="">All roles</option>
              {(catalog.data?.roles ?? []).map((r) => <option key={r} value={r}>{ROLE_LABEL[r] ?? r}</option>)}
            </select>
          </label>
          <label className="field">
            <span>Dataset</span>
            <select className="input" value={resource} onChange={(e) => setResource(e.target.value)} aria-label="Filter by dataset">
              <option value="">All datasets</option>
              {(catalog.data?.resources ?? []).map((r) => <option key={r.resource} value={r.resource}>{r.resource}</option>)}
            </select>
          </label>
          <label className="field">
            <span>Field</span>
            <select className="input" value={field} onChange={(e) => setField(e.target.value)} disabled={!resource} aria-label="Filter by field">
              <option value="">{resource ? 'All fields' : 'Choose a dataset first'}</option>
              {fields.map((f) => <option key={f.field} value={f.field}>{f.field}</option>)}
            </select>
          </label>
          <label className="field">
            <span>Decision</span>
            <select className="input" value={effect} onChange={(e) => setEffect(e.target.value)} aria-label="Filter by decision">
              <option value="">Allow and deny</option>
              <option value="allow">Allow</option>
              <option value="deny">Deny</option>
            </select>
          </label>
          <label className="field">
            <span>Status</span>
            <select className="input" value={active} onChange={(e) => setActive(e.target.value)} aria-label="Filter by status">
              <option value="">Active and inactive</option>
              <option value="true">Active</option>
              <option value="false">Inactive</option>
            </select>
          </label>
        </div>
        <LoadState loading={rules.loading && !rules.data} error={rules.error} onRetry={rules.reload} label="rules">
          {rules.data && (rules.data.items.length ? (
            <>
              <div className="table-wrap">
                <table className="table">
                  <thead><tr><th>Role</th><th>Dataset · field</th><th>Operation</th><th>Decision</th><th>Status</th><th>Updated</th><th /></tr></thead>
                  <tbody>
                    {rules.data.items.map((r) => (
                      <tr key={r.id}>
                        <td className="small">{ROLE_LABEL[r.role] ?? r.role}</td>
                        <td><span className="mono small">{r.resource}.{r.field}</span>{r.description && <div className="muted small">{r.description}</div>}</td>
                        <td className="small">{r.operation}</td>
                        <td><Badge tone={r.effect === 'deny' ? 'burgundy' : r.strategy === 'none' ? 'copper' : 'green'}>{describeRule(r)}</Badge></td>
                        <td>{r.is_active ? <Badge tone="green">active</Badge> : <Badge>inactive</Badge>}</td>
                        <td className="small nowrap">{fmtDate(r.updated_at)}</td>
                        <td className="nowrap">
                          <div className="row gap-sm">
                            <button className="btn btn-ghost btn-sm" onClick={() => setEditing(r)}>Edit</button>
                            <button className="btn btn-ghost btn-sm" onClick={() => setToggle(r)}>{r.is_active ? 'Deactivate' : 'Activate'}</button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Pager offset={offset} limit={LIMIT} hasMore={rules.data.has_more} count={rules.data.items.length} onChange={setOffset} />
            </>
          ) : (
            <div className="state">{role || resource || active || effect ? 'No rules match these filters.' : 'No rules yet: every field is denied to every role. Create the first rule.'}</div>
          ))}
        </LoadState>
      </section>

      {editing && catalog.data && (
        <RuleEditor
          catalog={catalog.data}
          rule={editing === 'new' ? null : editing}
          onClose={() => setEditing(null)}
          onSaved={(r, created) => {
            setNotice(`Rule #${r.id} ${created ? 'created' : 'updated'} and saved: ${r.role} · ${r.resource}.${r.field} · ${describeRule(r)}.`)
            setEditing(null)
            rules.reload()
          }}
        />
      )}
      {toggle && (
        <Confirm
          title={toggle.is_active ? 'Deactivate this rule?' : 'Activate this rule?'}
          confirmLabel={toggle.is_active ? 'Deactivate' : 'Activate'}
          tone={toggle.is_active ? 'danger' : 'primary'}
          busy={busy}
          onCancel={() => setToggle(null)}
          onConfirm={flip}
        >
          <p><span className="mono">{toggle.resource}.{toggle.field}</span> for {ROLE_LABEL[toggle.role]}: {describeRule(toggle)}.</p>
          <p className="muted small">
            {toggle.is_active ? 'Without an active rule the field falls back to default deny on the next request.' : 'The server re-validates the rule before activating it.'}
          </p>
        </Confirm>
      )}
    </Page>
  )
}

function RuleEditor({ catalog, rule, onClose, onSaved }: { catalog: PolicyCatalog; rule: PolicyRule | null; onClose: () => void; onSaved: (r: PolicyRule, created: boolean) => void }) {
  const [form, setForm] = useState<PolicyInput>(() =>
    rule
      ? { role: rule.role, resource: rule.resource, field: rule.field, operation: rule.operation, effect: rule.effect, strategy: rule.strategy, reveal_first: rule.reveal_first, reveal_last: rule.reveal_last, description: rule.description }
      : { role: 'support', resource: catalog.resources[0]?.resource ?? 'customers', field: '', operation: 'read', effect: 'allow', strategy: null, reveal_first: null, reveal_last: null, description: '' },
  )
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<ApiError | null>(null)
  const res = catalog.resources.find((r) => r.resource === form.resource)
  const fieldSpec = res?.fields.find((f) => f.field === form.field)
  const strategies = useMemo(() => (fieldSpec?.strategies ?? []), [fieldSpec])
  const strat = catalog.strategies.find((s) => s.strategy === form.strategy)
  const reaches = !!res?.roles_with_access.includes(form.role as RoleCode)
  const set = (patch: Partial<PolicyInput>) => setForm((f) => ({ ...f, ...patch }))

  // Keep the form consistent with what the catalog allows (the server would reject anything else anyway).
  useEffect(() => {
    if (form.effect === 'deny' && (form.strategy !== null || form.reveal_first !== null || form.reveal_last !== null)) set({ strategy: null, reveal_first: null, reveal_last: null })
    if (form.effect === 'allow' && form.strategy && strategies.length && !strategies.includes(form.strategy)) set({ strategy: null })
    if (strat && strat.max_reveal_first == null && form.reveal_first !== null) set({ reveal_first: null })
    if (strat && strat.max_reveal_last == null && form.reveal_last !== null) set({ reveal_last: null })
  }, [form.effect, form.strategy, form.reveal_first, form.reveal_last, strategies, strat])

  const save = async () => {
    setSaving(true)
    setError(null)
    const body: PolicyInput = { ...form, description: form.description?.trim() ? form.description.trim() : null }
    try {
      if (rule) {
        const { effect, strategy, reveal_first, reveal_last, description } = body
        onSaved(await adminApi.updatePolicy(rule.id, { effect, strategy, reveal_first, reveal_last, description }), false)
      } else {
        onSaved(await adminApi.createPolicy(body), true)
      }
    } catch (e) {
      setError(e instanceof ApiError ? e : new ApiError(0, 'client_error', 'The rule could not be saved.'))
    } finally {
      setSaving(false)
    }
  }

  const num = (v: string) => (v === '' ? null : Number(v))
  return (
    <Drawer title={rule ? `Edit rule #${rule.id}` : 'New rule'} onClose={onClose}>
      <section className="card">
        {rule && <p className="muted small">Role, dataset, field and operation identify the rule and cannot change. Create a new rule instead.</p>}
        <div className="form-grid">
          <label className="field">
            <span>Role</span>
            <select className="input" value={form.role} disabled={!!rule} onChange={(e) => set({ role: e.target.value as RoleCode })}>
              {catalog.roles.map((r) => <option key={r} value={r}>{ROLE_LABEL[r] ?? r}</option>)}
            </select>
          </label>
          <label className="field">
            <span>Dataset</span>
            <select className="input" value={form.resource} disabled={!!rule} onChange={(e) => set({ resource: e.target.value, field: '', strategy: null })}>
              {catalog.resources.map((r) => <option key={r.resource} value={r.resource}>{r.resource}</option>)}
            </select>
          </label>
          <label className="field">
            <span>Field</span>
            <select className="input" value={form.field} disabled={!!rule} onChange={(e) => set({ field: e.target.value })} aria-label="Field">
              <option value="">Choose a field</option>
              {(res?.fields ?? []).map((f) => <option key={f.field} value={f.field}>{f.field}{f.sensitivity ? ` (PII: ${f.sensitivity})` : ''}</option>)}
            </select>
          </label>
          <label className="field">
            <span>Operation</span>
            <select className="input" value={form.operation} disabled={!!rule} onChange={(e) => set({ operation: e.target.value })}>
              {catalog.operations.map((o) => <option key={o} value={o}>{o}</option>)}
            </select>
          </label>
          <label className="field">
            <span>Decision</span>
            <select className="input" value={form.effect} onChange={(e) => set({ effect: e.target.value })} aria-label="Decision">
              {catalog.effects.map((e) => <option key={e} value={e}>{e}</option>)}
            </select>
          </label>
          {form.effect === 'allow' && (
            <label className="field">
              <span>Masking strategy</span>
              <select className="input" value={form.strategy ?? ''} onChange={(e) => set({ strategy: e.target.value || null })} disabled={!form.field} aria-label="Masking strategy">
                <option value="">{form.field ? 'Choose a strategy' : 'Choose a field first'}</option>
                {strategies.map((s) => <option key={s} value={s}>{s}</option>)}
              </select>
            </label>
          )}
          {form.effect === 'allow' && strat?.max_reveal_first != null && (
            <label className="field">
              <span>Reveal first (0–{strat.max_reveal_first})</span>
              <input className="input" type="number" min={0} max={strat.max_reveal_first} value={form.reveal_first ?? ''} onChange={(e) => set({ reveal_first: num(e.target.value) })} />
            </label>
          )}
          {form.effect === 'allow' && strat?.max_reveal_last != null && (
            <label className="field">
              <span>Reveal last (0–{strat.max_reveal_last})</span>
              <input className="input" type="number" min={0} max={strat.max_reveal_last} value={form.reveal_last ?? ''} onChange={(e) => set({ reveal_last: num(e.target.value) })} />
            </label>
          )}
        </div>
        <label className="field">
          <span>Description (why the rule exists; never data values)</span>
          <input className="input" maxLength={255} value={form.description ?? ''} onChange={(e) => set({ description: e.target.value })} />
        </label>
        {fieldSpec && <p className="muted small" style={{ marginTop: 10 }}>Field kind: {fieldSpec.kind}{fieldSpec.sensitivity ? ` · classified ${fieldSpec.sensitivity}` : ''} · allowed strategies: {fieldSpec.strategies.join(', ')}.</p>}
        {form.effect === 'allow' && !reaches && (
          <div className="unavailable" style={{ marginTop: 10 }}>
            <span>⚠</span>
            <div className="small">{ROLE_LABEL[form.role]} has no access to <span className="mono">{form.resource}</span>, so the server will refuse an allow rule. Deny rules are accepted.</div>
          </div>
        )}
        {form.strategy === 'none' && <p className="small copper" style={{ marginTop: 8 }}>Strategy “none” returns the stored value unmasked.</p>}
        {error && <div style={{ marginTop: 12 }}><ErrorBox error={error} title={error.code === 'policy_conflict' ? `A rule with this key already exists (rule #${error.details.refId}). Edit that rule instead.` : undefined} /></div>}
        <div className="row gap-sm" style={{ marginTop: 16 }}>
          <button className="btn btn-primary" onClick={save} disabled={saving || !form.field || (form.effect === 'allow' && !form.strategy)}>
            {saving ? 'Saving…' : rule ? 'Save changes' : 'Create rule'}
          </button>
          <button className="btn btn-ghost" onClick={onClose} disabled={saving}>Cancel</button>
        </div>
        <p className="muted small" style={{ marginTop: 10 }}>Changes are audited (<span className="mono">policy_changed</span>) and apply to the next request.</p>
      </section>
    </Drawer>
  )
}

// ---------------------------------------------------------------- Task 07: role comparison

const COMPARE_ROLES: [string, string][] = [['admin', 'Admin'], ['support', 'Support'], ['analyst', 'Analyst']]

async function allRules(resource: string, operation: string, signal?: AbortSignal): Promise<PolicyRule[]> {
  const out: PolicyRule[] = []
  for (let offset = 0; offset < 1000; offset += 100) {
    const page = await adminApi.policies({ resource, operation, limit: 100, offset }, signal)
    out.push(...page.items)
    if (!page.has_more) break
  }
  return out
}

/** The saved rules of one dataset side by side for Admin, Support and Analyst, with what each one permits. */
function RoleComparison({ catalog, onEdit, tick }: { catalog: PolicyCatalog; onEdit: (r: PolicyRule) => void; tick: unknown }) {
  const [resource, setResource] = useState(catalog.resources[0]?.resource ?? 'customers')
  const data = useApi(async (s) => ({ read: await allRules(resource, 'read', s), export: await allRules(resource, 'export', s) }), `cmp-${resource}-${JSON.stringify(tick ?? null).length}`)
  const fields = catalog.resources.find((r) => r.resource === resource)?.fields ?? []
  const find = (rules: PolicyRule[] | undefined, role: string, field: string) => rules?.find((r) => r.role === role && r.field === field)
  const cell = (rule: PolicyRule | undefined, exportCell = false) => {
    if (!rule) return <span className="muted small">{exportCell ? 'no export' : 'denied · no rule'}</span>
    if (!rule.is_active) return <button className="btn btn-ghost btn-sm" onClick={() => onEdit(rule)} title="Inactive rule (denied)"><Badge tone="neutral">inactive</Badge></button>
    if (rule.effect === 'deny') return <button className="btn btn-ghost btn-sm" onClick={() => onEdit(rule)}><Badge tone="burgundy">deny</Badge></button>
    return (
      <button className="btn btn-ghost btn-sm" onClick={() => onEdit(rule)} title={`Rule #${rule.id}, updated ${rule.updated_at}`}>
        <Badge tone={rule.strategy === 'none' ? 'green' : 'copper'}>{rule.strategy === 'none' ? 'full' : rule.strategy}</Badge>
        {!exportCell && rule.strategy === 'none' && <small className="muted"> · filter/aggregate</small>}
      </button>
    )
  }
  return (
    <section className="card" aria-label="Role comparison">
      <div className="card-head">
        <h3>Role comparison</h3>
        <select value={resource} onChange={(e) => setResource(e.target.value)} aria-label="Comparison dataset">
          {catalog.resources.map((r) => <option key={r.resource} value={r.resource}>{r.resource}</option>)}
        </select>
      </div>
      <p className="muted small">The saved rules for one dataset, per role. A role must also hold the dataset permission (and, for support, the customer must be assigned). Click a rule to edit it; the next request uses the new rule.</p>
      <LoadState loading={data.loading && !data.data} error={data.error} onRetry={data.reload} label="rules">
        <div className="table-wrap">
          <table className="table compact" aria-label={`Role comparison for ${resource}`}>
            <thead><tr><th>Field</th><th>Class</th>{COMPARE_ROLES.map(([, l]) => <th key={l}>{l} read</th>)}<th>Analyst export</th></tr></thead>
            <tbody>
              {fields.map((f) => (
                <tr key={f.field}>
                  <td className="mono small">{f.field}</td>
                  <td className="small">{f.sensitivity ? <Badge tone="copper">{f.sensitivity}</Badge> : <span className="muted">—</span>}</td>
                  {COMPARE_ROLES.map(([role]) => <td key={role}>{cell(find(data.data?.read, role, f.field))}</td>)}
                  <td>{cell(find(data.data?.export, 'analyst', f.field), true)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </LoadState>
    </section>
  )
}
