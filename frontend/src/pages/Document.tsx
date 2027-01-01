import { useState } from 'react'
import { type DocDetail, type RecordSummary, send } from '../api'
import { PageView } from '../components/PageView'
import { active, moment, money, plural, progress, RECORD_STATUS } from '../format'
import { useData } from '../hooks'

const SOURCE = { text: 'text layer', ocr: 'OCR', sheet: 'cells' } as const
const STAGE: Record<string, string> = { inspect: 'Opened', read: 'Read', extract: 'Extracted', index: 'Indexed', reprocess: 'Started again' }

export function DocumentPage({ id }: { id: string }) {
  const { data: d, error, reload } = useData<DocDetail>(`/documents/${id}`, (x) => active(x) && 1000)
  const { data: recs } = useData<{ total: number; items: RecordSummary[] }>(d && !active(d) ? `/records?document=${id}&limit=500` : null)
  const [page, setPage] = useState(1)
  const [message, setMessage] = useState<string | null>(null)
  if (error) return <p className="error">{error}</p>
  if (!d) return null
  const sheet = d.pages[0]?.source === 'sheet'
  const current = d.pages.find((p) => p.number === page)

  async function again(discard = false) {
    try {
      await send('POST', `/documents/${id}/reprocess`, { discard_corrections: discard })
      setMessage(null)
      reload()
      location.reload()
    } catch (e) {
      setMessage((e as Error).message)
    }
  }
  async function remove() {
    await send('DELETE', `/documents/${id}`)
    location.hash = '#/'
  }

  return (
    <div className="desk">
      <section className="source">
        {d.pages.length > 1 && (
          <div className="pager">
            <button disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
            <span>{sheet ? current?.label : `Page ${page} of ${d.page_count}`}</span>
            <button disabled={page >= d.pages.length} onClick={() => setPage(page + 1)}>Next</button>
          </div>
        )}
        {current?.status === 'ok' ? <PageView documentId={id} page={page} sheet={sheet} spots={[]} focus={null} />
          : <p className="empty">{current?.error ?? d.error_message ?? 'This page has not been read yet.'}</p>}
      </section>
      <section>
        <h1>{d.filename}</h1>
        <p>{progress(d)}{d.seconds != null && !active(d) && `, ${d.seconds.toFixed(1)} seconds from start to finish`}. {d.status !== 'done' && d.error_message}</p>
        {!!current?.notes.length && <p className="quiet">This page: {current.notes.join(', ')}.</p>}

        {recs && (
          <>
            <h2>{recs.total ? plural(recs.total, 'record') : 'No invoices or receipts found in this file'}</h2>
            {recs.total > 0 && (
              <table className="ledger tight">
                <thead><tr><th>Number</th><th>Supplier</th><th className="num">Total</th><th>Status</th></tr></thead>
                <tbody>
                  {recs.items.map((r) => (
                    <tr key={r.id}>
                      <td><a href={`#/records/${r.id}`}>{r.invoice_number ?? 'No number'}</a></td>
                      <td>{r.supplier_name}</td>
                      <td className="num">{money(r.total)} {r.currency}</td>
                      <td>{RECORD_STATUS[r.status]}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </>
        )}

        <h2>History</h2>
        <ol className="history">
          {d.history.map((h, i) => (
            <li key={i} className={h.outcome === 'failed' ? 'bad' : undefined}>
              <time>{moment(h.at)}</time> {STAGE[h.stage] ?? h.stage}{h.outcome === 'retry' ? ', will retry' : h.outcome === 'failed' ? ', failed' : ''}
              {h.detail && `: ${h.detail}`}{h.ms != null && ` (${(h.ms / 1000).toFixed(1)} s)`}
            </li>
          ))}
        </ol>
        {d.pages.length > 0 && (
          <details>
            <summary>How each page was read</summary>
            <ol className="history">
              {d.pages.slice(0, 200).map((p) => (
                <li key={p.number} className={p.status === 'failed' ? 'bad' : undefined}>
                  {p.label ?? `Page ${p.number}`}: {p.status === 'failed' ? p.error : `${SOURCE[p.source!]}${p.source === 'ocr' ? `, ${Math.round((p.confidence ?? 0) * 100)}% sure` : ''}`}
                  {p.notes.length > 0 && `, ${p.notes.join(', ')}`}
                </li>
              ))}
            </ol>
          </details>
        )}

        {message && (
          <p className="error">{message} {message.includes('corrected') && <button className="link" onClick={() => again(true)}>Replace them</button>}</p>
        )}
        <p className="actions">
          <button disabled={active(d)} onClick={() => again()}>Process again</button>
          <a href={`/api/documents/${id}/file`}>Download the original</a>
          <Confirm label="Delete" question="Delete this file and its records?" onYes={remove} />
        </p>
      </section>
    </div>
  )
}

function Confirm({ label, question, onYes }: { label: string; question: string; onYes: () => void }) {
  const [ask, setAsk] = useState(false)
  if (!ask) return <button className="link" onClick={() => setAsk(true)}>{label}</button>
  return <span>{question} <button className="link" onClick={onYes}>Delete</button> <button className="link" onClick={() => setAsk(false)}>Keep</button></span>
}
