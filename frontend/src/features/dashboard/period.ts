/** HU-10.a · Periodo del resumen de Inicio, persistido en la URL.
 *  `?periodo=mes|mes-pasado|trimestre|anio|rango` (+ `desde`/`hasta` con rango).
 *  Sin `periodo`, el mes en curso de la empresa: el backend resuelve los atajos
 *  con su fecha, no con la del navegador. */

import type { DashboardPeriodPreset } from '@/types/api'

export type PeriodKey = 'mes' | 'mes-pasado' | 'trimestre' | 'anio' | 'rango'

export const PERIOD_OPTIONS: { key: PeriodKey; label: string }[] = [
  { key: 'mes', label: 'Este mes' },
  { key: 'mes-pasado', label: 'Mes pasado' },
  { key: 'trimestre', label: 'Trimestre' },
  { key: 'anio', label: 'Año' },
  { key: 'rango', label: 'Rango' },
]

const TO_PRESET: Record<Exclude<PeriodKey, 'rango'>, Exclude<DashboardPeriodPreset, 'custom'>> = {
  mes: 'this_month',
  'mes-pasado': 'last_month',
  trimestre: 'quarter',
  anio: 'year',
}

const ISO = /^\d{4}-\d{2}-\d{2}$/

export interface PeriodSelection {
  key: PeriodKey
  desde: string
  hasta: string
}

export function readPeriod(params: URLSearchParams): PeriodSelection {
  const raw = params.get('periodo') as PeriodKey | null
  const key = raw && PERIOD_OPTIONS.some((option) => option.key === raw) ? raw : 'mes'
  return { key, desde: params.get('desde') ?? '', hasta: params.get('hasta') ?? '' }
}

/** El mismo tope que valida el backend (un año, bisiesto incluido). */
export const MAX_PERIOD_DAYS = 366

/** Qué le falta a un rango para pedirse; null si está bien (el backend vuelve a validar). */
export function rangeProblem(selection: PeriodSelection): string | null {
  if (selection.key !== 'rango') return null
  if (!ISO.test(selection.desde) || !ISO.test(selection.hasta)) return 'Elige la fecha inicial y la final.'
  if (selection.desde > selection.hasta) return 'La fecha inicial va antes que la final.'
  const days = Math.round((parse(selection.hasta).getTime() - parse(selection.desde).getTime()) / 86_400_000) + 1
  if (days > MAX_PERIOD_DAYS) return `El rango máximo es de ${MAX_PERIOD_DAYS} días.`
  return null
}

/** Parámetros para la API. Un rango incompleto o inválido no se pide: devuelve null. */
export function periodParams(selection: PeriodSelection): Record<string, string> | null {
  if (selection.key === 'rango') {
    if (rangeProblem(selection)) return null
    return { start: selection.desde, end: selection.hasta }
  }
  // El mes en curso es el valor por defecto: no se manda, igual que antes.
  return selection.key === 'mes' ? {} : { period: TO_PRESET[selection.key] }
}

function parse(iso: string): Date {
  const [year, month, day] = iso.split('-').map(Number)
  return new Date(year, month - 1, day)
}

/** "1 – 30 nov 2026", "1 oct – 30 nov 2026", "1 dic 2025 – 15 ene 2026". */
export function rangeLabel(start: string, end: string): string {
  const a = parse(start)
  const b = parse(end)
  const day = (d: Date) => d.getDate()
  const month = (d: Date) => d.toLocaleDateString('es-MX', { month: 'short' }).replace('.', '')
  if (start === end) return `${day(a)} ${month(a)} ${a.getFullYear()}`
  if (a.getFullYear() !== b.getFullYear()) {
    return `${day(a)} ${month(a)} ${a.getFullYear()} – ${day(b)} ${month(b)} ${b.getFullYear()}`
  }
  if (a.getMonth() !== b.getMonth()) return `${day(a)} ${month(a)} – ${day(b)} ${month(b)} ${b.getFullYear()}`
  return `${day(a)} – ${day(b)} ${month(b)} ${b.getFullYear()}`
}
