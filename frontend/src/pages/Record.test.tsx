// @vitest-environment jsdom
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { Evidence, RecordDetail } from '../api'
import { RecordPage, clean, markFor } from './Record'

const seen = (over: Partial<Evidence> = {}): Evidence => ({ confidence: 0.98, raw: '', page: 1, box: [10, 10, 50, 20], cell: null, source: 'ranker', note: null, guess: null, ...over })

const record = (over: Partial<RecordDetail> = {}): RecordDetail => ({
  id: 'r1', document_id: 'd1', filename: 'a.pdf', position: 1, kind: 'invoice', page_from: 1, page_to: 1,
  invoice_number: 'INV-1', invoice_date: '2024-04-03', supplier_name: 'Oakfield', customer_name: 'Taylor',
  subtotal: '100.00', tax: '20.00', total: '125.00', currency: 'GBP', status: 'needs_review', version: 4, errors: 1, warnings: 0, top_issue: null,
  evidence: { invoice_number: seen(), invoice_date: seen(), supplier_name: seen(), customer_name: seen(), subtotal: seen(), tax: seen(), total: seen(), currency: seen() },
  extras: {}, notes: [], corrections: [], approved_by: null, approved_at: null,
  line_items: [{ description: 'Paper', quantity: '4', unit_price: '25.00', amount: '100.00', page: 1, box: null }],
  issues: [{ rule: 'total_mismatch', severity: 'error', field: 'total', message: 'Subtotal and tax come to 120.00, the total says 125.00.', expected: '120.00', found: '125.00', line: null, related_record: null }],
  ...over,
})

const calls: { method: string; url: string; body: any }[] = []
let current: RecordDetail
let patchStatus = 200

beforeEach(() => {
  calls.length = 0
  current = record()
  patchStatus = 200
  window.matchMedia = (() => ({ matches: true })) as never
  Element.prototype.scrollIntoView = () => {}
  URL.createObjectURL = () => 'blob:x'
  URL.revokeObjectURL = () => {}
  vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
    const method = init.method ?? 'GET'
    calls.push({ method, url, body: init.body && JSON.parse(init.body as string) })
    const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status })
    if (method === 'PATCH') {
      if (patchStatus !== 200) return json({ error: { message: 'Someone else changed this record while you had it open. Reload to see their version.' } }, patchStatus)
      current = record({ total: '120.00', issues: [], version: 5, status: 'ready' })
      return json(current)
    }
    if (url.includes('/records?')) return json({ total: 0, items: [] })
    if (url.endsWith('/approve')) return json({ ...current, status: 'approved' })
    if (url.includes('/records/')) return json(current)
    if (url.endsWith('/image')) return new Response('x')
    if (url.includes('/pages/')) return json({ number: 1, width: 600, height: 800, text: '', rows: null, notes: [] })
    return json({ id: 'd1', pages: [{ number: 1, source: 'text', notes: [] }], history: [] })
  })
})
afterEach(cleanup)

test('a corrected total is sent with the version that was open, and the finding goes away', async () => {
  const user = userEvent.setup()
  render(<RecordPage id="r1" />)
  await screen.findByText(/Subtotal and tax come to 120.00/)
  const total = screen.getByLabelText('Total, GBP')
  await user.clear(total)
  await user.type(total, '120.00')
  await user.click(screen.getByRole('button', { name: 'Save corrections' }))
  await screen.findByText('Every check passed.')
  const patch = calls.find((c) => c.method === 'PATCH')!
  expect(patch.body).toMatchObject({ version: 4, fields: { total: '120.00' } })
  expect(Object.keys(patch.body.fields)).toEqual(['total'])
})

test('tabbing into an amount and typing replaces it', async () => {
  const user = userEvent.setup()
  render(<RecordPage id="r1" />)
  const total = (await screen.findByLabelText('Total, GBP')) as HTMLInputElement
  screen.getByLabelText('Tax').focus()
  await user.tab()
  expect(document.activeElement).toBe(total)
  await user.keyboard('120.00')
  expect(total.value).toBe('120.00')
})

test('a record with open errors cannot be approved by accident', async () => {
  render(<RecordPage id="r1" />)
  expect(await screen.findByRole('button', { name: 'Approve despite the errors' })).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Approve and open the next' })).toBeNull()
})

test('a clash with another reviewer keeps the edit on screen and offers a reload', async () => {
  patchStatus = 409
  const user = userEvent.setup()
  render(<RecordPage id="r1" />)
  const supplier = await screen.findByLabelText('Supplier')
  await user.type(supplier, ' Ltd')
  await user.click(screen.getByRole('button', { name: 'Save corrections' }))
  await screen.findByRole('alert')
  expect((supplier as HTMLInputElement).value).toBe('Oakfield Ltd')
  expect(screen.getByRole('button', { name: 'Reload' })).toBeTruthy()
})

test('an ambiguous date offers both readings', async () => {
  current = record({
    evidence: { ...record().evidence, invoice_date: seen({ confidence: 0.55, guess: '2024-03-04', note: 'day and month could be swapped' }) },
    issues: [{ rule: 'ambiguous_date', severity: 'warning', field: 'invoice_date', message: 'Check the invoice date.', expected: null, found: null, line: null, related_record: null }],
  })
  const user = userEvent.setup()
  render(<RecordPage id="r1" />)
  await screen.findByRole('button', { name: '3 Apr 2024 is right' })
  await user.click(screen.getByRole('button', { name: 'Use 4 Mar 2024' }))
  await user.click(screen.getByRole('button', { name: 'Save corrections' }))
  await waitFor(() => expect(calls.find((c) => c.method === 'PATCH')?.body.fields).toEqual({ invoice_date: '2024-03-04' }))
})

test('marks follow the findings', () => {
  const good = record({ issues: [] })
  expect(markFor('total', good)).toBe('crossfooted')
  expect(markFor('subtotal', good)).toBe('footed')
  expect(markFor('total', record())).toBe('wrong')
  expect(markFor('tax', record({ tax: null }))).toBeNull()
  expect(markFor('supplier_name', record({ evidence: { ...good.evidence, supplier_name: seen({ source: 'person' }) } }))).toBe('person')
})

test.each([['RM 1,234.50', '1234.50'], ['1.234,50 EUR', '1234.50'], ['12,000', '12000'], ['-5.00', '-5.00']])('a printed amount %s becomes %s', (a, b) => {
  expect(clean('total', a)).toBe(b)
})
