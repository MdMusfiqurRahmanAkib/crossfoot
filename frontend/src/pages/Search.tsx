import { useState } from 'react'
import { type Hit, type RecordSummary, query } from '../api'
import { RECORD_STATUS, day, money, plural } from '../format'
import { useData, useDebounced } from '../hooks'

const MODES = [
  ['hybrid', 'Both'],
  ['keyword', 'Exact words and numbers'],
  ['semantic', 'Similar meaning'],
] as const
const WHY: Record<string, string> = { number: 'invoice number', words: 'words', name: 'company name', meaning: 'meaning' }

export function Search() {
  const [q, setQ] = useState('')
  const [mode, setMode] = useState<(typeof MODES)[number][0]>('hybrid')
  const [f, setF] = useState({ date_from: '', date_to: '', min_total: '', max_total: '', currency: '', status: '' })
  const text = useDebounced(q.trim())
  const filters = useDebounced({ ...f, currency: f.currency.length === 3 ? f.currency : '' })
  const found = useData<{ hits: Hit[] }>(text ? `/search${query({ q: text, mode, limit: 50, ...filters })}` : null)
  const listed = useData<{ total: number; items: RecordSummary[] }>(text ? null : `/records${query({ ...filters, limit: 100, sort: 'date' })}`)
  const field = (k: keyof typeof f, label: string, type = 'text', size?: number) => (
    <label>{label} <input type={type} size={size} value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></label>
  )

  return (
    <>
      <h1>Search</h1>
      <input className="ask" type="search" autoFocus value={q} onChange={(e) => setQ(e.target.value)}
        placeholder="An invoice number, a company, or what was bought" aria-label="Search" />
      <div className="switch" role="group" aria-label="Match on">
        {MODES.map(([v, label]) => <button key={v} aria-pressed={mode === v} onClick={() => setMode(v)}>{label}</button>)}
      </div>
      <div className="filters">
        {field('date_from', 'Dated from', 'date')} {field('date_to', 'to', 'date')}
        {field('min_total', 'Total from', 'number')} {field('max_total', 'to', 'number')}
        {field('currency', 'Currency', 'text', 4)}
        <label>Status{' '}
          <select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}>
            <option value="">Any</option>
            {Object.entries(RECORD_STATUS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </label>
      </div>
      {(found.error || listed.error) && <p className="error">{found.error ?? listed.error}</p>}

      {text && found.data && (found.data.hits.length === 0 ? <p className="empty">Nothing matches. Try fewer words, or switch to similar meaning.</p> : (
        <ol className="hits">
          {found.data.hits.map((h, i) => (
            <li key={i}>
              <a href={h.record ? `#/records/${h.record.id}` : `#/documents/${h.document_id}`}>
                {h.record ? `${h.record.supplier_name ?? 'Supplier not stated'}, ${h.record.invoice_number ?? 'no number'}` : `${h.filename}, page ${h.page}`}
              </a>
              {h.record && <span className="hit-total">{money(h.record.total)} {h.record.currency}</span>}
              <p>{h.record && `${day(h.record.invoice_date)}. `}<Snippet text={h.snippet} /></p>
              <p className="quiet">Matched on {h.matched.map((m) => WHY[m]).join(' and ')}, in {h.filename}</p>
            </li>
          ))}
        </ol>
      ))}

      {!text && listed.data && (
        <>
          <p className="sum">{plural(listed.data.total, 'record')}{listed.data.total > listed.data.items.length && `, the latest ${listed.data.items.length} shown`}</p>
          <table className="ledger">
            <thead><tr><th>Number</th><th>Supplier</th><th>Customer</th><th>Date</th><th className="num">Total</th><th>Status</th></tr></thead>
            <tbody>
              {listed.data.items.map((r) => (
                <tr key={r.id}>
                  <td><a href={`#/records/${r.id}`}>{r.invoice_number ?? 'No number'}</a></td>
                  <td>{r.supplier_name}</td><td>{r.customer_name}</td><td className="nowrap">{day(r.invoice_date)}</td>
                  <td className="num">{money(r.total)} {r.currency}</td><td>{RECORD_STATUS[r.status]}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </>
  )
}

/** The server wraps matched words in [[ ]]. They are turned into elements here, never into HTML. */
export function Snippet({ text }: { text: string | null }) {
  if (!text) return null
  return <>{text.replace(/\s+/g, ' ').split(/(\[\[.*?\]\])/).map((p, i) => (p.startsWith('[[') ? <mark key={i}>{p.slice(2, -2)}</mark> : p))}</>
}
