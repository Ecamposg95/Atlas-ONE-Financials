import { formatDayMonthYear } from '@/lib/format'
import type { ComparisonStatus } from '@/types/api'

/** ¿Se puede mostrar el cambio contra el pasado? Sin el campo (un API viejo)
 *  se compara como siempre. */
export function canCompare(comparison: ComparisonStatus | undefined | null): boolean {
  return comparison?.available ?? true
}

/** En lugar de un «+772 %» contra lo que había antes de usar Atlas: lo dice
 *  y dice por qué. La misma regla que Inicio. */
export function NoComparison({
  comparison,
  className = 'text-xs',
}: {
  comparison: ComparisonStatus | undefined | null
  className?: string
}) {
  const since = comparison?.tracking_start
  return (
    <span
      className={`text-muted ${className}`}
      title={
        since
          ? `Empezaste en Atlas Financials el ${formatDayMonthYear(since)}; antes de esa fecha no hay con qué comparar.`
          : undefined
      }
    >
      Sin comparativo{since ? ` · empezaste el ${formatDayMonthYear(since)}` : ''}
    </span>
  )
}
