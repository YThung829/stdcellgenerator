import type { KeyboardEvent } from 'react'

/** A row that opens something: Tab reaches it, and Enter or Space does what a click does. */
export function openRow(open: () => void) {
  return {
    tabIndex: 0,
    onClick: open,
    onKeyDown: (e: KeyboardEvent) => {
      if (e.target !== e.currentTarget || (e.key !== 'Enter' && e.key !== ' ')) return
      e.preventDefault()
      open()
    },
  }
}
