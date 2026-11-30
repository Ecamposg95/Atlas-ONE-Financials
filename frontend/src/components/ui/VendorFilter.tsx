/** Filtro de proveedores de Gastos y Por pagar (R2·HU-08): varios a la vez y
 *  por grupo ("Laboratorios de referencia").
 *
 *  En la URL viaja como `?proveedor=<id>&proveedor=<id>&grupo=<nombre>`: así la
 *  vista de grupos enlaza a la lista ya filtrada. Al API, como `vendor_id`
 *  repetido y `vendor_group`. */

import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api } from '@/api/client'
import { FilterChip } from '@/components/ui/TableTools'
import { useDismiss } from '@/lib/hooks'
import type { VendorGroup } from '@/types/api'

export interface VendorFilterValues {
  vendor_ids: string[]
  vendor_group: string
}

export const EMPTY_VENDOR_FILTER: VendorFilterValues = { vendor_ids: [], vendor_group: '' }

export function vendorFilterFromUrl(params: URLSearchParams): VendorFilterValues {
  return { vendor_ids: params.getAll('proveedor').filter(Boolean), vendor_group: params.get('grupo') ?? '' }
}

export function vendorFilterParams(value: VendorFilterValues): Record<string, string | string[]> {
  return {
    ...(value.vendor_ids.length > 0 ? { vendor_id: value.vendor_ids } : {}),
    ...(value.vendor_group ? { vendor_group: value.vendor_group } : {}),
  }
}

export function countVendorFilter(value: VendorFilterValues): number {
  return Number(value.vendor_ids.length > 0) + Number(Boolean(value.vendor_group))
}

export function useVendorGroups() {
  return useQuery({
    queryKey: ['vendors', 'groups'],
    queryFn: async () => (await api.get<VendorGroup[]>('/vendor-groups')).data,
  })
}

interface Option {
  id: string
  name: string
}

const selectClass = 'rounded-lg border border-border bg-surface px-2 py-1.5 text-sm'

/** Botón "Proveedores" que abre una lista con casillas y búsqueda, más el
 *  selector de grupo si la empresa ya tiene grupos. */
export function VendorFilterSelect({
  value,
  onChange,
  vendors,
}: {
  value: VendorFilterValues
  onChange: (next: Partial<VendorFilterValues>) => void
  vendors?: Option[]
}) {
  const [open, setOpen] = useState(false)
  const [search, setSearch] = useState('')
  const ref = useDismiss(() => setOpen(false))
  const { data: groups } = useVendorGroups()
  const selected = new Set(value.vendor_ids)
  const visible = useMemo(() => {
    const needle = search.trim().toLowerCase()
    return (vendors ?? []).filter((vendor) => !needle || vendor.name.toLowerCase().includes(needle))
  }, [vendors, search])

  function toggle(id: string) {
    const next = selected.has(id) ? value.vendor_ids.filter((item) => item !== id) : [...value.vendor_ids, id]
    onChange({ vendor_ids: next })
  }

  const count = value.vendor_ids.length
  return (
    <>
      {(vendors ?? []).length > 0 ? (
        <div ref={ref} className="relative">
          <button
            type="button"
            onClick={() => setOpen(!open)}
            aria-expanded={open}
            aria-haspopup="listbox"
            className={selectClass}
          >
            {count === 0 ? 'Todos los proveedores' : count === 1 ? '1 proveedor' : `${count} proveedores`} ▾
          </button>
          {open ? (
            <div className="absolute left-0 z-20 mt-1 w-72 rounded-xl border border-border bg-surface p-2 shadow-float">
              <input
                type="search"
                autoFocus
                aria-label="Buscar proveedor"
                placeholder="Buscar proveedor…"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                className="mb-2 w-full rounded-lg border border-border bg-surface px-2 py-1.5 text-sm"
              />
              <ul role="listbox" aria-multiselectable="true" className="max-h-64 overflow-y-auto">
                {visible.map((vendor) => (
                  <li key={vendor.id}>
                    <label className="flex cursor-pointer items-center gap-2 rounded px-1.5 py-1 text-sm hover:bg-surface-2">
                      <input
                        type="checkbox"
                        checked={selected.has(vendor.id)}
                        onChange={() => toggle(vendor.id)}
                        className="h-4 w-4 accent-[hsl(var(--accent))]"
                      />
                      {vendor.name}
                    </label>
                  </li>
                ))}
                {visible.length === 0 ? (
                  <li className="px-1.5 py-1 text-sm text-muted">Ningún proveedor coincide.</li>
                ) : null}
              </ul>
              {count > 0 ? (
                <button
                  type="button"
                  onClick={() => onChange({ vendor_ids: [] })}
                  className="mt-2 text-xs text-muted underline hover:text-ink"
                >
                  {count === 1 ? 'Quitar el elegido' : `Quitar los ${count} elegidos`}
                </button>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}
      {(groups ?? []).length > 0 || value.vendor_group ? (
        <select
          aria-label="Grupo de proveedores"
          value={value.vendor_group}
          onChange={(event) => onChange({ vendor_group: event.target.value })}
          className={selectClass}
        >
          <option value="">Cualquier grupo</option>
          {value.vendor_group && !(groups ?? []).some((group) => group.name === value.vendor_group) ? (
            <option value={value.vendor_group}>{value.vendor_group}</option>
          ) : null}
          {(groups ?? []).map((group) => (
            <option key={group.name} value={group.name}>
              {group.name}
            </option>
          ))}
        </select>
      ) : null}
    </>
  )
}

/** Chips de lo aplicado: un chip por proveedor (se quitan de uno en uno) y el grupo. */
export function VendorFilterChips({
  value,
  onChange,
  vendors,
}: {
  value: VendorFilterValues
  onChange: (next: Partial<VendorFilterValues>) => void
  vendors?: Option[]
}) {
  const nameOf = (id: string) => vendors?.find((vendor) => vendor.id === id)?.name ?? '…'
  return (
    <>
      {value.vendor_ids.map((id) => (
        <FilterChip
          key={id}
          label={nameOf(id)}
          onRemove={() => onChange({ vendor_ids: value.vendor_ids.filter((item) => item !== id) })}
        />
      ))}
      {value.vendor_group ? (
        <FilterChip label={`Grupo: ${value.vendor_group}`} onRemove={() => onChange({ vendor_group: '' })} />
      ) : null}
    </>
  )
}
