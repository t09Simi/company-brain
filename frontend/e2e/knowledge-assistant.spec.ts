import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

const projectName = 'AI Onboarding Assistant'
const demoPassword = 'CompanyBrainDemo-2026'
const financeQuestion = 'Who approves a budget exception?'
const financeAnswer = 'Ask the Finance lead to approve the exception.'
const financeExcerpt = 'Budget exceptions require approval from the Finance lead.'
const financeCitation = { document_id: 101, ordinal: 1 }
const companyQuestion = 'Where is the expense form?'
const companyAnswer = 'The expense form is on the staff portal.'
const companyCitation = { document_id: 102, ordinal: 1 }
const serviceError = 'The answer service is temporarily unavailable. Try again.'

function isAskUrl(url: URL) {
  return url.pathname === '/api/v1/knowledge/ask'
}

async function openProjectAssistant(page: Page, name: 'Maya' | 'Ravi') {
  await page.goto('/')
  await page.getByLabel('Email', { exact: true }).fill(name.toLowerCase() + '@example.test')
  await page.getByLabel('Password', { exact: true }).fill(demoPassword)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Welcome, ' + name })).toBeVisible()

  await page.getByRole('searchbox', { name: 'Project name or description' }).fill(projectName)
  await page.getByRole('button', { name: 'Search', exact: true }).click()
  await page.getByRole('link', { name: projectName, exact: true }).click()
  await expect(page).toHaveURL(/\/projects\/[1-9]\d*$/)
  await page.getByRole('button', { name: 'Ask about this project' }).click()
  await expect(page.getByText('Search scope · ' + projectName)).toBeVisible()
  return Number(new URL(page.url()).pathname.split('/').at(-1))
}

async function ask(page: Page, question: string, projectId: number) {
  await page.getByRole('textbox', { name: 'Your question' }).fill(question)
  const [request] = await Promise.all([
    page.waitForRequest(request => isAskUrl(new URL(request.url()))),
    page.getByRole('button', { name: 'Ask', exact: true }).click(),
  ])
  expect(request.method()).toBe('POST')
  expect(request.postDataJSON()).toEqual({ question, project_id: projectId })
  expect(Boolean(await request.headerValue('x-csrf-token'))).toBe(true)
}

test('Maya opens a citation and sees it become unavailable', async ({ page }) => {
  await page.route(isAskUrl, route => route.fulfill({
    json: { status: 'answered', answer: financeAnswer, citations: [financeCitation] },
  }))

  let previewAvailable = true
  await page.route(
    url => url.pathname === '/api/v1/documents/101/chunks/1',
    route => {
      if (!previewAvailable) {
        return route.fulfill({ status: 404, json: { detail: 'Source not found.' } })
      }
      return route.fulfill({
        json: {
          ...financeCitation,
          document_title: 'Finance guide',
          excerpt: financeExcerpt,
          page_spans: [{ page_number: 2, start: 0, end: financeExcerpt.length }],
        },
      })
    },
  )

  const projectId = await openProjectAssistant(page, 'Maya')
  await ask(page, financeQuestion, projectId)
  await expect(page.getByText(financeAnswer, { exact: true })).toBeVisible()

  const source = page.getByRole('button', { name: 'Source 1', exact: true })
  const preview = page.getByRole('region', { name: 'Source 1 preview' })
  await source.press('Enter')
  await expect(preview.getByRole('status')).toHaveText('Finance guide · Page 2')
  await expect(preview.getByText(financeExcerpt, { exact: true })).toBeVisible()

  await preview.getByRole('button', { name: 'Close preview' }).click()
  await expect(source).toBeFocused()
  previewAvailable = false
  await source.click()
  await expect(preview.getByRole('status')).toHaveText('This source is unavailable.')
  await expect(page.getByText(financeExcerpt, { exact: true })).toHaveCount(0)
})

test('Ravi sees insufficient evidence without an answer or citations', async ({ page }) => {
  await page.route(isAskUrl, route => route.fulfill({
    json: { status: 'insufficient_evidence', answer: null, citations: [] },
  }))

  const projectId = await openProjectAssistant(page, 'Ravi')
  await ask(page, financeQuestion, projectId)
  await expect(page.getByText(
    'There isn’t enough information in the project sources you can access to answer this question.',
    { exact: true },
  )).toBeVisible()
  await expect(page.getByText(financeAnswer, { exact: true })).toHaveCount(0)
  await expect(page.getByText(financeExcerpt, { exact: true })).toHaveCount(0)
  await expect(page.getByRole('region', { name: 'Sources', exact: true })).toHaveCount(0)
  await page.getByRole('button', { name: 'Edit question' }).click()
  await expect(page.getByRole('textbox', { name: 'Your question' })).toBeFocused()
})

test('Ravi can resubmit after the answer service returns 503', async ({ page }) => {
  let askCount = 0
  await page.route(isAskUrl, route => {
    askCount += 1
    if (askCount === 1) {
      return route.fulfill({ status: 503, json: { detail: 'Answer service temporarily unavailable.' } })
    }
    return route.fulfill({
      json: { status: 'answered', answer: companyAnswer, citations: [companyCitation] },
    })
  })

  const projectId = await openProjectAssistant(page, 'Ravi')
  await ask(page, companyQuestion, projectId)
  const error = page.getByRole('alert').filter({ hasText: serviceError })
  await expect(error).toBeVisible()
  await expect(page.getByRole('textbox', { name: 'Your question' })).toHaveValue(companyQuestion)

  await ask(page, companyQuestion, projectId)
  await expect(page.getByText(companyAnswer, { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Source 1', exact: true })).toBeVisible()
  await expect(error).toHaveCount(0)
})
