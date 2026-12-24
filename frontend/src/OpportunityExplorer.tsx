import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { FormEvent, MouseEvent } from 'react'
import {
  API_OPPORTUNITIES, MAX_SKILLS, OPPORTUNITIES, PAGE_SIZE,
  filterParams, normalizeSkill, positiveId, readFilters, requestJson,
} from './opportunityApi'
import type { Filters, MatchBreakdown, Opportunity, OpportunityDetail, OpportunityPage } from './opportunityApi'
import { MY_INTERESTS } from './opportunityInterestApi'
import { LeadReviewPanel, MyInterests, PersonalInterestPanel } from './OpportunityInterests'
import './OpportunityExplorer.css'

type SessionProps = { onSessionExpired: () => void }
type OpenOpportunity = (event: MouseEvent<HTMLAnchorElement>, id: number) => void
type ChangeFilters = (change: (filters: Filters) => Filters) => void
type Route = { view: 'list'; search: string } | { view: 'interests' }
  | { view: 'detail'; id: number | null; fromInterests: boolean }

const points = new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 })
const postedDate = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeZone: 'UTC' })

function readRoute(): Route {
  const { pathname, search } = window.location
  if (pathname === OPPORTUNITIES || pathname === OPPORTUNITIES + '/') {
    return { view: 'list', search }
  }

  if (pathname === MY_INTERESTS || pathname === MY_INTERESTS + '/') {
    return { view: 'interests' }
  }

  const segment = /^\/opportunities\/(\d+)\/?$/.exec(pathname)?.[1]
  return { view: 'detail', id: positiveId(segment ?? null), fromInterests: !!window.history.state?.fromMyInterests }
}

function isPlainClick(event: MouseEvent<HTMLAnchorElement>) {
  return event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey
}

function criterionName(value: string) {
  return value === 'sql' ? 'SQL' : value.charAt(0).toUpperCase() + value.slice(1)
}

function matchLabel(score: number | null) {
  return score === null ? 'No score' : score + '% match'
}

function MatchReasons({ match }: { match: MatchBreakdown }) {
  if (match.score === null) return <p>This opportunity has no skills or interests set for matching.</p>

  const categories = [
    { label: 'Required skills', component: match.required_skills },
    { label: 'Preferred skills', component: match.preferred_skills },
    { label: 'Interests', component: match.interests },
  ]
  return (
    <dl className="opportunity-reasons">
      {categories.map(({ label, component }) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>
            {component.available_points === 0 ? 'None listed · excluded from the score' : (
              <>
                <p>{points.format(component.earned_points)} of {points.format(component.available_points)} points</p>
                <p>Matched: {component.matched.map(criterionName).join(', ') || 'None'}</p>
                <p>Missing: {component.missing.map(criterionName).join(', ') || 'None'}</p>
              </>
            )}
          </dd>
        </div>
      ))}
    </dl>
  )
}

function StatusBadge({ status }: { status: Opportunity['status'] }) {
  return <span className={'opportunity-status ' + status}>{status === 'open' ? 'Open' : 'Closed'}</span>
}

function ProjectScope({ projectId, clear, onSessionExpired }: SessionProps & {
  projectId: number
  clear: () => void
}) {
  const [name, setName] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    void requestJson<{ name: string }>('/api/v1/projects/' + projectId, controller.signal).then(result => {
      if (controller.signal.aborted) return
      if ('data' in result) setName(result.data.name)
      else if (result.status === 401) onSessionExpired()
    })
    return () => controller.abort()
  }, [projectId, onSessionExpired])

  return (
    <div className="opportunity-scope">
      <span>{name ? 'Project · ' + name : 'Project filter applied'}</span>
      <button type="button" className="secondary" onClick={clear}>Clear project filter</button>
    </div>
  )
}

function OpportunityCard({ item, open }: { item: Opportunity; open: OpenOpportunity }) {
  return (
    <li className="opportunity-card">
      <div className="opportunity-card-heading">
        <div>
          <h3>
            <a id={'opportunity-' + item.id} href={OPPORTUNITIES + '/' + item.id}
              onClick={event => open(event, item.id)}>{item.title}</a>
          </h3>
          <p className="opportunity-muted">
            {item.project_name} · Posted <time dateTime={item.posted_at}>{postedDate.format(new Date(item.posted_at))}</time>
          </p>
        </div>
        <strong className="opportunity-score">{matchLabel(item.match.score)}</strong>
      </div>
      <StatusBadge status={item.status} />
      <details className="opportunity-breakdown">
        <summary aria-label={(item.match.score === null ? 'Why there’s no score for ' : 'Match breakdown for ') + item.title}>
          {item.match.score === null ? 'Why there’s no score' : 'Match breakdown'}
        </summary>
        <MatchReasons match={item.match} />
      </details>
    </li>
  )
}

