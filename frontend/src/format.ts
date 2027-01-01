import type { Doc, FieldName, RecordSummary } from './api'

export const FIELD_LABEL: Record<FieldName | 'items', string> = {
  supplier_name: 'Supplier',
  customer_name: 'Customer',
  invoice_number: 'Invoice number',
  invoice_date: 'Invoice date',
  currency: 'Currency',
  subtotal: 'Subtotal',
  tax: 'Tax',
  total: 'Total',
  items: 'Lines',
}

/** Thousands separators on a decimal string, without going through a float. */
export function money(v: string | null | undefined): string {
  if (v == null || v === '') return ''
  const m = /^(-?)(\d+)(?:\.(\d+))?$/.exec(v)
  if (!m) return v
  const whole = m[2]!.replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  const cents = ((m[3] ?? '').replace(/0+$/, '') + '00').slice(0, Math.max(2, (m[3] ?? '').replace(/0+$/, '').length))
  return `${m[1]}${whole}.${cents}`
}

export const quantity = (v: string | null) => (v == null ? '' : v.replace(/\.0+$|(\.\d*?)0+$/, '$1'))

export function day(iso: string | null): string {
  if (!iso) return ''
  const [y, m, d] = iso.slice(0, 10).split('-').map(Number)
  return new Date(y!, m! - 1, d).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })
}

export const moment = (iso: string) =>
  new Date(iso).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })

export const KIND: Record<RecordSummary['kind'], string> = {
  invoice: 'Invoice',
  receipt: 'Receipt',
  credit_note: 'Credit note',
  register_row: 'List entry',
}

export const RECORD_STATUS: Record<RecordSummary['status'], string> = {
  needs_review: 'To review',
  ready: 'Checked',
  approved: 'Approved',
}

export function progress(d: Doc): string {
  switch (d.status) {
    case 'queued':
      return 'Waiting'
    case 'reading':
      return d.page_count && d.page_count > 1 ? `Reading page ${Math.min(d.pages_read + 1, d.page_count)} of ${d.page_count}` : 'Reading'
    case 'extracting':
      return 'Extracting fields'
    case 'indexing':
      return 'Indexing for search'
    case 'done':
      return 'Done'
    case 'partial':
      return 'Done, with gaps'
    case 'failed':
      return 'Failed'
  }
}

export const active = (d: Pick<Doc, 'status'>) => ['queued', 'reading', 'extracting', 'indexing'].includes(d.status)
export const plural = (n: number, one: string, many = one + 's') => `${n.toLocaleString('en-GB')} ${n === 1 ? one : many}`
