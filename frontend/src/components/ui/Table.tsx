import type { ReactNode } from 'react'

/** Celda de la columna fija de `Table stickyLast`: fondo opaco para tapar lo que pasa debajo. */
export const STICKY_CELL = 'sticky right-0 bg-surface'

export function Table({
  headers,
  children,
  footer,
  secondary,
  stickyLast = false,
  dense = false,
}: {
  headers: (string | ReactNode)[]
  children: ReactNode
  footer?: ReactNode
  /** Columnas (índice base 1) que se ocultan en pantallas chicas: en un teléfono
   *  vale más ver cinco columnas legibles que nueve tras un scroll lateral. */
  secondary?: number[]
  /** La última columna (acciones) queda fija a la derecha: si la tabla no cabe,
   *  se desplaza el resto y el botón sigue a la vista. Sus celdas llevan `STICKY_CELL`. */
  stickyLast?: boolean
  /** Celdas con 12px de margen lateral en vez de 16: para tablas anchas que
   *  deben caber sin scroll lateral en una laptop. Las filas usan `px-3`. */
  dense?: boolean
}) {
  return (
    <div className="panel overflow-hidden">
      <div className="overflow-x-auto">
        <table className="w-full text-sm" data-secondary={secondary?.join(' ')}>
          <thead>
            <tr className="border-b border-border bg-surface-2/40 text-left">
              {headers.map((header, index) => (
                <th
                  key={index}
                  className={`whitespace-nowrap ${dense ? 'px-3' : 'px-4'} py-2.5 text-[11px] font-semibold uppercase tracking-wider text-muted ${
                    stickyLast && index === headers.length - 1 ? STICKY_CELL : ''
                  }`}
                >
                  {header}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-border">{children}</tbody>
        </table>
      </div>
      {footer}
    </div>
  )
}

/** Mientras carga una lista: la forma de la tabla (encabezado y filas), no un
 *  bloque gris. Las barras varían de ancho para que se lea como texto. */
export function TableSkeleton({ rows = 6, columns = 5 }: { rows?: number; columns?: number }) {
  const widths = ['w-24', 'w-40', 'w-28', 'w-20', 'w-16', 'w-32']
  return (
    <div className="panel overflow-hidden" aria-busy="true" aria-label="Cargando">
      <div className="flex gap-6 border-b border-border bg-surface-2/40 px-4 py-3">
        {Array.from({ length: columns }, (_, index) => (
          <div key={index} className="h-2.5 w-16 animate-pulse rounded bg-surface-2" />
        ))}
      </div>
      <div className="divide-y divide-border">
        {Array.from({ length: rows }, (_, row) => (
          <div key={row} className="flex items-center gap-6 px-4 py-3.5">
            {Array.from({ length: columns }, (_, column) => (
              <div
                key={column}
                className={`h-3 animate-pulse rounded bg-surface-2 ${widths[(row + column) % widths.length]} ${
                  column === columns - 1 ? 'ml-auto' : ''
                }`}
              />
            ))}
          </div>
        ))}
      </div>
    </div>
  )
}

export function Card({
  children,
  className = '',
  onClick,
}: {
  children: ReactNode
  className?: string
  onClick?: () => void
}) {
  return (
    <div
      className={`panel p-5 ${className}`}
      onClick={onClick}
      // Una tarjeta clicable también se abre con teclado; una estática no roba el tab.
      role={onClick ? 'button' : undefined}
      tabIndex={onClick ? 0 : undefined}
      onKeyDown={
        onClick
          ? (event) => {
              if (event.key === 'Enter' || event.key === ' ') {
                event.preventDefault()
                onClick()
              }
            }
          : undefined
      }
    >
      {children}
    </div>
  )
}
