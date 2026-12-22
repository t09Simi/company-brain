import { useEffect, useId, useRef, useState } from 'react'

export type Citation = { document_id: number; ordinal: number }

type SourcePreview = {
  document_title: string
  excerpt: string
  page_spans: { page_number: number }[]
}

type PreviewState =
  | { index: number; status: 'loading' | 'unavailable' | 'error' }
  | { index: number; status: 'ready'; data: SourcePreview }

function formatPages(spans: SourcePreview['page_spans']) {
  const pages = [...new Set(spans.map((span) => span.page_number))].sort((a, b) => a - b)
  const first = pages[0]
  const last = pages.at(-1)
  if (first === undefined) return ''
  return first === last ? `Page ${first}` : `Pages ${first}–${last}`
}

export default function SourcePreviews({ citations, onSessionExpired }: {
  citations: Citation[]
  onSessionExpired: () => void
}) {
  const [preview, setPreview] = useState<PreviewState | null>(null)
  const request = useRef<AbortController | null>(null)
  const buttons = useRef<(HTMLButtonElement | null)[]>([])
  const panelId = useId()

  useEffect(() => {
    return () => { request.current?.abort() }
  }, [])

  function closePreview() {
    request.current?.abort()
    setPreview(null)
    if (preview) buttons.current[preview.index]?.focus()
  }

  async function openPreview(index: number) {
    request.current?.abort()
    const controller = new AbortController()
    request.current = controller
    const citation = citations[index]
    setPreview({ index, status: 'loading' })

    try {
      const response = await fetch(
        `/api/v1/documents/${citation.document_id}/chunks/${citation.ordinal}`,
        { signal: controller.signal, cache: 'no-store' },
      )
      if (controller.signal.aborted) return

      if (response.status === 401) {
        onSessionExpired()
      } else if (response.status === 404) {
        setPreview({ index, status: 'unavailable' })
      } else if (!response.ok) {
        setPreview({ index, status: 'error' })
      } else {
        const data: SourcePreview = await response.json()
        if (!controller.signal.aborted) setPreview({ index, status: 'ready', data })
      }
    } catch {
      if (!controller.signal.aborted) setPreview({ index, status: 'error' })
    } finally {
      if (request.current === controller) request.current = null
    }
  }

  return (
    <section aria-labelledby={panelId + '-sources'}>
      <h3 id={panelId + '-sources'}>Sources</h3>
      <div className="citation-actions">
        {citations.map(({ document_id, ordinal }, index) => (
          <button
            key={`${document_id}:${ordinal}:${index}`}
            ref={(button) => { buttons.current[index] = button }}
            type="button"
            className="secondary"
            aria-expanded={preview?.index === index}
            aria-controls={panelId}
            onClick={() => {
              if (preview?.index === index) closePreview()
              else void openPreview(index)
            }}
          >
            Source {index + 1}
          </button>
        ))}
      </div>

      <section
        id={panelId}
        className="source-preview"
        aria-labelledby={panelId + '-heading'}
        hidden={!preview}
      >
        {preview && (
          <>
            <div className="citation-actions">
              <h4 id={panelId + '-heading'}>Source {preview.index + 1} preview</h4>
              <button type="button" className="secondary" onClick={closePreview}>
                Close preview
              </button>
            </div>
            <div role="status">
              {preview.status === 'loading' && <p>Loading source preview…</p>}
              {preview.status === 'unavailable' && <p>This source is unavailable.</p>}
              {preview.status === 'ready' && (
                <p>
                  <strong>{preview.data.document_title}</strong>
                  {preview.data.page_spans.length > 0 && <> · {formatPages(preview.data.page_spans)}</>}
                </p>
              )}
            </div>
            {preview.status === 'ready' && <blockquote>{preview.data.excerpt}</blockquote>}
            {preview.status === 'error' && (
              <>
                <p className="error" role="alert">Could not load this source preview.</p>
                <button type="button" className="secondary" onClick={() => {
                  buttons.current[preview.index]?.focus()
                  void openPreview(preview.index)
                }}>
                  Retry preview
                </button>
              </>
            )}
          </>
        )}
      </section>
    </section>
  )
}