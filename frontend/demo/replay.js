// Answers the page's API calls from a recording, so the interface can be tried without a server.
// record.py fills RECORDING. Nothing is computed here except plain filtering.
const SAVED = 'This is a recording, so nothing can be changed. Run the project to upload, correct and approve.'
const answer = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
const refuse = (message, status = 409) => answer({ error: { message } }, status)
const plain = (s) => (s ?? '').toLowerCase()

function records(q) {
  const min = q.get('min_total'), max = q.get('max_total'), from = q.get('date_from'), to = q.get('date_to')
  return RECORDING.records.filter((r) =>
    (!q.get('status') || r.status === q.get('status')) && (!q.get('document') || r.document_id === q.get('document')) &&
    (!q.get('currency') || r.currency === q.get('currency').toUpperCase()) &&
    (!min || Number(r.total) >= Number(min)) && (!max || (r.total !== null && Number(r.total) <= Number(max))) &&
    (!from || r.invoice_date >= from) && (!to || (r.invoice_date && r.invoice_date <= to)))
}

function search(q) {
  const text = plain(q.get('q')), mode = q.get('mode') ?? 'hybrid'
  const allowed = new Set(records(q).map((r) => r.id))
  const saved = RECORDING.searches[`${mode}:${text}`]
  const hits = saved ?? records(q)
    .filter((r) => mode !== 'semantic' && [r.invoice_number, r.supplier_name, r.customer_name].some((v) => plain(v).includes(text)))
    .map((r) => ({ document_id: r.document_id, filename: r.filename, page: r.page_from, snippet: null, record: r,
      matched: [plain(r.invoice_number).includes(text) ? 'number' : 'name'] }))
  return hits.filter((h) => !h.record || allowed.has(h.record.id))
}

const real = window.fetch.bind(window)
window.fetch = async (input, init = {}) => {
  const url = new URL(String(input), 'http://recording')
  if (!url.pathname.startsWith('/api/')) return real(input, init)
  const path = url.pathname.slice(4), q = url.searchParams, [, kind, id, , page, image] = path.split('/')
  if ((init.method ?? 'GET') !== 'GET') {
    if (path !== '/reconciliations') return refuse(SAVED)
    const { left_documents: l, right_documents: r } = JSON.parse(init.body)
    const c = RECORDING.checks.find((c) => c.left + '' === l + '' && c.right + '' === r + '')
    return c ? answer(c.detail) : refuse('This pair was not recorded. Try march-invoices.pdf with march-register.xlsx, or kingsway-statement.pdf with ledger-export.csv.')
  }
  if (kind === 'stats') return answer(RECORDING.stats)
  if (kind === 'documents' && !id) {
    const s = q.get('status'), items = RECORDING.documents.filter((d) => !s || d.status === s)
    return answer({ total: items.length, items })
  }
  if (kind === 'documents' && image) return real(RECORDING.pictures[`${id}/${page}`])
  if (kind === 'documents' && page) return answer(RECORDING.pages[`${id}/${page}`])
  if (kind === 'documents') return answer(RECORDING.documents.find((d) => d.id === id))
  if (kind === 'records' && id) return answer(RECORDING.details[id])
  if (kind === 'records') return answer({ total: records(q).length, items: records(q) })
  if (kind === 'search') return answer({ hits: search(q) })
  if (kind === 'reconciliations' && !id) return answer(RECORDING.checks.map((c) => c.detail))
  const c = RECORDING.checks.find((c) => c.detail.id === id)?.detail
  return c ? answer({ ...c, rows: c.rows.filter((r) => !q.get('status') || r.status === q.get('status')) }) : refuse('Not in the recording.', 404)
}

// downloads need the server too
document.addEventListener('click', (e) => e.target.closest?.('a[href^="/api/"]') && e.preventDefault(), true)
