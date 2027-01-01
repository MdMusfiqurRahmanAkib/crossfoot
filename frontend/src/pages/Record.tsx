import { useCallback, useEffect, useMemo, useLayoutEffect, useRef, useState } from 'react'
import { type DocDetail, FIELDS, type FieldName, type Issue, type Item, type RecordDetail, type RecordSummary, get, send } from '../api'
import { Mark, MarkKey, type MarkName } from '../components/Marks'
import { PageView, type Spot } from '../components/PageView'
import { FIELD_LABEL, KIND, RECORD_STATUS, day, moment, money, quantity } from '../format'
import { useData } from '../hooks'

const AMOUNTS: FieldName[] = ['subtotal', 'tax', 'total']
type Draft = Partial<Record<FieldName, string>>

/** Which auditor's mark belongs beside a field, judged from the open issues. */
export function markFor(name: FieldName, r: Pick<RecordDetail, 'evidence' | 'issues' | 'line_items' | FieldName>): MarkName | null {
  const about = r.issues.filter((i) => i.field === name && i.severity !== 'info')
  if (about.some((i) => i.severity === 'error')) return 'wrong'
  if (about.length) return 'unsure'
  if (r[name] == null) return null
  if (r.evidence[name]?.source === 'person') return 'person'
  const broken = (rule: string) => r.issues.some((i) => i.rule === rule)
  if (name === 'total' && r.subtotal != null && r.tax != null && !broken('total_mismatch')) return 'crossfooted'
  if (name === 'subtotal' && r.line_items.length > 0 && !broken('lines_mismatch')) return 'footed'
  return 'read'
}

