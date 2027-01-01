export type Money = string | null

export interface Doc {
  id: string
  batch_id: string
  filename: string
  media: string | null
  size_bytes: number
  status: 'queued' | 'reading' | 'extracting' | 'indexing' | 'done' | 'partial' | 'failed'
  run: number
  page_count: number | null
  pages_read: number
  records: number
  to_review: number
  error_code: string | null
  error_message: string | null
  created_at: string
  finished_at: string | null
  seconds: number | null
}

export interface PageSummary {
  number: number
  status: 'ok' | 'failed'
  source: 'text' | 'ocr' | 'sheet' | null
  label: string | null
  confidence: number | null
  notes: string[]
  error: string | null
  read_ms: number | null
}

export interface DocDetail extends Doc {
  pages: PageSummary[]
  history: { run: number; stage: string; outcome: string; detail: string | null; ms: number | null; at: string }[]
}

export interface PageData extends PageSummary {
  width: number | null
  height: number | null
  text: string
  rows: string[][] | null
  first_row: number | null
}

export const FIELDS = [
  'supplier_name', 'customer_name', 'invoice_number', 'invoice_date', 'currency', 'subtotal', 'tax', 'total',
] as const
export type FieldName = (typeof FIELDS)[number]

export interface Evidence {
  confidence: number
  raw: string | null
  page: number | null
  box: [number, number, number, number] | null
  cell: [number, number] | null
  source: string
  note: string | null
  guess: string | null
}

export interface RecordSummary {
  id: string
  document_id: string
  filename: string
  position: number
  kind: 'invoice' | 'receipt' | 'credit_note' | 'register_row'
  page_from: number
  page_to: number
  invoice_number: string | null
  invoice_date: string | null
  supplier_name: string | null
  customer_name: string | null
  subtotal: Money
  tax: Money
  total: Money
  currency: string | null
  status: 'needs_review' | 'ready' | 'approved'
  version: number
  errors: number
  warnings: number
  top_issue: string | null
}

export interface Item {
  position?: number
  description: string
  quantity: Money
  unit_price: Money
  amount: Money
  page?: number | null
  box?: [number, number, number, number] | null
}

export interface Issue {
  rule: string
  severity: 'error' | 'warning' | 'info'
  field: string | null
  message: string
  expected: string | null
  found: string | null
  line: number | null
  related_record: string | null
}

export interface RecordDetail extends RecordSummary {
  evidence: Record<FieldName, Evidence>
  extras: Record<string, string>
  notes: string[]
  line_items: Item[]
  issues: Issue[]
  corrections: { field: string; old_value: string | null; new_value: string | null; reviewer: string; note: string | null; at: string }[]
  approved_by: string | null
  approved_at: string | null
}

export interface Hit {
  document_id: string
  filename: string
  page: number
  matched: string[]
  snippet: string | null
  record: Pick<RecordSummary, 'id' | 'kind' | 'invoice_number' | 'invoice_date' | 'supplier_name' | 'customer_name' | 'total' | 'currency' | 'status'> | null
}

export interface Check {
  id: string
  name: string
  status: 'queued' | 'done' | 'failed'
  summary: { counts: Record<string, number>; totals: { currency: string; left: string; right: string; difference: string }[] } | null
  left_files: string[]
  right_files: string[]
  created_at: string
}

export type Side = Pick<RecordSummary, 'id' | 'invoice_number' | 'invoice_date' | 'supplier_name' | 'total' | 'currency'>

export interface CheckDetail extends Check {
  total_rows: number
  rows: {
    position: number
    status: 'match' | 'mismatch' | 'possible' | 'only_left' | 'only_right' | 'duplicate'
    score: number | null
    differences: { field: string; left: string; right: string; difference?: string }[]
    note: string | null
    left: Side | null
    right: Side | null
  }[]
}

export interface Stats {
  documents: number
  in_progress: number
  failed: number
  records: number
  to_review: number
  approved: number
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message)
  }
}

const stored = (key: string) => {
  try {
    return localStorage.getItem(key) ?? ''
  } catch {
    return ''
  }
}

export const identity = {
  get name() {
    return stored('reviewer')
  },
  set name(v: string) {
    localStorage.setItem('reviewer', v)
  },
  get key() {
    return stored('api_key')
  },
  set key(v: string) {
    localStorage.setItem('api_key', v)
  },
}

async function request(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers)
  if (identity.key) headers.set('X-Api-Key', identity.key)
  if (identity.name) headers.set('X-Reviewer', identity.name)
  if (typeof init.body === 'string') headers.set('Content-Type', 'application/json')
  let r: Response
  try {
    r = await fetch('/api' + path, { ...init, headers })
  } catch {
    throw new ApiError(0, 'The server cannot be reached. Check that it is running.')
  }
  if (!r.ok) {
    const body = await r.json().catch(() => null)
    throw new ApiError(r.status, body?.error?.message ?? `The server answered with an error (${r.status}).`)
  }
  return r
}

export const get = async <T,>(path: string): Promise<T> => (await request(path)).json()
export const send = async <T,>(method: string, path: string, body?: unknown): Promise<T> => {
  const r = await request(path, { method, body: body === undefined ? undefined : JSON.stringify(body) })
  return r.status === 204 ? (undefined as T) : r.json()
}
export const blob = async (path: string) => (await request(path)).blob()

export interface Uploaded {
  batch_id: string
  files: { filename: string; document_id: string | null; accepted: boolean; already_uploaded: boolean; error: string | null }[]
}

export async function upload(files: File[], onPart: (sent: number) => void): Promise<Uploaded['files']> {
  // a few files per request, so one huge batch does not sit in a single connection
  const out: Uploaded['files'] = []
  for (let i = 0; i < files.length; i += 5) {
    const form = new FormData()
    files.slice(i, i + 5).forEach((f) => form.append('files', f))
    const r: Uploaded = await (await request('/documents', { method: 'POST', body: form })).json()
    out.push(...r.files)
    onPart(Math.min(i + 5, files.length))
  }
  return out
}

export function query(params: Record<string, string | number | null | undefined>): string {
  const q = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) if (v !== '' && v != null) q.set(k, String(v))
  const s = q.toString()
  return s ? `?${s}` : ''
}
