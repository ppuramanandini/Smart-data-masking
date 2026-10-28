import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { AnimatePresence, motion } from 'framer-motion'
import { ArrowLeft, ArrowRight, BarChart3, Check, Database, Eye, EyeOff, Headset, Landmark, Loader2, Scale, ScanSearch, ShieldCheck, TriangleAlert, type LucideIcon } from 'lucide-react'
import { ADMIN, ALL_ROLES, ROLES, type RoleDef, type RoleId } from '../data/roles'
import { authenticate, useAuth } from '../services/auth'
import LoginHero from './login/LoginHero'

const ICONS: Record<RoleId, LucideIcon> = {
  admin: ShieldCheck,
  support: Headset,
  analyst: BarChart3,
  fraud: ScanSearch,
  loan: Landmark,
  compliance: Scale,
  dba: Database,
}

type Phase = 'idle' | 'checking' | 'ok'

export default function Login() {
  const nav = useNavigate()
  const { login } = useAuth()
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

  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (!target || phase !== 'idle') return
    if (!email.trim() || !pw) {
      fail('Enter your work email and password to continue.')
      return
    }
    setErr('')
    setPhase('checking')
    timer.current = window.setTimeout(() => {
      if (authenticate(target.id, email, pw)) {
        setPhase('ok')
        timer.current = window.setTimeout(() => {
          login(target.id)
          nav(target.home)
        }, 700)
      } else {
        fail('That email and password do not match the demo account for this role.')
      }
    }, 750)
  }

  const fillAccount = (r: RoleDef) => {
    if (r.id === 'admin') {
      setMode('admin')
    } else {
      setMode('role')
      setPicked(r)
    }
    setEmail(r.email)
    setPw(r.password)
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
                  <button className="btn btn-ghost btn-lg" type="button" onClick={() => { setEmail(target.email); setPw(target.password); setErr('') }}>
                    Fill demo login
                  </button>
                </div>
              </motion.form>
            )}
          </AnimatePresence>

          <details className="demo-box">
            <summary>Demo accounts for evaluators</summary>
            <p className="small muted">Frontend-only test credentials. Real SSO and MFA arrive with the FastAPI backend. Select a row to fill it in.</p>
            <table className="table compact">
              <tbody>
                {ALL_ROLES.map((r) => (
                  <tr key={r.id} className="pick" onClick={() => fillAccount(r)} tabIndex={0} onKeyDown={(e) => e.key === 'Enter' && fillAccount(r)}>
                    <td>{r.label}</td>
                    <td className="mono">{r.email}</td>
                    <td className="mono">{r.password}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        </motion.div>
      </section>
    </div>
  )
}
