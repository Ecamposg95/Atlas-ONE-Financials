import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { MoreHorizontal } from 'lucide-react'

export interface RowMenuItem {
  label: string
  onSelect: () => void
  /** Acción que deshace o cancela algo: va en rojo. */
  danger?: boolean
}

/** Acciones secundarias de una fila («⋯»). La principal queda a la vista; el
 *  resto aquí, para que la tabla quepa sin scroll lateral. El menú va en un
 *  portal a <body>, `fixed` y medido contra el botón: dentro de la tabla lo
 *  recortaría su contenedor y lo taparían las celdas fijas (`sticky` crea su
 *  propio contexto de apilamiento). */
export function RowMenu({ items, label }: { items: RowMenuItem[]; label: string }) {
  const [open, setOpen] = useState(false)
  const [position, setPosition] = useState<{ top: number; right: number; up: boolean }>({ top: 0, right: 0, up: false })
  const buttonRef = useRef<HTMLButtonElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return
    const close = () => setOpen(false)
    const onPointer = (event: MouseEvent) => {
      const target = event.target as Node
      if (!menuRef.current?.contains(target) && !buttonRef.current?.contains(target)) close()
    }
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        close()
        buttonRef.current?.focus()
      }
    }
    document.addEventListener('mousedown', onPointer)
    document.addEventListener('keydown', onKey)
    // Un menú fijo que se queda en su sitio mientras la fila se va es peor que cerrarlo.
    window.addEventListener('resize', close)
    document.addEventListener('scroll', close, true)
    menuRef.current?.querySelector<HTMLButtonElement>('button')?.focus()
    return () => {
      document.removeEventListener('mousedown', onPointer)
      document.removeEventListener('keydown', onKey)
      window.removeEventListener('resize', close)
      document.removeEventListener('scroll', close, true)
    }
  }, [open])

  if (items.length === 0) return null

  const toggle = () => {
    const rect = buttonRef.current?.getBoundingClientRect()
    if (rect) {
      const up = rect.bottom + 44 * items.length + 16 > window.innerHeight
      setPosition({ top: up ? rect.top - 4 : rect.bottom + 4, right: window.innerWidth - rect.right, up })
    }
    setOpen((current) => !current)
  }

  return (
    <>
      <button
        ref={buttonRef}
        type="button"
        onClick={toggle}
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        title="Más acciones"
        className={`rounded-md p-1.5 text-muted transition-colors hover:bg-surface-2 hover:text-ink ${open ? 'bg-surface-2 text-ink' : ''}`}
      >
        <MoreHorizontal className="h-4 w-4" />
      </button>
      {open
        ? createPortal(
        <div
          ref={menuRef}
          role="menu"
          style={{ top: position.top, right: position.right, transform: position.up ? 'translateY(-100%)' : undefined }}
          className="fixed z-[55] min-w-[11rem] overflow-hidden rounded-panel border border-border bg-surface py-1 text-left text-sm shadow-float"
        >
          {items.map((item) => (
            <button
              key={item.label}
              type="button"
              role="menuitem"
              onClick={() => {
                setOpen(false)
                item.onSelect()
              }}
              className={`block w-full whitespace-nowrap px-3 py-2 text-left transition-colors hover:bg-surface-2 focus-visible:bg-surface-2 focus-visible:ring-0 ${
                item.danger ? 'text-neg' : 'text-ink'
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>,
            document.body,
          )
        : null}
    </>
  )
}