function OpportunityResults({ query, open, broadenStatus, clearSearch, onSessionExpired }: SessionProps & {
  query: string
  open: OpenOpportunity
  broadenStatus?: () => void
  clearSearch?: () => void
}) {
  const [request, setRequest] = useState({ page: 1 })
  const [phase, setPhase] = useState<'loading' | 'ready' | 'failed'>('loading')
  const [loaded, setLoaded] = useState<OpportunityPage>()

  useEffect(() => {
    const controller = new AbortController()
    const params = new URLSearchParams(query)
    params.set('page_size', String(PAGE_SIZE))
    params.set('page', String(request.page))
    void requestJson<OpportunityPage>(API_OPPORTUNITIES + '?' + params, controller.signal).then(result => {
      if (controller.signal.aborted) return
      if ('status' in result) {
        if (result.status === 401) onSessionExpired()
        else setPhase('failed')
        return
      }

      const next = result.data
      setLoaded(previous => {
        if (request.page === 1 || !previous) return next
        const ids = new Set(previous.items.map(item => item.id))
        return { ...next, items: [...previous.items, ...next.items.filter(item => !ids.has(item.id))] }
      })
      setPhase('ready')
    })
    return () => controller.abort()
  }, [query, request, onSessionExpired])

  function load(page: number) {
    setPhase('loading')
    setRequest({ page })
  }

  if (!loaded) {
    return phase === 'failed' ? (
      <div className="opportunity-retry">
        <p role="alert">Could not load results for these filters.</p>
        <button type="button" onClick={() => load(1)}>Retry</button>
      </div>
    ) : <p role="status">Loading opportunities…</p>
  }

  return (
    <>
      {loaded.profile_empty && (
        <p className="opportunity-notice">Your profile has no skills or interests yet. Opportunities with matching criteria show 0%.</p>
      )}
      {loaded.total === 0 ? (
        <div className="opportunity-empty">
          <p role="status">No opportunities match these filters.</p>
          {broadenStatus ? (
            <button type="button" className="secondary" onClick={broadenStatus}>Search all statuses</button>
          ) : clearSearch && (
            <button type="button" className="secondary" onClick={clearSearch}>Clear search</button>
          )}
        </div>
      ) : (
        <>
          <p role="status" className="opportunity-muted">
            Showing {loaded.items.length} of {loaded.total} {loaded.total === 1 ? 'opportunity' : 'opportunities'}
          </p>
          <ul className="opportunity-results">
            {loaded.items.map(item => <OpportunityCard key={item.id} item={item} open={open} />)}
          </ul>
          {phase === 'failed' ? (
            <div className="opportunity-retry">
              <p role="alert">Could not load more opportunities.</p>
              <button type="button" onClick={() => load(request.page)}>Retry</button>
            </div>
          ) : (loaded.has_more || loaded.page > 1) && (
            <button type="button" className="secondary" disabled={phase === 'loading' || !loaded.has_more}
              onClick={() => load(loaded.page + 1)}>
              {phase === 'loading' ? 'Loading more…' : loaded.has_more ? 'Load more' : 'All opportunities loaded'}
            </button>
          )}
        </>
      )}
    </>
  )
}

