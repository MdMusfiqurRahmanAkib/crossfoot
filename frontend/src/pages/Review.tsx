import { useState } from 'react'
import { type RecordSummary, query } from '../api'
import { day, money, plural } from '../format'
import { useData } from '../hooks'

export function Review() {
  const [status, setStatus] = useState<'needs_review' | 'ready' | 'approved'>('needs_review')
  const [shown, setShown] = useState(100)
  const { data, error } = useData<{ total: number; items: RecordSummary[] }>(`/records${query({ status, limit: shown })}`, () => 5000)
  return (
    <>
      <h1>Review</h1>
      <div className="switch" role="group" aria-label="Show">
        {([['needs_review', 'To review'], ['ready', 'Checked, no findings'], ['approved', 'Approved']] as const).map(([v, label]) => (
          <button key={v} aria-pressed={status === v} onClick={() => setStatus(v)}>{label}</button>
        ))}
        <a className="aside" href={`/api/records/export.csv${query({ status })}`}>Download as CSV</a>
      </div>
      {error && <p className="error">{error}</p>}
      {data && data.total === 0 && (
        <p className="empty">{status === 'needs_review' ? 'Nothing is waiting for you.' : status === 'ready' ? 'No records passed every check yet.' : 'Nothing has been approved yet.'}</p>
      )}
      {data && data.total > 0 && (
        <>
          <p className="sum">{plural(data.total, 'record')}</p>
          <table className="ledger">
            <thead><tr><th>Number</th><th>Supplier</th><th>Date</th><th className="num">Total</th><th>{status === 'needs_review' ? 'Why it is here' : 'File'}</th></tr></thead>
            <tbody>
              {data.items.map((r) => (
                <tr key={r.id}>
                  <td><a href={`#/records/${r.id}`}>{r.invoice_number ?? 'No number'}</a></td>
                  <td>{r.supplier_name}</td>
                  <td className="nowrap">{day(r.invoice_date)}</td>
                  <td className="num">{money(r.total)} {r.currency}</td>
                  <td>{status === 'needs_review' ? <span className={r.errors ? 'bad' : undefined}>{r.top_issue}</span> : r.filename}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {data.total > data.items.length && <button className="link more" onClick={() => setShown(shown + 200)}>Show more</button>}
        </>
      )}
    </>
  )
}