export function RecordPage({ id }: { id: string }) {
  const { data: r, error, setData, reload } = useData<RecordDetail>(`/records/${id}`)
  const { data: doc } = useData<DocDetail>(r ? `/documents/${r.document_id}` : null)
  const [draft, setDraft] = useState<Draft>({})
  const [items, setItems] = useState<Item[] | null>(null)
  const [focus, setFocus] = useState<Spot | null>(null)
  const [page, setPage] = useState<number | null>(null)
  const [note, setNote] = useState('')
  const [problem, setProblem] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const form = useRef<HTMLFormElement>(null)

  const sheet = doc?.pages[0]?.source === 'sheet'
  const shown = page ?? r?.page_from ?? 1
  const dirty = Object.keys(draft).length > 0 || items !== null

  const spots = useMemo<Spot[]>(() => {
    if (!r) return []
    return FIELDS.flatMap((f) => {
      const e = r.evidence[f]
      return e?.page && (e.box || e.cell) ? [{ page: e.page, box: e.box, cell: e.cell, wrong: markFor(f, r) === 'wrong' }] : []
    })
  }, [r])

  const look = (f: FieldName) => {
    const e = r?.evidence[f]
    if (!e?.page) return setFocus(null)
    setPage(e.page)
    setFocus({ page: e.page, box: e.box, cell: e.cell, wrong: r ? markFor(f, r) === 'wrong' : false })
  }

  const save = useCallback(async (): Promise<RecordDetail | null> => {
    if (!r) return null
    setBusy(true)
    setProblem(null)
    try {
      const fields = Object.fromEntries(Object.entries(draft).map(([k, v]) => [k, v.trim() === '' ? null : AMOUNTS.includes(k as FieldName) ? v.replace(/[,\s]/g, '') : v.trim()]))
      const body = { version: r.version, fields, note: note || null, ...(items ? { line_items: items.map(({ description, quantity: q, unit_price, amount }) => ({ description, quantity: q || null, unit_price: unit_price || null, amount: amount || null })) } : {}) }
      const next = await send<RecordDetail>('PATCH', `/records/${id}`, body)
      setData(next)
      setDraft({})
      setItems(null)
      setNote('')
      return next
    } catch (e) {
      setProblem((e as Error).message)
      return null
    } finally {
      setBusy(false)
    }
  }, [r, draft, items, note, id, setData])

  const approve = async (acknowledge = false) => {
    const latest = dirty ? await save() : r
    if (!latest) return
    setBusy(true)
    try {
      setData(await send<RecordDetail>('POST', `/records/${id}/approve`, { version: latest.version, acknowledge_errors: acknowledge }))
      const rest = await get<{ items: RecordSummary[] }>('/records?status=needs_review&limit=2')
      const next = rest.items.find((x) => x.id !== id)
      location.hash = next ? `#/records/${next.id}` : '#/review'
    } catch (e) {
      setProblem((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  // Ctrl+Enter saves. Enter in a field moves to the next one, as in a spreadsheet.
  useEffect(() => {
    const f = (e: KeyboardEvent) => {
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && dirty) {
        e.preventDefault()
        save()
      }
    }
    addEventListener('keydown', f)
    return () => removeEventListener('keydown', f)
  }, [dirty, save])
  const advance = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key !== 'Enter' || e.ctrlKey || e.metaKey) return
    e.preventDefault()
    const all = [...(form.current?.querySelectorAll<HTMLInputElement>('input[data-field]') ?? [])]
    all[all.indexOf(e.currentTarget) + 1]?.focus()
  }

  if (error) return <p className="error">{error}</p>
  if (!r) return null
  const errors = r.issues.filter((i) => i.severity === 'error')
  const lines = items ?? r.line_items
  const edit = (n: number, k: keyof Item, v: string) => setItems(lines.map((it, i) => (i === n ? { ...it, [k]: v } : it)))
  const pages = Array.from({ length: r.page_to - r.page_from + 1 }, (_, i) => r.page_from + i)

  return (
    <div className="desk">
      <section className="source">
        {pages.length > 1 && (
          <div className="pager">
            <button disabled={shown <= r.page_from} onClick={() => setPage(shown - 1)}>Previous</button>
            <span>Page {shown}, this invoice covers {r.page_from} to {r.page_to}</span>
            <button disabled={shown >= r.page_to} onClick={() => setPage(shown + 1)}>Next</button>
          </div>
        )}
        {doc && <PageView documentId={r.document_id} page={shown} sheet={sheet} spots={spots} focus={focus} />}
      </section>

      <form ref={form} onSubmit={(e) => { e.preventDefault(); save() }}>
        <div className="title">
          <h1>{r.supplier_name ?? 'Supplier not stated'}</h1>
          <p>{KIND[r.kind]} from <a href={`#/documents/${r.document_id}`}>{r.filename}</a>. {RECORD_STATUS[r.status]}{r.approved_by && ` by ${r.approved_by}, ${moment(r.approved_at!)}`}.</p>
        </div>

        <Findings issues={r.issues} onPick={(f) => form.current?.querySelector<HTMLInputElement>(`[data-field="${f}"]`)?.focus()} />

        <table className="fields">
          <tbody>
            {FIELDS.filter((f) => !AMOUNTS.includes(f)).map((f) => (
              <FieldRow key={f} name={f} r={r} draft={draft} setDraft={setDraft} onFocus={() => look(f)} onKeyDown={advance} />
            ))}
          </tbody>
        </table>

        <table className="lines">
          <thead>
            <tr><th>Description</th><th className="num">Quantity</th><th className="num">Unit price</th><th className="num">Amount</th></tr>
          </thead>
          <tbody>
            {lines.map((it, n) => {
              const bad = r.issues.some((i) => i.line === n + 1)
              const point = () => it.page && it.box && (setPage(it.page), setFocus({ page: it.page, box: it.box, wrong: bad }))
              return (
                <tr key={n} className={bad ? 'row-bad' : undefined} onFocus={point as () => void}>
                  <td><input aria-label={`Line ${n + 1} description`} value={it.description} onChange={(e) => edit(n, 'description', e.target.value)} /></td>
                  {(['quantity', 'unit_price', 'amount'] as const).map((k) => (
                    <td key={k}>
                      <Figure label={`Line ${n + 1} ${k.replace('_', ' ')}`} value={it[k]} show={k === 'quantity' ? quantity : money} onChange={(v) => edit(n, k, v)} />
                    </td>
                  ))}
                </tr>
              )
            })}
          </tbody>
        </table>
        <p className="lines-foot">
          {lines.length === 0 && 'No lines were found. '}
          <button type="button" className="link" onClick={() => setItems([...lines, { description: '', quantity: null, unit_price: null, amount: null }])}>Add a line</button>
          {items && lines.length > 0 && <button type="button" className="link" onClick={() => setItems(lines.slice(0, -1))}>Remove the last line</button>}
        </p>

        <table className="fields totals">
          <tbody>
            <FieldRow name="subtotal" r={r} draft={draft} setDraft={setDraft} onFocus={() => look('subtotal')} onKeyDown={advance} />
            {Object.entries(r.extras).map(([k, v]) => (
              <tr key={k}><th>{k[0]!.toUpperCase() + k.slice(1)}</th><td className="num fixed">{money(v)}</td><td /></tr>
            ))}
            <FieldRow name="tax" r={r} draft={draft} setDraft={setDraft} onFocus={() => look('tax')} onKeyDown={advance} />
            <FieldRow name="total" r={r} draft={draft} setDraft={setDraft} onFocus={() => look('total')} onKeyDown={advance} />
          </tbody>
        </table>

        {problem && (
          <p className="error" role="alert">
            {problem} {problem.includes('Someone else') && <button type="button" className="link" onClick={() => { setDraft({}); setItems(null); setProblem(null); reload() }}>Reload</button>}
          </p>
        )}
        {dirty && <label className="note">Reason for the change, if it is worth recording <input value={note} onChange={(e) => setNote(e.target.value)} /></label>}
        <p className="actions">
          <button disabled={!dirty || busy}>Save corrections</button>
          {r.status !== 'approved' && (
            <button type="button" className="solid" disabled={busy} onClick={() => approve(!dirty && errors.length > 0)}>
              {!dirty && errors.length > 0 ? 'Approve despite the errors' : 'Approve and open the next'}
            </button>
          )}
          {dirty && <button type="button" className="link" onClick={() => { setDraft({}); setItems(null) }}>Undo my edits</button>}
        </p>

        {r.corrections.length > 0 && (
          <>
            <h2>Changes</h2>
            <ol className="history">
              {r.corrections.map((c, i) => (
                <li key={i}>
                  <time>{moment(c.at)}</time> {c.reviewer}{' '}
                  {c.field === 'items' ? 'edited the lines' : c.old_value === c.new_value
                    ? <>confirmed {label(c.field)} as {c.new_value}</>
                    : <>changed {label(c.field)} from {c.old_value ?? 'nothing'} to {c.new_value ?? 'nothing'}</>}
                  {c.note && `. ${c.note}`}
                </li>
              ))}
            </ol>
          </>
        )}
        {r.notes.map((n, i) => <p key={i} className="quiet">{n}</p>)}
        <MarkKey />
      </form>
    </div>
  )
}

const label = (f: string) => (FIELD_LABEL[f as FieldName] ?? f).toLowerCase()

function Findings({ issues, onPick }: { issues: Issue[]; onPick: (f: string) => void }) {
  if (!issues.length) return <p className="findings">Every check passed.</p>
  return (
    <ul className="findings">
      {issues.map((i, n) => (
        <li key={n} className={i.severity}>
          <Mark name={i.severity === 'error' ? 'wrong' : i.severity === 'warning' ? 'unsure' : 'read'} />
          <span>
            {i.field && i.field in FIELD_LABEL && i.field !== 'items'
              ? <button type="button" className="plain" onClick={() => onPick(i.field!)}>{i.message}</button> : i.message}
            {i.related_record && <> <a href={`#/records/${i.related_record}`}>Compare</a></>}
          </span>
        </li>
      ))}
    </ul>
  )
}

interface RowProps {
  name: FieldName
  r: RecordDetail
  draft: Draft
  setDraft: (d: Draft) => void
  onFocus: () => void
  onKeyDown: (e: React.KeyboardEvent<HTMLInputElement>) => void
}

function FieldRow({ name, r, draft, setDraft, onFocus, onKeyDown }: RowProps) {
  const e = r.evidence[name]
  const amount = AMOUNTS.includes(name)
  const value = draft[name] ?? r[name] ?? ''
  const mark = name in draft ? 'person' : markFor(name, r)
  const set = (v: string) => {
    const next = { ...draft }
    if (v === (r[name] ?? '') && mark !== 'unsure') delete next[name]
    else next[name] = v
    setDraft(next)
  }
  const unsure = mark === 'unsure' && !(name in draft)
  return (
    <tr className={`field-${name}`}>
      <th scope="row"><label htmlFor={`f-${name}`}>{FIELD_LABEL[name]}{name === 'total' && r.currency ? `, ${r.currency}` : ''}</label></th>
      <td>
        {amount
          ? <Figure id={`f-${name}`} field={name} value={value} show={money} onChange={set} onFocus={onFocus} onKeyDown={onKeyDown} />
          : name === 'invoice_date'
            // written out when at rest: nobody can misread 3 Apr 2024
            ? <Figure id={`f-${name}`} field={name} value={value} text hint="YYYY-MM-DD" show={(v) => (/^\d{4}-\d\d-\d\d$/.test(v ?? '') ? day(v) : (v ?? ''))} onChange={set} onFocus={onFocus} onKeyDown={onKeyDown} />
            : <input id={`f-${name}`} data-field={name} value={value} onChange={(x) => set(x.target.value)} onFocus={onFocus} onKeyDown={onKeyDown} />}
        {unsure && (
          <span className="offer">
            {r[name] != null && <button type="button" className="link" onClick={() => setDraft({ ...draft, [name]: String(r[name]) })}>{name === 'invoice_date' ? day(r[name]) : 'This'} is right</button>}
            {e?.guess && <button type="button" className="link" onClick={() => setDraft({ ...draft, [name]: clean(name, e.guess!) })}>Use {name === 'invoice_date' ? day(e.guess) : e.guess}</button>}
          </span>
        )}
        {r[name] == null && e?.guess && !unsure && !(name in draft) && (
          <span className="offer"><button type="button" className="link" onClick={() => setDraft({ ...draft, [name]: clean(name, e.guess!) })}>Use {e.guess}</button></span>
        )}
      </td>
      <td className="mark-cell">{mark && <Mark name={mark} />}</td>
    </tr>
  )
}

/** A guess is the text as printed. Amounts need the currency and separators taken off. */
export function clean(name: FieldName, guess: string): string {
  if (!AMOUNTS.includes(name)) return guess
  const s = guess.replace(/[^\d.,-]/g, '')
  const decimal = Math.max(s.lastIndexOf('.'), s.lastIndexOf(','))
  if (decimal < 0 || s.length - decimal - 1 !== 2) return s.replace(/[.,]/g, '')
  return s.slice(0, decimal).replace(/[.,]/g, '') + '.' + s.slice(decimal + 1)
}

/** Shows a grouped figure, and the bare number while it is being edited. */
function Figure({ value, show, onChange, field, label: name, id, text, hint, onFocus, onKeyDown }: {
  value: string | null
  show: (v: string | null) => string
  onChange: (v: string) => void
  field?: string
  label?: string
  id?: string
  text?: boolean
  hint?: string
  onFocus?: () => void
  onKeyDown?: (e: React.KeyboardEvent<HTMLInputElement>) => void
}) {
  const [on, setOn] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  // swapping the text on focus drops the selection that Tab made, and typing would then append
  useLayoutEffect(() => { if (on) input.current?.select() }, [on])
  return (
    <input ref={input} id={id} className={text ? undefined : 'num'} inputMode={text ? undefined : 'decimal'} placeholder={on ? hint : undefined} data-field={field} aria-label={name} value={on ? (value ?? '') : show(value)}
      onFocus={() => { setOn(true); onFocus?.() }} onBlur={() => setOn(false)} onKeyDown={onKeyDown} onChange={(e) => onChange(e.target.value)} />
  )
}
