import { useEffect, useRef, useState } from 'react'
import type { MouseEvent } from 'react'
import { OPPORTUNITIES, requestJson } from './opportunityApi'
import type { JsonResult, Opportunity } from './opportunityApi'
import {
  API_MY_INTERESTS, MY_INTERESTS, interestEndpoint, markInterestReviewed, submitInterest,
} from './opportunityInterestApi'
import type { InterestReceipt, LeadInterest, PersonalInterest } from './opportunityInterestApi'

type Navigation = (event: MouseEvent<HTMLAnchorElement>) => void
type OpenOpportunity = (event: MouseEvent<HTMLAnchorElement>, id: number) => void
type SessionProps = { onSessionExpired: () => void }
type OpportunityProps = SessionProps & { opportunityId: number; csrfToken: string }
type InterestList<T> = { items: T[] }

const interestDate = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeZone: 'UTC' })

function useInterestList<T>(url: string, onSessionExpired: () => void) {
  const [result, setResult] = useState<JsonResult<InterestList<T>>>()
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    void requestJson<InterestList<T>>(url, controller.signal).then(value => {
      if (controller.signal.aborted) return
      if ('status' in value && value.status === 401) onSessionExpired()
      else setResult(value)
    })
    return () => controller.abort()
  }, [url, attempt, onSessionExpired])

  function retry() {
    setResult(undefined)
    setAttempt(value => value + 1)
  }

  return { result, setResult, retry }
}

function InterestBadge({ status }: Pick<InterestReceipt, 'status'>) {
  return (
    <span className={'opportunity-status interest-status-' + status}>
      {status === 'reviewed' ? 'Reviewed' : 'Submitted'}
    </span>
  )
}

function InterestDates({ interest }: { interest: InterestReceipt }) {
  return (
    <p className="opportunity-muted interest-dates">
      Submitted <time dateTime={interest.created_at}>{interestDate.format(new Date(interest.created_at))}</time>
      {interest.reviewed_at && (
        <> · Reviewed <time dateTime={interest.reviewed_at}>{interestDate.format(new Date(interest.reviewed_at))}</time></>
      )}
    </p>
  )
}

function LoadError({ message, retry }: { message: string; retry: () => void }) {
  return (
    <div className="opportunity-retry">
      <p role="alert">{message}</p>
      <button type="button" onClick={retry}>Retry</button>
    </div>
  )
}

