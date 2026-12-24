export const OPPORTUNITIES = '/opportunities'
export const API_OPPORTUNITIES = '/api/v1/opportunities'
export const PAGE_SIZE = 3
export const MAX_SKILLS = 50

export type BreakdownComponent = {
  matched: string[]
  missing: string[]
  earned_points: number
  available_points: number
}

export type MatchBreakdown = {
  score: number | null
  required_skills: BreakdownComponent
  preferred_skills: BreakdownComponent
  interests: BreakdownComponent
}

export type Opportunity = {
  id: number
  title: string
  project_id: number
  project_name: string
  status: 'open' | 'closed'
  posted_at: string
  match: MatchBreakdown
  eligible: boolean
  eligibility_reason: 'open' | 'closed'
}

export type OpportunityDetail = Opportunity & { description: string }

export type OpportunityPage = {
  items: Opportunity[]
  total: number
  page: number
  has_more: boolean
  profile_empty: boolean
}

export type Filters = {
  q: string
  projectId: number | null
  skills: string[]
  status: 'open' | 'closed' | 'all'
  sort: 'match' | 'newest'
}

export function positiveId(value: string | null): number | null {
  if (!value || !/^\d+$/.test(value)) return null
  const id = Number(value)
  return Number.isSafeInteger(id) && id > 0 ? id : null
}

export function normalizeSkill(value: string): string {
  return value.trim().toLowerCase()
}

export function readFilters(search: string): Filters {
  const params = new URLSearchParams(search)
  const status = params.get('status')
  return {
    q: (params.get('q') ?? '').trim().slice(0, 200),
    projectId: positiveId(params.get('project_id')),
    skills: [...new Set(params.getAll('skill').map(normalizeSkill).filter(Boolean))].slice(0, MAX_SKILLS),
    status: status === 'closed' || status === 'all' ? status : 'open',
    sort: params.get('sort') === 'newest' ? 'newest' : 'match',
  }
}

export function filterParams(filters: Filters): URLSearchParams {
  const params = new URLSearchParams()
  if (filters.q) params.set('q', filters.q)
  if (filters.projectId) params.set('project_id', String(filters.projectId))
  for (const skill of filters.skills) params.append('skill', skill)
  if (filters.status !== 'open') params.set('status', filters.status)
  if (filters.sort !== 'match') params.set('sort', filters.sort)
  return params
}

export type JsonResult<T> = { data: T } | { status: number }

export async function requestJson<T>(
    url: string, signal: AbortSignal, options?: RequestInit,
  ): Promise<JsonResult<T>> {

  try {
    const response = await fetch(url, { ...options, signal, cache: 'no-store' })
    if (!response.ok) return { status: response.status }
    return { data: await response.json() as T }
  } catch {
    return { status: 0 }
  }
}
