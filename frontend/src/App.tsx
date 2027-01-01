import { useState } from 'react'
import { identity, type Stats } from './api'
import { useData, useRoute } from './hooks'
import { CrossCheck } from './pages/CrossCheck'
import { DocumentPage } from './pages/Document'
import { Inbox } from './pages/Inbox'
import { RecordPage } from './pages/Record'
import { Review } from './pages/Review'
import { Search } from './pages/Search'

const NAV = [
  ['', 'Documents'],
  ['review', 'Review'],
  ['search', 'Search'],
  ['cross-check', 'Cross-check'],
] as const

export function App() {
  const [page = '', id] = useRoute()
  const { data: stats } = useData<Stats>('/stats', () => 3000)
  const here = page === 'documents' ? '' : page === 'records' ? 'review' : page

  return (
    <>
      <header className="bar">
        <a className="name" href="#/">
          Crossfoot
        </a>
        <nav aria-label="Main">
          {NAV.map(([path, label]) => (
            <a key={path} href={`#/${path}`} aria-current={here === path ? 'page' : undefined}>
              {label}
              {path === 'review' && !!stats?.to_review && <span className="count">{stats.to_review}</span>}
            </a>
          ))}
        </nav>
        <Who />
      </header>
      <main>
        {page === '' && <Inbox stats={stats} />}
        {page === 'documents' && id && <DocumentPage key={id} id={id} />}
        {page === 'review' && <Review />}
        {page === 'records' && id && <RecordPage key={id} id={id} />}
        {page === 'search' && <Search />}
        {page === 'cross-check' && <CrossCheck key={id ?? ''} id={id} />}
      </main>
    </>
  )
}

/** Corrections are signed. There are no accounts here, just the name of whoever is at the desk. */
function Who() {
  const [open, setOpen] = useState(false)
  const [name, setName] = useState(identity.name)
  const [key, setKey] = useState(identity.key)
  if (!open)
    return (
      <button className="link who" onClick={() => setOpen(true)}>
        {identity.name ? `Reviewing as ${identity.name}` : 'Add your name'}
      </button>
    )
  return (
    <form
      className="who"
      onSubmit={(e) => {
        e.preventDefault()
        identity.name = name.trim()
        identity.key = key.trim()
        setOpen(false)
      }}
    >
      <label>
        Your name <input value={name} onChange={(e) => setName(e.target.value)} autoFocus />
      </label>
      <label>
        API key <input type="password" value={key} onChange={(e) => setKey(e.target.value)} placeholder="if the server needs one" />
      </label>
      <button>Save</button>
    </form>
  )
}
