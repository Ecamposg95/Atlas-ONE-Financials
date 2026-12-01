/** De dónde salió una operación (R2·HU-13.b): archivo y fila importados, o quién la capturó.
 *
 *  Una línea discreta bajo el encabezado del detalle. Si no hay rastro, no dice nada.
 */

import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { api } from '@/api/client'
import { formatDate } from '@/lib/format'

export type ProvenanceSourceType = 'expense' | 'income' | 'receivable' | 'payable'

interface OperationProvenance {
  origin: string | null
  source_label: string | null
  batch_id: string | null
  filename: string | null
  row_numbers: number[]
  row_count: number
  imported_at: string | null
  imported_by: string | null
  created_by: string | null
  created_at: string | null
}

const ROWS_LISTED = 5

function rowsLabel(numbers: number[], count: number): string {
  if (count === 0) return ''
  if (count === 1) return `, fila ${numbers[0]}`
  if (count <= ROWS_LISTED && numbers.length === count) {
    return `, filas ${numbers.slice(0, -1).join(', ')} y ${numbers[numbers.length - 1]}`
  }
  return `, ${count} filas (de la ${numbers[0]} a la ${numbers[numbers.length - 1]})`
}

function whenWho(at: string | null, by: string | null): string {
  return `${at ? ` el ${formatDate(at)}` : ''}${by ? ` por ${by}` : ''}`
}

function describe(p: OperationProvenance): string | null {
  if (p.origin === 'import') {
    const file = p.filename ? `«${p.filename}»` : 'un archivo'
    const label = p.source_label ? ` (${p.source_label})` : ''
    return `Importado de ${file}${label}${rowsLabel(p.row_numbers, p.row_count)},${whenWho(p.imported_at, p.imported_by)}.`.replace(',.', '.')
  }
  const who = whenWho(p.created_at, p.created_by)
  switch (p.origin) {
    case 'web':
      return p.created_by ? `Capturado a mano${who}.` : null
    case 'assistant':
      return `Registrado con el asistente${who}.`
    case 'agent':
    case 'approval':
      return `Registrado al autorizar una propuesta${who}.`
    case 'system':
      return `Registrado automáticamente${p.created_at ? ` el ${formatDate(p.created_at)}` : ''}.`
    default:
      return p.created_by ? `Registrado${who}.` : null
  }
}

export function ProvenanceLine({
  sourceType,
  sourceId,
  className = '',
}: {
  sourceType: ProvenanceSourceType
  sourceId: string
  className?: string
}) {
  const { data } = useQuery({
    queryKey: ['imports', 'provenance', sourceType, sourceId],
    queryFn: async () =>
      (
        await api.get<OperationProvenance>('/imports/provenance', {
          params: { source_type: sourceType, source_id: sourceId },
        })
      ).data,
    staleTime: 5 * 60_000,
  })
  if (!data) return null
  const text = describe(data)
  if (!text) return null
  return (
    <p className={`text-xs text-muted ${className}`}>
      {text}
      {data.origin === 'import' && data.batch_id ? (
        <>
          {' '}
          <Link to={`/importar?lote=${data.batch_id}`} className="text-accent hover:underline">
            Ver importación
          </Link>
        </>
      ) : null}
    </p>
  )
}
