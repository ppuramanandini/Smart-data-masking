import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { AnimatePresence, motion } from 'framer-motion'
import { ArrowLeft, ArrowRight, BarChart3, Check, Eye, EyeOff, Headset, Info, Landmark, Loader2, ScanSearch, ShieldCheck, TriangleAlert, type LucideIcon } from 'lucide-react'
import { ADMIN, ALL_ROLES, ROLES, type RoleDef, type RoleId } from '../data/roles'
import { useAuth, type SessionNotice } from '../services/auth'
import { ApiError } from '../services/api'
import LoginHero from './login/LoginHero'

const ICONS: Record<RoleId, LucideIcon> = {
  admin: ShieldCheck,
  support: Headset,
  analyst: BarChart3,
  fraud: ScanSearch,
  loan: Landmark,
}

type Phase = 'idle' | 'checking' | 'ok'

const NOTICES: Record<Exclude<SessionNotice, null>, string> = {
  expired: 'Your session expired. Please sign in again.',
  ended: 'Your session has ended. Please sign in again.',
  unavailable: 'Cannot reach the NISHJAY server right now. Check that the backend is running.',
}

/** Maps API errors to messages. Authentication failures stay generic on purpose (no account enumeration). */
function loginErrorMessage(e: unknown): string {
  if (!(e instanceof ApiError)) return 'Something went wrong. Please try again.'
  switch (e.code) {
    case 'invalid_credentials':
    case 'validation_error':
      return 'That email and password do not match an active account.'
    case 'rate_limited': {
      const mins = e.retryAfter ? Math.max(1, Math.ceil(e.retryAfter / 60)) : null
      return `Too many failed attempts. Try again${mins ? ` in about ${mins} minute${mins === 1 ? '' : 's'}` : ' later'}.`
    }
    case 'network_error':
      return 'Cannot reach the NISHJAY server. Check that the backend is running and try again.'
    case 'origin_rejected':
      return 'Sign-in was blocked by a security check. Open NISHJAY from its usual address and try again.'
    default:
      return e.status >= 500 ? 'The sign-in service is unavailable right now. Please try again shortly.' : e.message
  }
}

