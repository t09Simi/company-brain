import { API_OPPORTUNITIES, OPPORTUNITIES, requestJson } from './opportunityApi'

export const MY_INTERESTS = OPPORTUNITIES + '/my-interests'
export const API_MY_INTERESTS = '/api/v1/me/interests'

export type InterestReceipt = {
  id: number
  opportunity_id: number
  status: 'submitted' | 'reviewed'
  created_at: string
  reviewed_at: string | null
}

export type PersonalInterest = InterestReceipt & {
  opportunity_title: string
  opportunity_status: 'open' | 'closed'
  project_id: number
  project_name: string
}

export type LeadInterest = InterestReceipt & { employee_name: string }

export function interestEndpoint(opportunityId: number) {
  return API_OPPORTUNITIES + '/' + opportunityId + '/interests'
}

export function submitInterest(opportunityId: number, csrfToken: string, signal: AbortSignal) {
  return requestJson<InterestReceipt>(interestEndpoint(opportunityId), signal, {
    method: 'POST',
    headers: { 'X-CSRF-Token': csrfToken },
  })
}

export function markInterestReviewed(
  opportunityId: number, interestId: number, csrfToken: string, signal: AbortSignal,
) {
  return requestJson<LeadInterest>(interestEndpoint(opportunityId) + '/' + interestId, signal, {
    method: 'PATCH',
    headers: { 'X-CSRF-Token': csrfToken, 'Content-Type': 'application/json' },
    body: JSON.stringify({ status: 'reviewed' }),
  })
}