export function MyInterests({ browseHref, browse, open, onSessionExpired }: SessionProps & {
  browseHref: string
  browse: Navigation
  open: OpenOpportunity
}) {
  const { result, retry } = useInterestList<PersonalInterest>(API_MY_INTERESTS, onSessionExpired)
  const title = useRef<HTMLHeadingElement>(null)
  useEffect(() => { title.current?.focus({ preventScroll: true }) }, [])

  return (
    <section className="opportunity-explorer" aria-labelledby="my-interests-heading">
      <h2 id="my-interests-heading" tabIndex={-1} ref={title}>My interests</h2>
      {!result ? <p role="status">Loading your interests…</p> : 'status' in result ? (
        <LoadError message="Could not load your interests." retry={retry} />
      ) : result.data.items.length === 0 ? (
        <>
          <p>You have no visible submissions yet.</p>
          <p><a href={browseHref} onClick={browse}>Browse opportunities</a></p>
        </>
      ) : (
        <ul className="opportunity-results">
          {result.data.items.map(item => (
            <li className="opportunity-card" key={item.id}>
              <div className="opportunity-card-heading">
                <div>
                  <h3>
                    <a href={OPPORTUNITIES + '/' + item.opportunity_id}
                      onClick={event => open(event, item.opportunity_id)}>{item.opportunity_title}</a>
                  </h3>
                  <p className="opportunity-muted">{item.project_name}</p>
                </div>
                <div className="interest-badges">
                  <InterestBadge status={item.status} />
                  {item.opportunity_status === 'closed' && <span className="opportunity-status">Closed</span>}
                </div>
              </div>
              <InterestDates interest={item} />
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

export function PersonalInterestPanel({
  opportunityId, opportunityStatus, csrfToken, onSessionExpired, onClosed, onUnavailable, openMyInterests,
}: OpportunityProps & {
  opportunityStatus: Opportunity['status']
  onClosed: () => void
  onUnavailable: () => void
  openMyInterests: Navigation
}) {
  const { result, retry } = useInterestList<PersonalInterest>(API_MY_INTERESTS, onSessionExpired)
  const [submitted, setSubmitted] = useState<InterestReceipt>()
  const [phase, setPhase] = useState<'idle' | 'saving' | 'failed' | 'closed'>('idle')
  const request = useRef<AbortController>(null)
  useEffect(() => () => request.current?.abort(), [])

  const saved = result && 'data' in result
    ? result.data.items.find(item => item.opportunity_id === opportunityId)
    : undefined
  const receipt = submitted ?? saved

  async function sendInterest() {
    if (request.current || opportunityStatus === 'closed') return
    const controller = new AbortController()
    request.current = controller
    setPhase('saving')
    const response = await submitInterest(opportunityId, csrfToken, controller.signal)
    if (controller.signal.aborted) return
    request.current = null
    if ('data' in response) {
      setSubmitted(response.data)
      setPhase('idle')
    } else if (response.status === 409) {
      setPhase('closed')
      onClosed()
    } else if (response.status === 404) {
      onUnavailable()
    } else if (response.status === 401) {
      onSessionExpired()
    } else {
      setPhase('failed')
    }
  }

  return (
    <section className="opportunity-interest-panel" aria-labelledby="personal-interest-heading">
      <h3 id="personal-interest-heading">{receipt ? 'Your interest' : 'Express interest'}</h3>
      {receipt ? (
        <>
          <p role="status">
            <InterestBadge status={receipt.status} />{' '}
            {receipt.status === 'reviewed'
              ? 'The project lead reviewed your interest.'
              : 'The project lead can now review your interest.'}
          </p>
          <InterestDates interest={receipt} />
          <p><a href={MY_INTERESTS} onClick={openMyInterests}>View My interests</a></p>
        </>
      ) : !result ? (
        <p role="status">Checking your interest…</p>
      ) : 'status' in result ? (
        <LoadError message="Could not check your interest." retry={retry} />
      ) : opportunityStatus === 'closed' ? (
        <>
          <p role="status">
            {phase === 'closed' ? 'This opportunity closed before your interest could be submitted.'
              : 'Submissions are closed for this opportunity.'}
          </p>
          {phase === 'closed' && <p><a href={OPPORTUNITIES}>Browse open opportunities</a></p>}
        </>
      ) : (
        <>
          <p>Your name and interest will be visible to the project lead.</p>
          {phase === 'failed' && <p role="alert" className="error">Could not confirm your submission. You can safely retry.</p>}
          <button type="button" disabled={phase === 'saving'} onClick={() => void sendInterest()}>
            {phase === 'saving' ? 'Submitting…' : phase === 'failed' ? 'Retry submission' : 'Submit interest'}
          </button>
        </>
      )}
    </section>
  )
}

export function LeadReviewPanel({ opportunityId, csrfToken, onSessionExpired }: OpportunityProps) {
  const { result, setResult, retry } = useInterestList<LeadInterest>(interestEndpoint(opportunityId), onSessionExpired)
  const [attempts, setAttempts] = useState<Partial<Record<number, 'saving' | 'failed'>>>({})
  const [notice, setNotice] = useState('')
  const requests = useRef(new Map<number, AbortController>())
  useEffect(() => {
    const active = requests.current
    return () => {
      for (const controller of active.values()) controller.abort()
      active.clear()
    }
  }, [])

  async function review(interest: LeadInterest) {
    if (requests.current.has(interest.id)) return
    const controller = new AbortController()
    requests.current.set(interest.id, controller)
    setAttempts(current => ({ ...current, [interest.id]: 'saving' }))
    setNotice('')
    const response = await markInterestReviewed(opportunityId, interest.id, csrfToken, controller.signal)
    if (controller.signal.aborted) return
    requests.current.delete(interest.id)
    if ('data' in response) {
      setResult(current => current && 'data' in current
        ? { data: { items: [response.data, ...current.data.items.filter(item => item.id !== interest.id)] } }
        : current)
      setAttempts(current => {
        const next = { ...current }
        delete next[interest.id]
        return next
      })
      setNotice(interest.employee_name + '’s interest was marked reviewed.')
    } else if (response.status === 401) {
      onSessionExpired()
    } else if (response.status === 404) {
      for (const active of requests.current.values()) active.abort()
      requests.current.clear()
      setAttempts({})
      setResult({ status: 404 })
    } else {
      setAttempts(current => ({ ...current, [interest.id]: 'failed' }))
    }
  }

  if (!result) return null
  if ('status' in result) {
    if (result.status === 404) return null
    return <LoadError message="Could not check additional opportunity actions." retry={retry} />
  }

  const waiting = result.data.items.filter(interest => interest.status === 'submitted')
  const reviewed = result.data.items.filter(interest => interest.status === 'reviewed')
  return (
    <section className="opportunity-interest-panel" aria-labelledby="lead-review-heading">
      <h3 id="lead-review-heading">Submitted interest</h3>
      {result.data.items.length === 0 ? <p>No interest has been submitted for this opportunity yet.</p> : (
        <>
          <div className="interest-review-group">
            <h4>To review</h4>
            {waiting.length === 0 ? <p>All submissions reviewed.</p> : (
              <ul className="opportunity-results">
                {waiting.map(interest => {
                  const phase = attempts[interest.id]
                  const label = phase === 'saving' ? 'Saving review…' : phase === 'failed' ? 'Retry review' : 'Mark reviewed'
                  return (
                    <li className="opportunity-card" key={interest.id}>
                      <div className="opportunity-card-heading">
                        <strong>{interest.employee_name}</strong>
                        <div className="interest-badges">
                          <InterestBadge status={interest.status} />
                          <button type="button" className="secondary" disabled={phase === 'saving'}
                            aria-label={label + ' for ' + interest.employee_name} onClick={() => void review(interest)}>
                            {label}
                          </button>
                        </div>
                      </div>
                      <InterestDates interest={interest} />
                      {phase === 'failed' && <p role="alert" className="error">Could not save this review. Try again.</p>}
                    </li>
                  )
                })}
              </ul>
            )}
          </div>
          {reviewed.length > 0 && (
            <div className="interest-review-group">
              <h4>Reviewed</h4>
              <ul className="opportunity-results">
                {reviewed.map(interest => (
                  <li className="opportunity-card" key={interest.id}>
                    <div className="opportunity-card-heading">
                      <strong>{interest.employee_name}</strong>
                      <InterestBadge status={interest.status} />
                    </div>
                    <InterestDates interest={interest} />
                  </li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
      {notice && <p role="status" className="opportunity-muted">{notice}</p>}
    </section>
  )
}