export default function Login() {
  const nav = useNavigate()
  const { signIn, activate, logout, notice, clearNotice } = useAuth()
  const [mode, setMode] = useState<'admin' | 'role'>('role')
  const [picked, setPicked] = useState<RoleDef | null>(null)
  const [email, setEmail] = useState('')
  const [pw, setPw] = useState('')
  const [show, setShow] = useState(false)
  const [caps, setCaps] = useState(false)
  const [err, setErr] = useState('')
  const [shake, setShake] = useState(0)
  const [phase, setPhase] = useState<Phase>('idle')
  const timer = useRef<number | undefined>(undefined)

  useEffect(() => () => window.clearTimeout(timer.current), [])

  const target: RoleDef | null = mode === 'admin' ? ADMIN : picked

  const reset = () => {
    setEmail('')
    setPw('')
    setErr('')
    setPhase('idle')
  }

  const fail = (msg: string) => {
    setPhase('idle')
    setErr(msg)
    setShake((s) => s + 1)
  }

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (!target || phase !== 'idle') return
    if (!email.trim() || !pw) {
      fail('Enter your work email and password to continue.')
      return
    }
    setErr('')
    clearNotice()
    setPhase('checking')
    try {
      // The server checks the credentials and decides the role; the selected role card is only a UX hint.
      const pending = await signIn(email, pw)
      if (pending.role.id !== target.id) {
        await logout()
        fail(`This account is not registered as ${target.label}. Choose the matching role to continue.`)
        return
      }
      setPw('')
      setPhase('ok')
      timer.current = window.setTimeout(() => {
        activate(pending)
        nav(pending.role.home)
      }, 700)
    } catch (error) {
      setPw('')
      fail(loginErrorMessage(error))
    }
  }

  const fillEmail = (r: RoleDef) => {
    if (r.id === 'admin') {
      setMode('admin')
    } else {
      setMode('role')
      setPicked(r)
    }
    setEmail(r.email)
    setPw('')
    setErr('')
    setPhase('idle')
  }

  const Icon = target ? ICONS[target.id] : ShieldCheck
  const onKey = (e: KeyboardEvent) => setCaps(e.getModifierState('CapsLock'))

  return (
    <div className="login">
      <LoginHero />

      <section className="login-form-wrap">
        <motion.div className="login-card" initial={{ opacity: 0, x: 28 }} animate={{ opacity: 1, x: 0 }} transition={{ duration: 0.8, delay: 0.5, ease: [0.22, 1, 0.36, 1] }}>
          {notice && (
            <div className="notice" role="status">
              <Info size={14} /> {NOTICES[notice]}
            </div>
          )}
          <div className="seg" role="tablist">
            {(['role', 'admin'] as const).map((m) => (
              <button
                key={m}
                role="tab"
                aria-selected={mode === m}
                className={mode === m ? 'on' : ''}
                onClick={() => {
                  setMode(m)
                  setPicked(null)
                  reset()
                }}
              >
                {mode === m && <motion.span layoutId="seg-pill" className="seg-pill" transition={{ type: 'spring', stiffness: 420, damping: 36 }} />}
                <span className="seg-t">{m === 'role' ? 'Role-based login' : 'Admin login'}</span>
              </button>
            ))}
          </div>

          <AnimatePresence mode="wait" initial={false}>
            {!target ? (
              <motion.div key="roles" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -8 }} transition={{ duration: 0.22 }}>
                <h2 className="display h2">Choose your role</h2>
                <p className="muted">Each role opens its own workspace with its own masking policy.</p>
                <div className="role-grid">
                  {ROLES.map((r, i) => {
                    const RI = ICONS[r.id]
                    return (
                      <motion.button
                        key={r.id}
                        className="role-card"
                        initial={{ opacity: 0, y: 14 }}
                        animate={{ opacity: 1, y: 0 }}
                        transition={{ duration: 0.45, delay: 0.7 + i * 0.06, ease: [0.22, 1, 0.36, 1] }}
                        onClick={() => {
                          setPicked(r)
                          reset()
                        }}
                      >
                        <span className="role-ic"><RI size={17} /></span>
                        <strong>{r.label}</strong>
                        <small>{r.blurb}</small>
                        <ArrowRight className="role-go" size={15} />
                      </motion.button>
                    )
                  })}
                </div>
              </motion.div>
            ) : (
              <motion.form key={target.id} onSubmit={submit} noValidate initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -8 }} transition={{ duration: 0.22 }}>
                {mode === 'role' && (
                  <button type="button" className="back" onClick={() => { setPicked(null); reset() }}>
                    <ArrowLeft size={14} /> All roles
                  </button>
                )}
                <div className="form-head">
                  <span className="role-ic lg"><Icon size={20} /></span>
                  <div>
                    <h2 className="display h2">{target.label}</h2>
                    <p className="muted">{target.blurb}</p>
                  </div>
                </div>

                <motion.div key={shake} animate={shake ? { x: [0, -9, 9, -6, 6, 0] } : { x: 0 }} transition={{ duration: 0.4 }}>
                  <label className="field">
                    <span>Work email</span>
                    <input className="input" type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} placeholder={target.email} />
                  </label>
                  <label className="field">
                    <span>Password</span>
                    <div className="pw">
                      <input className="input" type={show ? 'text' : 'password'} autoComplete="current-password" value={pw} onChange={(e) => setPw(e.target.value)} onKeyDown={onKey} onKeyUp={onKey} />
                      <button type="button" className="icon-btn" onClick={() => setShow((s) => !s)} aria-label={show ? 'Hide password' : 'Show password'}>
                        {show ? <EyeOff size={15} /> : <Eye size={15} />}
                      </button>
                    </div>
                  </label>
                  {caps && <div className="caps"><TriangleAlert size={13} /> Caps Lock is on</div>}
                </motion.div>

                <AnimatePresence>
                  {err && (
                    <motion.div className="error" role="alert" initial={{ opacity: 0, height: 0, marginTop: 0 }} animate={{ opacity: 1, height: 'auto', marginTop: 14 }} exit={{ opacity: 0, height: 0, marginTop: 0 }}>
                      {err}
                    </motion.div>
                  )}
                </AnimatePresence>

                <div className="row gap-sm" style={{ marginTop: 20 }}>
                  <button className={`btn btn-primary btn-lg grow ${phase === 'ok' ? 'is-ok' : ''}`} type="submit" disabled={phase !== 'idle'}>
                    {phase === 'idle' && <>Sign in <ArrowRight size={15} /></>}
                    {phase === 'checking' && <><Loader2 size={15} className="spin" /> Checking access</>}
                    {phase === 'ok' && <><Check size={15} /> Signed in</>}
                  </button>
                </div>
              </motion.form>
            )}
          </AnimatePresence>

          {import.meta.env.DEV && (
            <details className="demo-box">
              <summary>Local development accounts</summary>
              <p className="small muted">
                No passwords are built into NISHJAY. An administrator creates accounts and sets passwords with
                {' '}<span className="mono">python -m app.cli</span> (see backend/README.md). Select a row to fill in the email.
              </p>
              <table className="table compact">
                <tbody>
                  {ALL_ROLES.map((r) => (
                    <tr key={r.id} className="pick" onClick={() => fillEmail(r)} tabIndex={0} onKeyDown={(e) => e.key === 'Enter' && fillEmail(r)}>
                      <td>{r.label}</td>
                      <td className="mono">{r.email}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </details>
          )}
        </motion.div>
      </section>
    </div>
  )
}
