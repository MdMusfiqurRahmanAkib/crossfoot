import { useState } from 'react'
import { type Check, type CheckDetail, type Doc, type FieldName, type Side, query, send } from '../api'
import { Mark } from '../components/Marks'
import { FIELD_LABEL, day, moment, money, plural } from '../format'
import { useData } from '../hooks'

export function CrossCheck({ id }: { id?: string }) {
  return id ? <Result id={id} /> : <Start />
}

function Start() {
  const { data: docs } = useData<{ items: Doc[] }>('/documents?limit=500')
  const { data: past } = useData<Check[]>('/reconciliations')
  const [left, setLeft] = useState<string[]>([])
  const [right, setRight] = useState<string[]>([])
  const [error, setError] = useState<string | null>(null)
  const usable = docs?.items.filter((d) => d.records > 0) ?? []
  const names = (ids: string[]) => usable.filter((d) => ids.includes(d.id)).map((d) => d.filename)

  async function run() {
    try {
      const title = `${names(left)[0]}${left.length > 1 ? ` and ${left.length - 1} more` : ''} against ${names(right)[0]}${right.length > 1 ? ` and ${right.length - 1} more` : ''}`
      const c = await send<Check>('POST', '/reconciliations', { name: title, left_documents: left, right_documents: right })
      location.hash = `#/cross-check/${c.id}`
    } catch (e) {
      setError((e as Error).message)
    }
  }
  return (
    <>
      <h1>Cross-check</h1>
      <p className="lead">Pick the files for each side. Every invoice on the left is looked up on the right, field by field. Either side can be PDFs, scans or spreadsheets.</p>
      <div className="sides">
        <Pick title="Left side" docs={usable} chosen={left} other={right} onChange={setLeft} />
        <Pick title="Right side" docs={usable} chosen={right} other={left} onChange={setRight} />
      </div>
      {error && <p className="error">{error}</p>}
      <p className="actions"><button className="solid" disabled={!left.length || !right.length} onClick={run}>Compare</button></p>
      {!!past?.length && (
        <>
          <h2>Earlier comparisons</h2>
          <table className="ledger">
            <thead><tr><th>Files</th><th className="num">Agree</th><th className="num">Differ</th><th>When</th></tr></thead>
            <tbody>
              {past.map((c) => {
                const n = c.summary?.counts ?? {}
                const all = Object.values(n).reduce((a, b) => a + b, 0)
                return (
                  <tr key={c.id}>
                    <td><a href={`#/cross-check/${c.id}`}>{c.name}</a></td>
                    <td className="num">{c.summary ? (n.match ?? 0) : ''}</td><td className="num">{c.summary ? all - (n.match ?? 0) : ''}</td><td>{moment(c.created_at)}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </>
      )}
    </>
  )
}

function Pick({ title, docs, chosen, other, onChange }: { title: string; docs: Doc[]; chosen: string[]; other: string[]; onChange: (ids: string[]) => void }) {
  const [q, setQ] = useState('')
  const list = docs.filter((d) => d.filename.toLowerCase().includes(q.toLowerCase()))
  return (
    <fieldset>
      <legend>{title}</legend>
      <input type="search" placeholder="Filter by file name" aria-label={`Filter ${title.toLowerCase()}`} value={q} onChange={(e) => setQ(e.target.value)} />
      <ul>
        {list.map((d) => (
          <li key={d.id}>
            <label>
              <input type="checkbox" checked={chosen.includes(d.id)} disabled={other.includes(d.id)}
                onChange={(e) => onChange(e.target.checked ? [...chosen, d.id] : chosen.filter((x) => x !== d.id))} />
              <span>{d.filename}</span> <span className="quiet">{plural(d.records, 'record')}</span>
            </label>
          </li>
        ))}
        {!list.length && <li className="quiet">{docs.length ? 'No file has that name.' : 'Upload some documents first.'}</li>}
      </ul>
    </fieldset>
  )
}

const KINDS = [
  ['mismatch', 'Different figures'],
  ['possible', 'Probably the same'],
  ['duplicate', 'Listed more than once'],
  ['only_left', 'Only on the left'],
  ['only_right', 'Only on the right'],
  ['match', 'Agree'],
] as const

function Result({ id }: { id: string }) {
  const [only, setOnly] = useState('')
  const { data: c, error } = useData<CheckDetail>(`/reconciliations/${id}${query({ status: only, limit: 1000 })}`, (d) => d.status === 'queued' && 500)
  if (error) return <p className="error">{error}</p>
  if (!c) return null
  if (c.status === 'queued') return <p className="empty">Comparing.</p>
  if (c.status === 'failed') return <p className="error">The comparison failed. Start it again from the cross-check page.</p>
  const counts = c.summary!.counts
  const all = Object.values(counts).reduce((a, b) => a + b, 0)
  const off = all - (counts.match ?? 0)
  return (
    <>
      <h1>{off === 0 ? 'Both sides agree' : `${off} of ${plural(all, 'invoice')} ${off === 1 ? 'needs' : 'need'} attention`}</h1>
      <p className="lead">{c.left_files.join(', ')} on the left, {c.right_files.join(', ')} on the right.</p>

      <table className="ledger totals-table">
        <thead><tr><th>Currency</th><th className="num">Left total</th><th className="num">Right total</th><th className="num">Difference</th></tr></thead>
        <tbody>
          {c.summary!.totals.map((t) => (
            <tr key={t.currency}>
              <td>{t.currency}</td><td className="num">{money(t.left)}</td><td className="num">{money(t.right)}</td>
              <td className="num">{Number(t.difference) === 0 ? <Mark name="crossfooted" /> : <span className="bad">{money(t.difference)}</span>}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <div className="switch" role="group" aria-label="Show">
        <button aria-pressed={only === ''} onClick={() => setOnly('')}>All {all}</button>
        {KINDS.filter(([k]) => counts[k]).map(([k, label]) => (
          <button key={k} aria-pressed={only === k} onClick={() => setOnly(k)}>{label} {counts[k]}</button>
        ))}
      </div>

      <table className="ledger pairs">
        <thead><tr><th>Left</th><th>Date</th><th className="num">Total</th><th /><th>Right</th><th>Date</th><th className="num">Total</th><th>Finding</th></tr></thead>
        <tbody>
          {c.rows.map((r) => {
            const differs = (f: string) => r.differences.some((d) => d.field === f)
            return (
              <tr key={r.position}>
                <Half s={r.left} differs={differs} />
                <td className="mark-cell"><Mark name={r.status === 'match' ? 'read' : r.status === 'possible' ? 'unsure' : 'wrong'} /></td>
                <Half s={r.right} differs={differs} />
                <td>{finding(r)}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </>
  )
}

function Half({ s, differs }: { s: Side | null; differs: (f: string) => boolean }) {
  if (!s) return <><td className="gap" colSpan={3}>Not there</td></>
  const cls = (f: string) => (differs(f) ? 'bad' : undefined)
  return (
    <>
      <td><a className={cls('invoice_number')} href={`#/records/${s.id}`}>{s.invoice_number ?? 'No number'}</a><br /><span className="quiet">{s.supplier_name}</span></td>
      <td className="nowrap"><span className={cls('invoice_date')}>{day(s.invoice_date)}</span></td>
      <td className="num"><span className={cls('total')}>{money(s.total)}</span> {s.currency}</td>
    </>
  )
}

function finding(r: CheckDetail['rows'][number]): string {
  if (r.status === 'match') return ''
  if (r.status === 'only_left') return 'Missing on the right'
  if (r.status === 'only_right') return 'Missing on the left'
  const text = r.differences.map((d) => {
    const name = FIELD_LABEL[d.field as FieldName] ?? d.field
    return d.difference ? `${name} differs by ${money(d.difference.replace('-', ''))}` : `${name} differs`
  })
  const why = r.note ? r.note[0]!.toUpperCase() + r.note.slice(1) : ''
  return [why, ...text].filter(Boolean).join('. ')
}
