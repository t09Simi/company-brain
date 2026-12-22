import { useEffect, useId, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import SourcePreviews from './SourcePreviews'
import type { Citation } from './SourcePreviews'


type AskState =
  | { status: 'idle' | 'loading' }
  | { status: 'answered'; text: string; citations: Citation[] }
  | { status: 'insufficient' | 'error'; text: string }

type SessionProps = {
  csrfToken: string
  onSessionExpired: () => void
}

type ProjectScope = { id: number; name: string }

type AssistantProps = SessionProps & {
  project?: ProjectScope
  autoFocus?: boolean
}

const REQUEST_ERRORS: Partial<Record<number, string>> = {
  403: 'Could not verify the request. Refresh the page and try again.',
  404: 'This project is unavailable.',
  503: 'The answer service is temporarily unavailable. Try again.',
}

export function ProjectKnowledgeAssistant(props: SessionProps & { project: ProjectScope }) {
  const [open, setOpen] = useState(false)
  const panelId = useId()

  return (
    <div className="project-ask">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((current) => !current)}
      >
        {open ? 'Close assistant' : 'Ask about this project'}
      </button>
      <div id={panelId} hidden={!open}>
      {open && <KnowledgeAssistant {...props} autoFocus />}
      </div>
    </div>
  )
}

export function KnowledgeAssistant({project, csrfToken, onSessionExpired, autoFocus = false,}: AssistantProps) {
  const [question, setQuestion] = useState('')
  const [state, setState] = useState<AskState>({ status: 'idle' })
  const input = useRef<HTMLTextAreaElement>(null)
  const request = useRef<AbortController | null>(null)
  const questionId = useId()

  useEffect(() => {
  if (autoFocus) input.current?.focus()
  return () => { request.current?.abort() }
}, [autoFocus])

  async function ask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const text = question.trim()
    if (!text || request.current) return

    if ([...text].length > 2000) {
      setState({ status: 'error', text: 'Enter a question of 2,000 characters or fewer.' })
      input.current?.focus()
      return
    }

    const controller = new AbortController()
    request.current = controller
    setState({ status: 'loading' })

    const payload = project
    ? { question: text, project_id: project.id }
    : { question: text }

    try {
      const response = await fetch('/api/v1/knowledge/ask', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRF-Token': csrfToken,
        },
        body: JSON.stringify(payload),
        signal: controller.signal,
      })

      if (controller.signal.aborted) return
      if (response.status === 401) {
        onSessionExpired()
        return
      }
      if (!response.ok) {
        setState({
          status: 'error',
          text: REQUEST_ERRORS[response.status] ?? 'Could not get an answer. Try again.',
        })
        return
      }

      const result: { status: string; answer: unknown; citations?: Citation[] } =
        await response.json()
        if (controller.signal.aborted) return

        if (result.status === 'answered' && typeof result.answer === 'string' && result.citations?.length) {
        setState({ status: 'answered', text: result.answer, citations: result.citations })
        }
       else if (result.status === 'insufficient_evidence') {
        setState({
          status: 'insufficient',
          text: project
          ? 'There isn’t enough information in the project sources you can access to answer this question.'
          : 'There isn’t enough information in the sources you can access to answer this question.',
        })
      } else {
        setState({ status: 'error', text: 'An answer is unavailable. Try again.' })
      }
    } catch {
      if (!controller.signal.aborted) {
        setState({ status: 'error', text: 'Could not get an answer. Try again.' })
      }
    } finally {
      request.current = null
    }
  }

  return (
    <div>
      <h3>Knowledge assistant</h3>
      <p>Search scope · {project?.name ?? 'All accessible documents'}</p>
      <form onSubmit={ask}>
        <label htmlFor={questionId}>Your question</label>
        <textarea
          id={questionId}
          ref={input}
          rows={3}
          required
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
        />
        <button
          type="submit"
          disabled={!question.trim()}
          aria-disabled={state.status === 'loading' || undefined}
        >
          {state.status === 'loading' ? 'Asking…' : 'Ask'}
        </button>
      </form>
      <div role="status">
          {state.status === 'loading' && <p>Looking for relevant sources…</p>}
          {state.status === 'answered' && <p className="project-answer">{state.text}</p>}
          {state.status === 'insufficient' && <p>{state.text}</p>}
      </div>
        {state.status === 'answered' && (
          <SourcePreviews
            citations={state.citations}
            onSessionExpired={onSessionExpired}
          />
        )}
      {state.status === 'insufficient' && (
        <button type="button" onClick={() => {
          input.current?.focus()
          input.current?.select()
        }}>
          Edit question
        </button>
        
      )}
      {state.status === 'error' && <p className="error" role="alert">{state.text}</p>}
    </div>
  )
}