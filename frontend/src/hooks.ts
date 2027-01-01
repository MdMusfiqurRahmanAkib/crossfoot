import { useCallback, useEffect, useRef, useState } from 'react'
import { blob, get } from './api'

/** Load a path, and again every `every` ms while it returns true for the latest data. */
export function useData<T>(path: string | null, every?: (d: T) => number | false) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const latest = useRef(0)
  const again = useRef(every)
  again.current = every

  const load = useCallback(async () => {
    if (!path) return
    const ticket = ++latest.current
    try {
      const d = await get<T>(path)
      if (ticket === latest.current) {
        setData(d)
        setError(null)
      }
      return d
    } catch (e) {
      if (ticket === latest.current) setError((e as Error).message)
    }
  }, [path])

  useEffect(() => {
    let timer: number | undefined
    let live = true
    const tick = async () => {
      const d = await load()
      const wait = d ? again.current?.(d) : again.current && 4000
      if (live && wait) timer = window.setTimeout(tick, wait)
    }
    tick()
    return () => {
      live = false
      latest.current++
      clearTimeout(timer)
    }
  }, [load])

  return { data, error, reload: load, setData }
}

/** Page pictures go through fetch so that the API key travels in a header, not in the address. */
export function usePicture(path: string | null) {
  const [src, setSrc] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    setSrc(null)
    setError(null)
    if (!path) return
    let url: string | null = null
    let live = true
    blob(path)
      .then((b) => {
        url = URL.createObjectURL(b)
        if (live) setSrc(url)
        else URL.revokeObjectURL(url)
      })
      .catch((e: Error) => live && setError(e.message))
    return () => {
      live = false
      if (url) URL.revokeObjectURL(url)
    }
  }, [path])
  return { src, error }
}

export function useRoute(): string[] {
  const read = () => location.hash.replace(/^#\/?/, '').split('/').filter(Boolean)
  const [route, setRoute] = useState(read)
  useEffect(() => {
    const f = () => {
      setRoute(read())
      window.scrollTo(0, 0)
    }
    addEventListener('hashchange', f)
    return () => removeEventListener('hashchange', f)
  }, [])
  return route
}

export function useDebounced<T>(value: T, ms = 250): T {
  const [v, setV] = useState(value)
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms)
    return () => clearTimeout(t)
  }, [value, ms])
  return v
}
