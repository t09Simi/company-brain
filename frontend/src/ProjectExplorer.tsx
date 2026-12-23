import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { KnowledgeAssistant, ProjectKnowledgeAssistant } from './KnowledgeAssistant'

const API = '/api/v1'
const FILTERS = [
  { label: 'Skills', key: 'skills', param: 'skill' },
  { label: 'Technologies', key: 'technologies', param: 'technology' },
  { label: 'Verticals', key: 'verticals', param: 'vertical' },
  { label: 'Statuses', key: 'statuses', param: 'status' },
] as const

type FilterKey = typeof FILTERS[number]['key']
type FilterOptions = Record<FilterKey, string[]>
type Project = { id: number; name: string; description: string; vertical: string; status: string }
type Page = { items: Project[]; total: number; page: number; page_size: number }
type Detail = Project & {
  team: string
  lead: string | null
  required_skills: string[]
  preferred_skills: string[]
  technologies: string[]
  documents: { id: number; title: string }[]
}
type Resource<T> = { url: string; data: T } | { url: string; status: number }
type ProjectExplorerProps = {
  csrfToken: string
  onSessionExpired: () => void
}


function useResource<T>(url: string) {
  const [result, setResult] = useState<Resource<T>>()
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    async function load() {
      try {
        const response = await fetch(url, { signal: controller.signal })
        const next = response.ok
          ? { url, data: await response.json() as T }
          : { url, status: response.status }
        if (!controller.signal.aborted) setResult(next)
      } catch {
        if (!controller.signal.aborted) setResult({ url, status: 0 })
      }
    }
    void load()
    return () => controller.abort()
  }, [url, attempt])

  return {
    result: result?.url === url ? result : undefined,
    retry: () => { setResult(undefined); setAttempt(previous => previous + 1) },
  }
}

