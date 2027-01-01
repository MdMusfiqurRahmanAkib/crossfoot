/* Auditors tick figures as they verify them. The same marks are used here: each one says what
   was checked about the number beside it. */

const PATHS = {
  read: 'M3 9.5 L6.5 13 L13 4',
  footed: 'M3 12 L8 4.5 L13 12',
  crossfooted: 'M3 10 L8 3.5 L13 10 M3 14 L8 7.5 L13 14',
  person: 'M3.5 12.5 C5 8 6 4 7.5 4 C9.5 4 5.5 13 8 13 C10 13 10.5 8.5 13 8.5',
  unsure: 'M5 6 C5 2.8 11 2.8 11 6 C11 8.4 8 8.2 8 10.6 M8 13 L8 13.4',
  wrong: 'M4 4 L12 12 M12 4 L4 12',
} as const

export type MarkName = keyof typeof PATHS

export const MARK_MEANING: Record<MarkName, string> = {
  read: 'Read clearly',
  footed: 'Lines add up to this',
  crossfooted: 'Subtotal and tax add up to this',
  person: 'Entered or confirmed by a person',
  unsure: 'Needs a look',
  wrong: 'Does not agree',
}

export function Mark({ name }: { name: MarkName }) {
  return (
    <svg className={`mark mark-${name}`} viewBox="0 0 16 16" role="img" aria-label={MARK_MEANING[name]}>
      <title>{MARK_MEANING[name]}</title>
      <path d={PATHS[name]} />
    </svg>
  )
}

export function MarkKey() {
  return (
    <ul className="mark-key" aria-label="What the marks mean">
      {(Object.keys(PATHS) as MarkName[]).map((m) => (
        <li key={m}>
          <Mark name={m} /> {MARK_MEANING[m]}
        </li>
      ))}
    </ul>
  )
}