function OpportunityList({ search, update, open, onSessionExpired }: SessionProps & {
  search: string
  update: ChangeFilters
  open: OpenOpportunity
}) {
  const filters = readFilters(search)
  const [searchDraft, setSearchDraft] = useState({ submitted: filters.q, value: filters.q })
  const [skillDraft, setSkillDraft] = useState('')
  const searchText = searchDraft.submitted === filters.q ? searchDraft.value : filters.q
  const query = filterParams(filters).toString()

  function searchListings(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const q = searchText.trim()
    setSearchDraft({ submitted: q, value: q })
    update(current => ({ ...current, q }))
  }

  function clearSearch() {
    setSearchDraft({ submitted: '', value: '' })
    update(current => ({ ...current, q: '' }))
  }

  function addSkill(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const skill = normalizeSkill(skillDraft)
    if (skill) update(current =>
      current.skills.includes(skill) || current.skills.length >= MAX_SKILLS
        ? current : { ...current, skills: [...current.skills, skill] },
    )
    setSkillDraft('')
  }

  return (
    <section className="opportunity-explorer" aria-labelledby="opportunity-heading">
      <h2 id="opportunity-heading">Opportunities</h2>
      {filters.projectId !== null && (
        <ProjectScope key={filters.projectId} projectId={filters.projectId}
          clear={() => update(current => ({ ...current, projectId: null }))} onSessionExpired={onSessionExpired} />
      )}
      <form className="opportunity-form" onSubmit={searchListings}>
        <label>
          Search opportunities
          <input name="q" type="search" value={searchText} maxLength={200}
            onChange={event => setSearchDraft({ submitted: filters.q, value: event.target.value })} />
        </label>
        <button type="submit">Search</button>
      </form>
      <div className="opportunity-filters">
        <label>
          Status
          <select value={filters.status}
            onChange={event => update(current => ({ ...current, status: event.target.value as Filters['status'] }))}>
            <option value="open">Open</option>
            <option value="all">All statuses</option>
            <option value="closed">Closed</option>
          </select>
        </label>
        <label>
          Sort by
          <select value={filters.sort}
            onChange={event => update(current => ({ ...current, sort: event.target.value as Filters['sort'] }))}>
            <option value="match">Best match</option>
            <option value="newest">Newest</option>
          </select>
        </label>
      </div>
      <form className="opportunity-form" onSubmit={addSkill}>
        <label>
          Skill
          <input type="text" value={skillDraft} maxLength={100}
            onChange={event => setSkillDraft(event.target.value)} />
        </label>
        <button type="submit" className="secondary" disabled={!skillDraft.trim() || filters.skills.length >= MAX_SKILLS}>
          Add skill
        </button>
      </form>
      {filters.skills.length > 0 && (
        <ul className="opportunity-skills" aria-label="Selected skills">
          {filters.skills.map(skill => (
            <li key={skill}>
              <button type="button" className="secondary" aria-label={'Remove skill ' + criterionName(skill)}
                onClick={() => update(current => ({ ...current, skills: current.skills.filter(value => value !== skill) }))}>
                {criterionName(skill)} <span aria-hidden="true">×</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      <OpportunityResults key={query} query={query} open={open} onSessionExpired={onSessionExpired}
        broadenStatus={filters.status === 'open' ? () => update(current => ({ ...current, status: 'all' })) : undefined}
        clearSearch={filters.q ? clearSearch : undefined} />
    </section>
  )
}

function OpportunityDetails({
  id, back, backHref, fromInterests, openMyInterests, csrfToken, onSessionExpired,
}: SessionProps & {

  id: number | null
  csrfToken: string
  fromInterests: boolean
  backHref: string
  back: (event: MouseEvent<HTMLAnchorElement>) => void
  openMyInterests: (event: MouseEvent<HTMLAnchorElement>) => void
}) {
  const [result, setResult] = useState<{ data: OpportunityDetail } | { status: number }>()
  const [attempt, setAttempt] = useState(0)
  const [closedDuringSubmission, setClosedDuringSubmission] = useState(false)
  const title = useRef<HTMLHeadingElement>(null)
  useEffect(() => { title.current?.focus({ preventScroll: true }) }, [])
  useEffect(() => {
    if (id === null) return
    const controller = new AbortController()
    void requestJson<OpportunityDetail>(API_OPPORTUNITIES + '/' + id, controller.signal).then(value => {
      if (controller.signal.aborted) return
      if ('status' in value && value.status === 401) onSessionExpired()
      else setResult(value)
    })
    return () => controller.abort()
  }, [id, attempt, onSessionExpired])

  const unavailable = id === null || (result && 'status' in result && result.status === 404)
  const item = result && 'data' in result ? result.data : undefined
  const status = closedDuringSubmission ? 'closed' : item?.status
  return (
    <section className="opportunity-explorer" aria-labelledby="opportunity-detail-heading">
     {!unavailable && (
        <p><a href={backHref} onClick={back}>{fromInterests ? 'Back to My interests' : 'Back to opportunities'}</a></p>
      )}
      <h2 id="opportunity-detail-heading" tabIndex={-1} ref={title}>
        {unavailable ? 'Opportunity unavailable' : item?.title ?? 'Opportunity details'}
      </h2>
      {unavailable ? (
        <p><a href={OPPORTUNITIES}>Browse opportunities</a></p>
      ) : !result ? (
        <p role="status">Loading opportunity…</p>
      ) : item && status ? (
        <>
          <p><a href={'/projects/' + item.project_id}>{item.project_name}</a></p>
          <p className="opportunity-description">{item.description}</p>
          <dl className="opportunity-facts">
            <div><dt>Match</dt><dd>{matchLabel(item.match.score)}</dd></div>
            <div><dt>Status</dt><dd><StatusBadge status={status} /></dd></div>
            <div><dt>Eligibility</dt><dd>
              {status === 'open' && item.eligible
              ? 'Eligible · This opportunity is open.' : 'Ineligible · This opportunity is closed.'}
            </dd></div>
          </dl>
          <PersonalInterestPanel opportunityId={item.id} opportunityStatus={status} csrfToken={csrfToken}
            onSessionExpired={onSessionExpired} onClosed={() => setClosedDuringSubmission(true)}
            onUnavailable={() => setResult({ status: 404 })} openMyInterests={openMyInterests} />
          <LeadReviewPanel opportunityId={item.id} csrfToken={csrfToken} onSessionExpired={onSessionExpired} />
          <h3>Match breakdown</h3>
          <MatchReasons match={item.match} />
        </>
      ) : (
        <div className="opportunity-retry">
          <p role="alert">Could not load opportunity details.</p>
          <button type="button" onClick={() => { setResult(undefined); setAttempt(value => value + 1) }}>Retry</button>
        </div>
      )}
    </section>
  )
}

export default function OpportunityExplorer({ csrfToken, onSessionExpired }: SessionProps & { csrfToken: string }) {
  const [route, setRoute] = useState(readRoute)
  const [listSearch, setListSearch] = useState(() => route.view === 'list' ? route.search : null)
  const returnPosition = useRef<{ id: number; top: number }>(null)
  const browseHref = OPPORTUNITIES + (listSearch ?? '')

  useEffect(() => {
    function restoreRoute() {
      const next = readRoute()
      if (next.view === 'list') setListSearch(next.search)
      setRoute(next)
    }
    window.addEventListener('popstate', restoreRoute)
    return () => window.removeEventListener('popstate', restoreRoute)
  }, [])

  useLayoutEffect(() => {
    const position = returnPosition.current
    if (route.view === 'list' && position) {
      document.getElementById('opportunity-' + position.id)?.focus({ preventScroll: true })
      window.scrollTo(0, position.top)
      returnPosition.current = null
    }
  }, [route.view])

  const update: ChangeFilters = (change) => {
    const params = filterParams(change(readFilters(window.location.search)))
    const search = params.size ? '?' + params : ''
    window.history.replaceState(window.history.state, '', OPPORTUNITIES + search)
    setListSearch(search)
  }

  const open: OpenOpportunity = (event, id) => {
    if (!isPlainClick(event)) return
    event.preventDefault()
    const fromInterests = route.view === 'interests'
    returnPosition.current = fromInterests ? null : { id, top: window.scrollY }
    window.history.pushState({ cb12FromExplorer: !fromInterests, fromMyInterests: fromInterests }, '', OPPORTUNITIES + '/' + id)
    setRoute({ view: 'detail', id, fromInterests })
    window.scrollTo(0, 0)
  }

  function back(event: MouseEvent<HTMLAnchorElement>) {
    if (!isPlainClick(event) || !(window.history.state?.cb12FromExplorer || window.history.state?.fromMyInterests)) return
    event.preventDefault()
    window.history.back()
  }

  function browse(event: MouseEvent<HTMLAnchorElement>) {
    if (!isPlainClick(event)) return
    event.preventDefault()
    if (route.view === 'list') return
    const search = listSearch ?? ''
    returnPosition.current = null
    window.history.pushState(null, '', OPPORTUNITIES + search)
    setListSearch(search)
    setRoute({ view: 'list', search })
    window.scrollTo(0, 0)
  }

  function openMyInterests(event: MouseEvent<HTMLAnchorElement>) {
    if (!isPlainClick(event)) return
    event.preventDefault()
    if (route.view === 'interests') return
    window.history.pushState(null, '', MY_INTERESTS)
    setRoute({ view: 'interests' })
    window.scrollTo(0, 0)
  }


  return (
    <>
      <nav className="opportunity-subnav" aria-label="Opportunities navigation">
        <a href={browseHref} onClick={browse} aria-current={route.view === 'list' ? 'page' : undefined}>Browse</a>
        <a href={MY_INTERESTS} onClick={openMyInterests} aria-current={route.view === 'interests' ? 'page' : undefined}>
          My interests
        </a>
      </nav>

      {listSearch !== null && (
        <div hidden={route.view !== 'list'}>
          <OpportunityList search={listSearch} update={update} open={open} onSessionExpired={onSessionExpired} />
        </div>
      )}
      {route.view === 'interests' && (
        <MyInterests browseHref={browseHref} browse={browse} open={open} onSessionExpired={onSessionExpired} />
      )}
      {route.view === 'detail' && (
        <OpportunityDetails key={route.id ?? 'unavailable'} id={route.id} back={back}
          backHref={route.fromInterests ? MY_INTERESTS : browseHref} fromInterests={route.fromInterests}
          openMyInterests={openMyInterests} csrfToken={csrfToken} onSessionExpired={onSessionExpired} />
      )}
    </>
  )
}
