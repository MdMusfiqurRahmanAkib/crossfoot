import { useEffect, useRef, useState } from 'react'
import type { PageData } from '../api'
import { usePicture, useData } from '../hooks'

export interface Spot {
  page: number
  box?: [number, number, number, number] | null
  cell?: [number, number] | null
  wrong?: boolean
}

interface Props {
  documentId: string
  page: number
  sheet: boolean
  spots: Spot[]
  focus: Spot | null
}

/** The source page with the figure under review outlined where it was read. */
export function PageView({ documentId, page, sheet, spots, focus }: Props) {
  const { data, error } = useData<PageData>(`/documents/${documentId}/pages/${page}`)
  const picture = usePicture(sheet ? null : `/documents/${documentId}/pages/${page}/image`)
  const [loaded, setLoaded] = useState(false)
  const here = useRef<HTMLDivElement & HTMLTableCellElement>(null)

  useEffect(() => setLoaded(false), [documentId, page])
  useEffect(() => {
    here.current?.scrollIntoView({ block: 'center', inline: 'nearest', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' })
  }, [focus, loaded, data])

  if (error && !picture.src) return <p className="empty">{error}</p>
  if (!data) return <p className="empty">Loading the page.</p>

  if (sheet && data.rows) {
    const on = focus?.page === page ? focus.cell : null
    const marked = new Set(spots.filter((s) => s.page === page && s.cell).map((s) => s.cell!.join()))
    return (
      <div className="sheet" tabIndex={0} aria-label="Spreadsheet contents">
        <table>
          <tbody>
            {data.rows.map((row, r) => (
              <tr key={r}>
                <th scope="row">{(data.first_row ?? 0) + r + 1}</th>
                {row.map((c, i) => {
                  const is = on && on[0] === r && on[1] === i
                  return (
                    <td key={i} ref={is ? here : undefined} className={is ? 'spot-on' : marked.has(`${r},${i}`) ? 'spot' : undefined}>
                      {c}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    )
  }

  if (picture.error) return <p className="empty">{picture.error}</p>
  const place = (b: [number, number, number, number]) => {
    const [w, h] = [data.width || 1, data.height || 1]
    const pad = 0.004
    return {
      left: `${(b[0] / w - pad) * 100}%`,
      top: `${(b[1] / h - pad) * 100}%`,
      width: `${((b[2] - b[0]) / w + 2 * pad) * 100}%`,
      height: `${((b[3] - b[1]) / h + 2 * pad) * 100}%`,
    }
  }
  return (
    <div className="paper">
      {picture.src ? <img src={picture.src} alt={`Page ${page} of the document`} onLoad={() => setLoaded(true)} /> : <p className="empty">Loading the page.</p>}
      {loaded &&
        spots.map((s, i) => s.page === page && s.box && <div key={i} className={s.wrong ? 'box box-wrong' : 'box'} style={place(s.box)} />)}
      {loaded && focus?.page === page && focus.box && (
        <div ref={here} className={focus.wrong ? 'box box-on box-wrong' : 'box box-on'} style={place(focus.box)} />
      )}
    </div>
  )
}
