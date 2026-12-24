import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import './App.css'
import ProjectExplorer from './ProjectExplorer'
import DocumentUpload from './DocumentUpload'
import OpportunityExplorer from './OpportunityExplorer'

const CSRF_HEADER = 'X-CSRF-Token'
const ACTIVITY_INTERVAL = 60_000

type Profile = {
  display_name: string
  email: string
  role: 'employee' | 'curator'
}

type Session = {
  profile: Profile
  csrfToken: string
}

async function getSession(signal?: AbortSignal): Promise<Session | null> {
  const response = await fetch('/me', { signal })
  if (response.status === 401) return null

  const csrfToken = response.headers.get(CSRF_HEADER)
  if (!response.ok || !csrfToken) throw new Error('Session check failed')

  const profile: Profile = await response.json()
  return { profile, csrfToken }
}

function App() {
  const [session, setSession] = useState<Session | null | 'loading' | 'unavailable' | 'expired'>('loading')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const activityButton = useRef<HTMLButtonElement>(null)
  const activeSession = typeof session === 'object' ? session : null
  const path = window.location.pathname
  const inOpportunities = path === '/opportunities' || path.startsWith('/opportunities/')
  const expireSession = useCallback(() => {
    setSession(current => current === activeSession ? 'expired' : current)
  }, [activeSession])


  useEffect(() => {
    const controller = new AbortController()
    void getSession(controller.signal).then(
      (current) => {
        if (!controller.signal.aborted) setSession(current)
      },
      () => {
        if (!controller.signal.aborted) setSession('unavailable')
      },
    )
    return () => controller.abort()
  }, [])

  useEffect(() => {
    if (!activeSession) return
    const controller = new AbortController()
    const csrfToken = activeSession.csrfToken
    const button = activityButton.current
    let lastReport = -Infinity

    async function checkSession() {
      try {
        const current = await getSession(controller.signal)
        if (current?.csrfToken === csrfToken) return
        setSession((previous) => previous === activeSession ? current : previous)
      } catch {
        // A temporary connection failure leaves the current view in place.
      }
    }

    function reportActivity(event: Event) {
      const now = performance.now()
      if (event.target === button || now - lastReport < ACTIVITY_INTERVAL) return
      void sendActivity()
    }

    async function sendActivity() {
      lastReport = performance.now()
      try {
        const response = await fetch('/auth/activity', {
          method: 'POST',
          headers: { [CSRF_HEADER]: csrfToken },
          signal: controller.signal,
        })
        if (response.status === 401 || response.status === 403) await checkSession()
      } catch {
        // The next eligible interaction can retry.
      }
    }

    button?.addEventListener('click', sendActivity)
    window.addEventListener('pointerdown', reportActivity)
    window.addEventListener('keydown', reportActivity)
    const checkTimer = window.setInterval(checkSession, ACTIVITY_INTERVAL)
    return () => {
      controller.abort()
      button?.removeEventListener('click', sendActivity)
      window.removeEventListener('pointerdown', reportActivity)
      window.removeEventListener('keydown', reportActivity)
      window.clearInterval(checkTimer)
    }
  }, [activeSession])

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    setBusy(true)
    setError('')
    try {
      const response = await fetch('/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email: form.get('email'), password: form.get('password') }),
      })
      if (response.status === 401) {
        setError('Check your email and password.')
        return
      }
      if (!response.ok) throw new Error('Sign-in failed')
      const current = await getSession()
      if (!current) throw new Error('Session cookie was unavailable')
      setSession(current)
    } catch {
      setError('Could not sign in. Try again.')
    } finally {
      setBusy(false)
    }
  }

  async function signOut() {
    if (!activeSession) return
    setBusy(true)
    setError('')
    try {
      const response = await fetch('/auth/logout', {
        method: 'POST',
        headers: { [CSRF_HEADER]: activeSession.csrfToken },
      })
      if (!response.ok && response.status !== 401) throw new Error('Sign-out failed')
      setSession(null)
    } catch {
      setError('Could not sign out. Try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className={activeSession ? 'auth-card signed-in' : 'auth-card'}>
      <h1>Company Brain</h1>
      {error && <p role="alert" className="error">{error}</p>}
      {session === 'loading' && <p role="status">Checking your session…</p>}
      {session === 'unavailable' && (
        <>
          <p role="alert">Could not check your session.</p>
          <button type="button" onClick={() => window.location.reload()}>Try again</button>
        </>
      )}
      {(session === null || session === 'expired') && (
        <form className="sign-in" onSubmit={signIn}>
          <h2>Sign in</h2>
          {session === 'expired' && (
            <p role="status">Your session expired. Sign in again to continue.</p>
          )}
          <label>
            Email
            <input name="email" type="email" autoComplete="username" required />
          </label>
          <label>
            Password
            <input name="password" type="password" autoComplete="current-password" required />
          </label>
          <button disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
          <dl className="demo-account">
            <dt>Demo email</dt><dd><code>ravi@example.test</code></dd>
            <dt>Demo password</dt><dd><code>CompanyBrainDemo-2026</code></dd>
          </dl>
        </form>
      )}
      {activeSession && (
        <>
          <h2>Welcome, {activeSession.profile.display_name}</h2>
          <p>{activeSession.profile.email}</p>
          <div className="actions">
            <button type="button" ref={activityButton} className="secondary">Record activity</button>
            <button type="button" disabled={busy} onClick={signOut}>
              {busy ? 'Signing out…' : 'Sign out'}
            </button>
          </div>
          <nav className="main-navigation" aria-label="Main navigation">
            <a href="/" aria-current={inOpportunities ? undefined : 'page'}>Projects</a>
            <a href="/opportunities" aria-current={inOpportunities ? 'page' : undefined}>Opportunities</a>
          </nav>
          {inOpportunities ? (
            <OpportunityExplorer key={activeSession.csrfToken} csrfToken={activeSession.csrfToken}
              onSessionExpired={expireSession} />
          ) : (
            <ProjectExplorer
              key={activeSession.csrfToken}
              csrfToken={activeSession.csrfToken}
              onSessionExpired={expireSession}
            />
          )}
          {!inOpportunities && activeSession.profile.role === 'curator' && (
            <DocumentUpload csrfToken={activeSession.csrfToken} />
          )}
        </>
      )}
    </main>
  )
}

export default App