function ProjectDetails({ id, csrfToken, onSessionExpired }: ProjectExplorerProps & { id: string }) {
  const { result, retry } = useResource<Detail>(`${API}/projects/${id}`)
  return (
    <section className="project-explorer" aria-label="Project details">
      <p><a href="/">Back to projects</a></p>
      {!result && <p role="status">Loading project…</p>}
      {result && 'status' in result && (
        result.status === 404
          ? <p role="status">This project page is unavailable. If you think you should have access, contact your team administrator.</p>
          : <p role="alert">Could not load the project. <button type="button" onClick={retry}>Try again</button></p>
      )}
      {result && 'data' in result && (
        <>
          <h2>{result.data.name}</h2>
          <p>{result.data.description}</p>
          <p><a href={'/opportunities?project_id=' + result.data.id}>View open opportunities</a></p>
          <dl className="project-metadata">
            <dt>Team</dt><dd>{result.data.team}</dd>
            <dt>Vertical</dt><dd>{result.data.vertical}</dd>
            <dt>Status</dt><dd>{result.data.status}</dd>
            {result.data.lead && <><dt>Project lead</dt><dd>{result.data.lead}</dd></>}
            <dt>Required skills</dt><dd>{result.data.required_skills.join(', ') || 'None listed'}</dd>
            <dt>Preferred skills</dt><dd>{result.data.preferred_skills.join(', ') || 'None listed'}</dd>
            <dt>Technologies</dt><dd>{result.data.technologies.join(', ') || 'None listed'}</dd>
          </dl>
          <ProjectKnowledgeAssistant
            key={result.data.id}
            project={{ id: result.data.id, name: result.data.name }}
            csrfToken={csrfToken}
            onSessionExpired={onSessionExpired}
          />
            <h3>Documents</h3>
          {result.data.documents.length === 0 ? (
            <p>No documents available.</p>
          ) : (
            <ul>
              {result.data.documents.map((document) => (
                <li key={document.id}>
                  <a href={`${API}/documents/${document.id}`}>{document.title}</a>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  )
}

function ProjectList() {
  const [search, setSearch] = useState(() => new URLSearchParams(window.location.search))
  const [draft, setDraft] = useState(search.get('q') ?? '')
  const apiSearch = new URLSearchParams(search)
  apiSearch.set('page_size', '3')
  const query = apiSearch.toString()
  const { result: projects, retry } = useResource<Page>(`${API}/projects?${query}`)
  const { result: options, retry: retryOptions } = useResource<FilterOptions>(`${API}/project-filters`)

  function updateSearch(next: URLSearchParams) {
    window.history.replaceState(null, '', next.size ? `?${next}` : window.location.pathname)
    setSearch(next)
  }

  function submitSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const next = new URLSearchParams(search)
    if (draft.trim()) next.set('q', draft.trim())
    else next.delete('q')
    next.delete('page')
    updateSearch(next)
  }

  function changeFilter(param: string, value: string, selected: boolean) {
    const next = new URLSearchParams(search)
    if (selected) next.append(param, value)
    else next.delete(param, value)
    next.delete('page')
    updateSearch(next)
  }

  function goToPage(page: number) {
    const next = new URLSearchParams(search)
    next.set('page', String(page))
    updateSearch(next)
  }

  const page = projects && 'data' in projects ? projects.data : undefined
  const pageCount = page ? Math.ceil(page.total / page.page_size) : 0

  return (
    <section className="project-explorer" aria-labelledby="project-heading">
      <h2 id="project-heading">Discover projects</h2>
      <form className="project-search" onSubmit={submitSearch}>
        <label>
          Project name or description
          <input type="search" value={draft} maxLength={200} onChange={event => setDraft(event.target.value)} />
        </label>
        <button type="submit">Search</button>
      </form>
      {!options && <p role="status">Loading filters…</p>}
      {options && 'status' in options && (
        <p role="alert">Could not load filters. <button type="button" onClick={retryOptions}>Try again</button></p>
      )}
      {options && 'data' in options && (
        <div className="project-filters">
          {FILTERS.map(({ label, key, param }) => (
            options.data[key].length > 0 && (
              <fieldset key={key}>
                <legend>{label}</legend>
                {options.data[key].map(value => (
                  <label key={value}>
                    <input
                      type="checkbox"
                      checked={search.getAll(param).includes(value)}
                      onChange={event => changeFilter(param, value, event.target.checked)}
                    />
                    {value}
                  </label>
                ))}
              </fieldset>
            )
          ))}
        </div>
      )}
      {!projects && <p role="status">Loading projects…</p>}
      {projects && 'status' in projects && (
        <p role="alert">Could not load projects. <button type="button" onClick={retry}>Try again</button></p>
      )}
      {page && (
        <>
          <p role="status">{page.total === 0 ? 'No projects match your search.' : `${page.total} ${page.total === 1 ? 'project' : 'projects'}`}</p>
          {page.items.length > 0 && (
            <ul className="project-results">
              {page.items.map(project => (
                <li key={project.id}>
                  <h3><a href={`/projects/${project.id}`}>{project.name}</a></h3>
                  <p>{project.vertical} · {project.status}</p>
                  <p>{project.description}</p>
                </li>
              ))}
            </ul>
          )}
          {page.total > 0 && page.page > pageCount && (
            <p>No results on this page. <button type="button" onClick={() => goToPage(1)}>Go to page 1</button></p>
          )}
          {pageCount > 1 && page.page <= pageCount && (
            <nav className="project-pagination" aria-label="Project result pages">
              <button type="button" disabled={page.page === 1} onClick={() => goToPage(page.page - 1)}>Previous</button>
              <span>Page {page.page} of {pageCount}</span>
              <button type="button" disabled={page.page === pageCount} onClick={() => goToPage(page.page + 1)}>Next</button>
            </nav>
          )}
        </>
      )}
    </section>
  )
}

export default function ProjectExplorer(props: ProjectExplorerProps) {
  const path = window.location.pathname
  const detail = /^\/projects\/(\d+)\/?$/.exec(path)
  if (detail) return <ProjectDetails id={detail[1]} {...props} />

  return (
    <>
      {path === '/' && (
        <div className="project-ask">
          <KnowledgeAssistant {...props} />
        </div>
      )}
      <ProjectList />
    </>
  )
}
