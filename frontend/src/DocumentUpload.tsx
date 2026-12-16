import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'

type Option = { id: number; name: string }
type Options = { groups: Option[]; projects: Option[] }
type ProjectPage = { items: Option[]; total: number }
type DocumentStatus = 'pending' | 'extracted' | 'ready' | 'failed'
type UploadStatus = { status: DocumentStatus; failure_message?: string | null }
type UploadedDocument = UploadStatus & { id: number; title: string }

const STATUS_LABELS: Record<DocumentStatus, string> = {
  pending: 'Processing…',
  extracted: 'Extracted · waiting for indexing',
  ready: 'Ready',
  failed: 'Processing failed.',
}

async function loadProjects(signal: AbortSignal): Promise<Option[]> {
  const projects: Option[] = []

  for (let page = 1; ; page += 1) {
    const response = await fetch(`/api/v1/projects?page=${page}&page_size=100`, { signal })
    if (!response.ok) throw new Error('Project options could not be loaded.')

    const result: ProjectPage = await response.json()
    projects.push(...result.items)
    if (projects.length >= result.total || result.items.length === 0) return projects
  }
}

async function loadGroups(signal: AbortSignal): Promise<Option[]> {
  const response = await fetch('/api/v1/document-upload-options', { signal })
  if (!response.ok) throw new Error('Access groups could not be loaded.')

  const result: { groups: Option[] } = await response.json()
  return result.groups
}

export default function DocumentUpload({ csrfToken }: { csrfToken: string }) {
  const [options, setOptions] = useState<Options | null>(null)
  const [optionsError, setOptionsError] = useState('')
  const [loadAttempt, setLoadAttempt] = useState(0)
  const [restricted, setRestricted] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [document, setDocument] = useState<UploadedDocument | null>(null)
  const [statusError, setStatusError] = useState('')
  const processingDocumentId = document?.status === 'pending' || document?.status === 'extracted'
    ? document.id : null

  useEffect(() => {
    const controller = new AbortController()

    void Promise.all([loadGroups(controller.signal), loadProjects(controller.signal)])
      .then(([groups, projects]) => setOptions({ groups, projects }))
      .catch((cause: unknown) => {
        if (!controller.signal.aborted) {
          setOptionsError(cause instanceof Error ? cause.message : 'Upload options could not be loaded.')
        }
      })

    return () => controller.abort()
  }, [loadAttempt])

    useEffect(() => {
    if (processingDocumentId === null) return

    const controller = new AbortController()
    let timer: number | undefined

    async function pollStatus() {
      try {
        const response = await fetch(`/api/v1/documents/${processingDocumentId}/status`, {
          cache: 'no-store',
          signal: controller.signal,
        })
        if (controller.signal.aborted) return

        if (response.status === 401) {
          setStatusError('Your session ended. Sign in to check processing status.')
          return
        }
        if (response.status === 404) {
          setStatusError('Processing status is unavailable for this upload.')
          return
        }
        if (!response.ok) throw new Error('Status request failed.')

        const result: UploadStatus = await response.json()
        if (controller.signal.aborted) return

        setStatusError('')
        setDocument((current) => (
          current?.id === processingDocumentId ? { ...current, ...result } : current
        ))
        if (result.status === 'ready' || result.status === 'failed') return
      } catch {
        if (controller.signal.aborted) return
        setStatusError('Couldn’t check processing status. Retrying…')
      }

      timer = window.setTimeout(() => void pollStatus(), 2_000)
    }

    void pollStatus()

    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [processingDocumentId])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!options || busy) return

    const form = event.currentTarget
    const data = new FormData(form)
    if (data.get('project_id') === '') data.delete('project_id')
    setDocument(null)
    setStatusError('')
    setError('')

    if (restricted && !data.has('group_ids')) {
      setError('Choose at least one access group.')
      return
    }

    setBusy(true)
    try {
      const response = await fetch('/api/v1/documents', {
        method: 'POST',
        headers: { 'X-CSRF-Token': csrfToken },
        body: data,
      })
      if (response.status === 401) throw new Error('Your session ended. Sign in to upload a PDF.')
      if (!response.ok) {
        const body: { detail?: unknown } | null = await response.json().catch(() => null)
        throw new Error(typeof body?.detail === 'string' ? body.detail : 'The upload could not be completed.')
      }

      const uploaded: UploadedDocument = await response.json()
      setDocument(uploaded)
      form.reset()
      setRestricted(true)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'The upload could not be completed.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <section aria-label="Upload a PDF">
      <h2>Upload a PDF</h2>
      {optionsError ? (
        <>
          <p role="alert">{optionsError}</p>
          <button type="button" onClick={() => {
            setOptionsError('')
            setLoadAttempt((attempt) => attempt + 1)
          }}>
            Retry loading options
          </button>
        </>
      ) : !options && <p role="status">Loading upload options…</p>}

      <form onSubmit={submit}>
        <fieldset disabled={!options || busy}>
          <legend>Document details</legend>
          <label>
            Title
            <input name="title" required />
          </label>
          <label>
            PDF file
            <input name="upload" type="file" accept=".pdf,application/pdf" required />
          </label>
          <label>
            Classification
            <select
              name="classification"
              value={restricted ? 'restricted' : 'company'}
              onChange={(event) => setRestricted(event.target.value === 'restricted')}
            >
              <option value="restricted">Restricted</option>
              <option value="company">Company</option>
            </select>
          </label>

          {restricted && (
            <fieldset>
              <legend>Access groups</legend>
              {options?.groups.length === 0 && <p>No access groups are available.</p>}
              {options?.groups.map((group) => (
                <label key={group.id}>
                  <input type="checkbox" name="group_ids" value={group.id} />
                  {group.name}
                </label>
              ))}
            </fieldset>
          )}

          <label>
            Linked project
            <select name="project_id" defaultValue="">
              <option value="">No linked project</option>
              {options?.projects.map((project) => (
                <option key={project.id} value={project.id}>{project.name}</option>
              ))}
            </select>
          </label>
          <button type="submit" disabled={restricted && options?.groups.length === 0}>
            {busy ? 'Uploading…' : 'Upload PDF'}
          </button>
        </fieldset>
      </form>
      {error && <p role="alert">{error}</p>}
      {document && (
        <p role="status">
          “{document.title}” · {statusError || document.failure_message || STATUS_LABELS[document.status]}
        </p>
      )}
    </section>
  )
}
