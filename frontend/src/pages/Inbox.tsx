import { useEffect, useRef, useState } from 'react'
import { type Doc, type Stats, type Uploaded, query, send, upload } from '../api'
import { active, moment, plural, progress } from '../format'
import { useData } from '../hooks'

const ACCEPT = '.pdf,.jpg,.jpeg,.png,.tif,.tiff,.xlsx,.xls,.csv'

export function Inbox({ stats }: { stats: Stats | null }) {
  const [only, setOnly] = useState<'' | 'active' | 'failed'>('')
  const [shown, setShown] = useState(50)
  const { data, error, reload } = useData<{ total: number; items: Doc[] }>(
    `/documents${query({ status: only, limit: shown })}`,
    (d) => (d.items.some(active) ? 1000 : 5000),
  )
  const [sending, setSending] = useState<string | null>(null)
  const [refused, setRefused] = useState<Uploaded['files']>([])
  const [over, setOver] = useState(false)
  const picker = useRef<HTMLInputElement>(null)

  async function add(files: File[]) {
    if (!files.length) return
    setRefused([])
    setSending(`Uploading ${plural(files.length, 'file')}`)
    try {
      const done = await upload(files, (n) => setSending(`Uploaded ${n} of ${files.length}`))
      setRefused(done.filter((f) => !f.accepted || f.already_uploaded))
    } catch (e) {
      setRefused([{ filename: 'Upload stopped', document_id: null, accepted: false, already_uploaded: false, error: (e as Error).message }])
    }
    setSending(null)
    reload()
  }

  // the whole window takes files, there is no small target to aim for
  const latest = useRef(add)
  latest.current = add
  useEffect(() => {
    let depth = 0
    const files = (e: DragEvent) => e.dataTransfer?.types.includes('Files')
    const enter = (e: DragEvent) => files(e) && (depth++, setOver(true))
    const leave = (e: DragEvent) => files(e) && --depth <= 0 && setOver(false)
    const hover = (e: DragEvent) => files(e) && e.preventDefault()
    const drop = (e: DragEvent) => {
      if (!files(e)) return
      e.preventDefault()
      depth = 0
      setOver(false)
      latest.current([...(e.dataTransfer?.files ?? [])])
    }
    addEventListener('dragenter', enter)
    addEventListener('dragleave', leave)
    addEventListener('dragover', hover)
    addEventListener('drop', drop)
    return () => {
      removeEventListener('dragenter', enter)
      removeEventListener('dragleave', leave)
      removeEventListener('dragover', hover)
      removeEventListener('drop', drop)
    }
  }, [])

  return (
    <>
      <section className={over ? 'tray tray-over' : 'tray'}>
        <div>
          <h1>{over ? 'Let go to add them' : 'Drop documents anywhere on this page'}</h1>
          <p>PDF, JPG, PNG, TIFF, XLSX, XLS and CSV. Scans and photos are read too, and one file may hold many invoices.</p>
        </div>
        <button onClick={() => picker.current?.click()} disabled={!!sending}>
          {sending ?? 'Choose files'}
        </button>
        <input ref={picker} type="file" multiple accept={ACCEPT} hidden data-testid="picker"
          onChange={(e) => { add([...(e.target.files ?? [])]); e.target.value = '' }} />
      </section>

      {refused.length > 0 && (
        <ul className="notice" role="status">
          {refused.map((f, i) => (
            <li key={i}>
              <strong>{f.filename}</strong> {f.already_uploaded ? <>is already here. <a href={`#/documents/${f.document_id}`}>Open it</a></> : f.error}
            </li>
          ))}
        </ul>
      )}

      {stats && stats.documents > 0 && (
        <p className="sum">
          {plural(stats.documents, 'document')}, {plural(stats.records, 'record')}.{' '}
          {stats.to_review ? <a href="#/review">{plural(stats.to_review, 'record')} to review</a> : 'Nothing to review'}
          {stats.failed ? `, ${plural(stats.failed, 'file')} with problems.` : '.'}
        </p>
      )}

      <div className="switch" role="group" aria-label="Show">
        {([['', 'All'], ['active', 'In progress'], ['failed', 'Failed']] as const).map(([v, label]) => (
          <button key={v} aria-pressed={only === v} onClick={() => setOnly(v)}>{label}</button>
        ))}
      </div>

      {error && <p className="error">{error}</p>}
      {data && data.items.length === 0 && <p className="empty">{only ? 'Nothing here.' : 'No documents yet. Add a few to begin.'}</p>}
      {data && data.items.length > 0 && (
        <table className="ledger">
          <thead>
            <tr><th>File</th><th>Progress</th><th className="num">Pages</th><th className="num">Records</th><th className="num">To review</th><th>Added</th></tr>
          </thead>
          <tbody>
            {data.items.map((d) => <Row key={d.id} d={d} onChange={reload} />)}
          </tbody>
        </table>
      )}
      {data && data.total > data.items.length && (
        <button className="link more" onClick={() => setShown(shown + 100)}>Show more ({data.total - data.items.length} left)</button>
      )}
    </>
  )
}

function Row({ d, onChange }: { d: Doc; onChange: () => void }) {
  const [error, setError] = useState<string | null>(null)
  const share = d.status === 'reading' && d.page_count ? d.pages_read / d.page_count : d.status === 'queued' ? 0 : 1
  async function again() {
    try {
      await send('POST', `/documents/${d.id}/reprocess`, { scope: d.status === 'partial' ? 'failed_pages' : 'all' })
      onChange()
    } catch (e) {
      setError((e as Error).message)
    }
  }
  return (
    <tr className={d.status === 'failed' ? 'row-bad' : undefined}>
      <td><a href={`#/documents/${d.id}`}>{d.filename}</a></td>
      <td className="progress">
        <span>{progress(d)}</span>
        {active(d) && <span className="track"><span style={{ width: `${share * 100}%` }} /></span>}
        {(d.status === 'failed' || d.status === 'partial') && (
          <span className="why">{error ?? d.error_message} <button className="link" onClick={again}>Try again</button></span>
        )}
      </td>
      <td className="num">{d.page_count ?? ''}</td>
      <td className="num">{active(d) ? '' : d.records}</td>
      <td className="num">{d.to_review || ''}</td>
      <td>{moment(d.created_at)}</td>
    </tr>
  )
}
