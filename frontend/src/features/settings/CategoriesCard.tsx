/** Categorías de ingreso y gasto (HU-15.a): alta, renombrar, cuenta contable y
 *  desactivar. Nada se borra: una categoría desactivada deja de ofrecerse al
 *  capturar, pero lo ya registrado la conserva y sigue en filtros e historial. */

import { useMemo, useState } from 'react'
import type { FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { SelectInput, TextInput } from '@/components/ui/Field'
import { Segmented } from '@/components/ui/Segmented'
import { Card } from '@/components/ui/Table'
import { useCategories } from '@/lib/hooks'
import { toast } from '@/stores/toastStore'
import type { Category, CategoryAccount } from '@/types/api'

type Kind = 'EXPENSE' | 'INCOME'

const KIND_OPTIONS: { key: Kind; label: string }[] = [
  { key: 'EXPENSE', label: 'Gastos' },
  { key: 'INCOME', label: 'Ingresos' },
]

const EMPTY_FORM = { name: '', account_code: '' }

export function CategoriesCard() {
  const queryClient = useQueryClient()
  const [kind, setKind] = useState<Kind>('EXPENSE')
  const [open, setOpen] = useState(false)
  const [editing, setEditing] = useState<Category | null>(null)
  const [form, setForm] = useState(EMPTY_FORM)
  const [error, setError] = useState<string | null>(null)

  const { data: categories, isLoading } = useCategories(kind, { includeInactive: true })
  const { data: accounts } = useQuery({
    queryKey: ['category-accounts', kind],
    queryFn: async () =>
      (await api.get<CategoryAccount[]>('/categories/accounts', { params: { kind } })).data,
  })

  const accountLabel = useMemo(() => {
    const names = new Map((accounts ?? []).map((account) => [account.code, account.name]))
    return (code: string) => (names.has(code) ? `${code} · ${names.get(code)}` : code)
  }, [accounts])

  const defaultCode = (accounts ?? []).find((account) => account.default)?.code ?? ''
  const noun = kind === 'EXPENSE' ? 'gasto' : 'ingreso'

  function reset() {
    setOpen(false)
    setEditing(null)
    setError(null)
    setForm(EMPTY_FORM)
  }

  function startCreate() {
    setEditing(null)
    setError(null)
    setForm({ name: '', account_code: defaultCode })
    setOpen(true)
  }

  function startEdit(category: Category) {
    setEditing(category)
    setError(null)
    setForm({ name: category.name, account_code: category.account_code })
    setOpen(true)
  }

  function invalidate() {
    // Todas las variantes (activas y completas) de las dos clases.
    void queryClient.invalidateQueries({ queryKey: ['categories'] })
  }

  const save = useMutation({
    mutationFn: async () => {
      if (editing) {
        const payload: Record<string, string> = {}
        if (form.name.trim() !== editing.name) payload.name = form.name
        if (form.account_code && form.account_code !== editing.account_code) payload.account_code = form.account_code
        return (await api.patch<Category>(`/categories/${editing.id}`, payload)).data
      }
      return (
        await api.post<Category>('/categories', {
          name: form.name,
          kind,
          account_code: form.account_code || null,
        })
      ).data
    },
    onSuccess: (saved) => {
      invalidate()
      toast(editing ? `Categoría «${saved.name}» actualizada.` : `Categoría «${saved.name}» creada.`, 'pos')
      reset()
    },
    onError: (err) => setError(errorMessage(err)),
  })

  const toggleActive = useMutation({
    mutationFn: async (category: Category) =>
      (await api.patch<Category>(`/categories/${category.id}`, { active: !category.active })).data,
    onSuccess: (saved) => {
      invalidate()
      toast(
        saved.active
          ? `«${saved.name}» vuelve a ofrecerse al capturar.`
          : `«${saved.name}» desactivada. Lo ya registrado la conserva.`,
        'pos',
      )
    },
    onError: (err) => toast(errorMessage(err), 'neg'),
  })

  function submit(event: FormEvent) {
    event.preventDefault()
    save.mutate()
  }

  const items = categories ?? []
  const accountLocked = Boolean(editing && (editing.in_use || editing.module))

  return (
    <Card className="mt-6 max-w-lg">
      <h2 className="font-display text-lg font-semibold">Categorías</h2>
      <p className="mt-1 text-sm text-muted">
        Cómo clasificas tus ingresos y gastos. Cada categoría se registra en una cuenta de tu contabilidad; desactivar
        una no borra nada: deja de ofrecerse al capturar y lo ya registrado la conserva.
      </p>

      <div className="mt-4">
        <Segmented
          size="sm"
          options={KIND_OPTIONS}
          value={kind}
          onChange={(next) => {
            setKind(next)
            reset()
          }}
        />
      </div>

      {isLoading ? (
        <p className="mt-4 text-sm text-muted">Cargando…</p>
      ) : items.length === 0 && !open ? (
        <div className="mt-4">
          <EmptyState
            title={`Sin categorías de ${noun}`}
            message={`Crea la primera para clasificar tus ${noun === 'gasto' ? 'gastos' : 'ingresos'}.`}
            action={<Button onClick={startCreate}>+ Nueva categoría</Button>}
          />
        </div>
      ) : (
        <ul className="mt-3 divide-y divide-border">
          {items.map((category) => (
            <li key={category.id} className="flex flex-wrap items-center justify-between gap-2 py-2.5">
              <div className="min-w-0">
                <p className={`truncate text-sm font-medium ${category.active ? '' : 'text-muted line-through'}`}>
                  {category.name}
                  {category.module ? (
                    <span className="ml-2 rounded-full border border-border bg-surface-2 px-2 py-0.5 text-[11px] font-normal text-muted no-underline">
                      Automática
                    </span>
                  ) : null}
                  {!category.active ? (
                    <span className="ml-2 text-xs font-normal text-muted">Desactivada</span>
                  ) : null}
                </p>
                <p className="text-xs text-muted">
                  Se registra en <span className="figures">{accountLabel(category.account_code)}</span>
                </p>
              </div>
              {category.module ? (
                <span className="text-xs text-muted">La usa Atlas Financials</span>
              ) : (
                <div className="flex items-center gap-1.5">
                  <Button variant="ghost" className="!px-2 !py-1 text-xs" onClick={() => startEdit(category)}>
                    Editar
                  </Button>
                  <Button
                    variant="ghost"
                    className="!px-2 !py-1 text-xs"
                    disabled={toggleActive.isPending}
                    onClick={() => toggleActive.mutate(category)}
                  >
                    {category.active ? 'Desactivar' : 'Reactivar'}
                  </Button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}

      {open ? (
        <form onSubmit={submit} className="mt-3 space-y-3 border-t border-border pt-4">
          <h3 className="text-sm font-medium">
            {editing ? `Editar «${editing.name}»` : `Nueva categoría de ${noun}`}
          </h3>
          {error ? <p className="text-sm text-neg">{error}</p> : null}
          <TextInput
            label="Nombre"
            required
            maxLength={100}
            placeholder={kind === 'EXPENSE' ? 'Reactivos' : 'Estudios a domicilio'}
            value={form.name}
            onChange={(event) => setForm({ ...form, name: event.target.value })}
          />
          <SelectInput
            label="Cuenta contable"
            options={(accounts ?? []).map((account) => ({
              value: account.code,
              label: `${account.code} · ${account.name}${account.default ? ' (genérica)' : ''}`,
            }))}
            value={form.account_code}
            disabled={accountLocked}
            onChange={(event) => setForm({ ...form, account_code: event.target.value })}
            hint={
              accountLocked
                ? editing?.module
                  ? 'Atlas Financials la usa para registros automáticos; su cuenta no cambia.'
                  : 'Ya tiene operaciones: su cuenta no cambia para no descuadrar lo registrado. Para usar otra cuenta, crea una categoría nueva y desactiva ésta.'
                : editing
                  ? 'Aún no tiene operaciones. La cuenta aplica a todo lo que registres con ella.'
                  : 'Si no sabes cuál, deja la genérica; tu contador puede afinarla mientras no tenga operaciones.'
            }
          />
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={reset}>
              Cancelar
            </Button>
            <Button type="submit" disabled={save.isPending}>
              {editing ? 'Guardar cambios' : 'Crear categoría'}
            </Button>
          </div>
        </form>
      ) : items.length > 0 ? (
        <Button variant="secondary" className="mt-3" onClick={startCreate}>
          + Nueva categoría
        </Button>
      ) : null}
    </Card>
  )
}
