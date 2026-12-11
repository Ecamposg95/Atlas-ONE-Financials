/** Proyectos: cuál trabajo deja dinero y cuál se lo come.
 *
 *  El margen se mide sobre subtotales, sin IVA: el impuesto no es tuyo, así que
 *  contarlo como ingreso haría ver rentable lo que no lo es.
 */

import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { SelectInput, TextInput } from '@/components/ui/Field'
import { Modal } from '@/components/ui/Modal'
import { Money } from '@/components/ui/Money'
import { PageHeader } from '@/components/ui/PageHeader'
import { Card, Table, TableSkeleton } from '@/components/ui/Table'
import { formatMoney } from '@/lib/format'
import { useContacts } from '@/lib/hooks'
import type { ProjectRevenueFlag, ProjectRow, ProjectsResponse, ProjectUsage } from '@/types/api'
import { usePermissions } from '@/lib/permissions'
import { toast } from '@/stores/toastStore'

const EMPTY_FORM = {
  name: '',
  code: '',
  customer_id: '',
  budget: '',
  start_date: '',
  end_date: '',
  status: 'ACTIVE',
  aliases: '',
  exclude_from_revenue: false,
}

/** Otros nombres con que el proyecto aparece en los archivos que se importan
 *  (R3-06) y si cuenta como ingreso en los reportes (R3-12). */
type ProjectWithAliases = ProjectRow & ProjectRevenueFlag & { aliases?: string[] }

/** "Remo Norte, RN" → ["Remo Norte", "RN"]. */
function splitAliases(text: string): string[] {
  return text
    .split(',')
    .map((alias) => alias.trim())
    .filter(Boolean)
}

function formFrom(project: ProjectRow) {
  return {
    name: project.name,
    code: project.code ?? '',
    customer_id: project.customer_id ?? '',
    budget: project.budget ? String(project.budget) : '',
    start_date: project.start_date ?? '',
    end_date: project.end_date ?? '',
    status: project.status,
    aliases: ((project as ProjectWithAliases).aliases ?? []).join(', '),
    exclude_from_revenue: Boolean((project as ProjectWithAliases).exclude_from_revenue),
  }
}

function usageSentence(usage: ProjectUsage): string {
  const parts = [
    [usage.income, 'ingreso', 'ingresos'],
    [usage.expenses, 'gasto', 'gastos'],
    [usage.receivables, 'cuenta por cobrar', 'cuentas por cobrar'],
    [usage.payables, 'cuenta por pagar', 'cuentas por pagar'],
    [usage.recurring, 'operación recurrente', 'operaciones recurrentes'],
  ]
    .filter(([count]) => Number(count) > 0)
    .map(([count, one, many]) => `${count} ${Number(count) === 1 ? one : many}`)
  return parts.join(', ')
}

export function ProjectsPage() {
  const { canWrite } = usePermissions()
  const queryClient = useQueryClient()
  const [searchParams, setSearchParams] = useSearchParams()
  const [modalOpen, setModalOpen] = useState(searchParams.has('nuevo'))
  const [editing, setEditing] = useState<ProjectRow | null>(null)
  const [deleting, setDeleting] = useState<ProjectRow | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [form, setForm] = useState(EMPTY_FORM)

  const { data: customers } = useContacts('customers')
  const { data, isLoading } = useQuery({
    queryKey: ['projects'],
    queryFn: async () => (await api.get<ProjectsResponse>('/projects')).data,
  })

  const createProject = useMutation({
    mutationFn: async () => {
      const payload: Record<string, unknown> = { name: form.name }
      if (form.code) payload.code = form.code
      if (form.customer_id) payload.customer_id = form.customer_id
      if (form.budget) payload.budget = form.budget
      if (form.start_date) payload.start_date = form.start_date
      if (form.end_date) payload.end_date = form.end_date
      if (form.aliases.trim()) payload.aliases = splitAliases(form.aliases)
      if (form.exclude_from_revenue) payload.exclude_from_revenue = true
      await api.post('/projects', payload)
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['projects'] })
      toast(`Proyecto «${form.name}» creado.`, 'pos')
      closeModal()
    },
    onError: (err) => setError(errorMessage(err)),
  })

  // Sólo viaja lo que cambió; vaciar un dato opcional lo borra (null).
  const updateProject = useMutation({
    mutationFn: async () => {
      if (!editing) return
      const original = formFrom(editing)
      const payload: Record<string, unknown> = {}
      for (const key of Object.keys(form) as (keyof typeof form)[]) {
        const value = form[key]
        const before = original[key]
        const same = key === 'budget' ? Number(value || 0) === Number(before || 0) : value === before
        if (same) continue
        if (typeof value === 'boolean') payload[key] = value
        else payload[key] = key === 'aliases' ? splitAliases(value) : value === '' ? null : value
      }
      if (Object.keys(payload).length > 0) await api.patch(`/projects/${editing.id}`, payload)
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['projects'] })
      void queryClient.invalidateQueries({ queryKey: ['history'] })
      toast(`Proyecto «${form.name}» actualizado.`, 'pos')
      closeModal()
    },
    onError: (err) => setError(errorMessage(err)),
  })

  const usageQuery = useQuery({
    queryKey: ['projects', 'usage', deleting?.id],
    queryFn: async () => (await api.get<ProjectUsage>(`/projects/${deleting!.id}/usage`)).data,
    enabled: deleting !== null,
  })

  const deleteProject = useMutation({
    mutationFn: async () =>
      (await api.delete<{ unassigned: ProjectUsage }>(`/projects/${deleting!.id}`)).data,
    onSuccess: (data) => {
      // Las operaciones cambiaron de proyecto: listas, totales e historial se recalculan.
      for (const key of ['projects', 'expenses', 'income', 'payables', 'receivables', 'history']) {
        void queryClient.invalidateQueries({ queryKey: [key] })
      }
      const count = data.unassigned.total
      toast(
        count === 0
          ? `Proyecto «${deleting?.name}» eliminado.`
          : `Proyecto «${deleting?.name}» eliminado. ${count} ${count === 1 ? 'operación quedó' : 'operaciones quedaron'} sin proyecto.`,
        'pos',
      )
      setDeleting(null)
    },
    onError: (err) => toast(errorMessage(err), 'neg'),
  })

  function openEdit(project: ProjectRow) {
    setEditing(project)
    setForm(formFrom(project))
    setError(null)
  }

  function closeModal() {
    setModalOpen(false)
    setEditing(null)
    setError(null)
    setForm(EMPTY_FORM)
    if (searchParams.has('nuevo')) {
      searchParams.delete('nuevo')
      setSearchParams(searchParams, { replace: true })
    }
  }

  const projects = data?.items ?? []
  const unassigned = data?.unassigned
  const customerName = (id: string | null) =>
    id ? ((customers ?? []).find((c) => c.id === id)?.name ?? '—') : '—'

  return (
    <div>
      <PageHeader
        title="Proyectos"
        description="Qué trabajo deja dinero y cuál se lo come."
        actions={canWrite ? <Button onClick={() => setModalOpen(true)}>+ Nuevo proyecto</Button> : undefined}
      />

      {isLoading ? (
        <TableSkeleton columns={5} />
      ) : projects.length === 0 ? (
        <EmptyState
          title="Sin proyectos todavía"
          message="Marca tus ingresos y gastos con un proyecto para saber cuál te deja dinero. No cambia tu contabilidad: es una etiqueta para entender el negocio."
          action={canWrite ? <Button onClick={() => setModalOpen(true)}>Nuevo proyecto</Button> : undefined}
        />
      ) : (
        <div className="space-y-4">
          <Table
            headers={[
              'Proyecto',
              'Cliente',
              <span key="i" className="block text-right">
                Ingresos
              </span>,
              <span key="c" className="block text-right">
                Costos
              </span>,
              <span key="m" className="block text-right">
                Margen
              </span>,
              <span key="p" className="block text-right">
                %
              </span>,
              '',
            ]}
            secondary={[2, 4]}
          >
            {projects.map((project) => {
              const margin = Number(project.margin)
              return (
                <tr key={project.id} className="hover:bg-surface-2/50">
                  <td className="px-4 py-2.5">
                    <div className="font-medium">
                      {project.name}
                      {project.status === 'CLOSED' ? (
                        <span className="ml-2 text-xs font-normal text-muted">cerrado</span>
                      ) : null}
                      {(project as ProjectWithAliases).exclude_from_revenue ? (
                        <span className="ml-2 text-xs font-normal text-muted">fuera de ingresos</span>
                      ) : null}
                    </div>
                    {project.budget ? (
                      <div className="text-xs text-muted">
                        {formatMoney(project.budget)} acordados
                        {project.budget_used_pct !== null
                          ? ` · ${project.budget_used_pct}% facturado`
                          : ''}
                      </div>
                    ) : null}
                  </td>
                  <td className="px-4 py-2.5 text-muted">{customerName(project.customer_id)}</td>
                  <td className="figures px-4 py-2.5 text-right">
                    {formatMoney(project.revenue)}
                  </td>
                  <td className="figures px-4 py-2.5 text-right text-muted">
                    {formatMoney(project.cost)}
                  </td>
                  <td className="px-4 py-2.5 text-right">
                    <Money value={project.margin} tone={margin < 0 ? 'neg' : 'pos'} />
                  </td>
                  <td
                    className={`figures px-4 py-2.5 text-right ${margin < 0 ? 'text-neg' : 'text-muted'}`}
                  >
                    {project.margin_pct}%
                  </td>
                  <td className="px-4 py-2.5 text-right">
                    {canWrite ? (
                      <div className="flex justify-end gap-1.5">
                        <Button
                          variant="ghost"
                          className="px-2! py-1! text-xs"
                          onClick={() => openEdit(project)}
                        >
                          Editar
                        </Button>
                        <Button
                          variant="ghost"
                          className="px-2! py-1! text-xs"
                          onClick={() => setDeleting(project)}
                        >
                          Eliminar
                        </Button>
                      </div>
                    ) : null}
                  </td>
                </tr>
              )
            })}
          </Table>

          {unassigned && Number(unassigned.revenue) + Number(unassigned.cost) > 0 ? (
            <Card>
              <p className="text-xs uppercase tracking-wider text-muted">Sin proyecto asignado</p>
              <div className="mt-2 flex flex-wrap gap-x-8 gap-y-2 text-sm">
                <span>
                  Ingresos <span className="figures">{formatMoney(unassigned.revenue)}</span>
                </span>
                <span>
                  Costos <span className="figures">{formatMoney(unassigned.cost)}</span>
                </span>
                <span>
                  Margen <span className="figures">{formatMoney(unassigned.margin)}</span>
                </span>
              </div>
              <p className="mt-2 text-xs text-muted">
                Esta parte del negocio todavía no se mide por proyecto.
              </p>
            </Card>
          ) : null}
        </div>
      )}

      <Modal
        title={editing ? `Editar proyecto · ${editing.name}` : 'Nuevo proyecto'}
        open={modalOpen || editing !== null}
        onClose={closeModal}
      >
        <form
          onSubmit={(event) => {
            event.preventDefault()
            if (editing) updateProject.mutate()
            else createProject.mutate()
          }}
          className="space-y-3"
        >
          {error ? <p className="text-sm text-neg">{error}</p> : null}
          <TextInput
            label="Nombre del proyecto"
            placeholder="ERP fase 2 — Grupo Industrial"
            value={form.name}
            onChange={(event) => setForm({ ...form, name: event.target.value })}
            required
          />
          <div className="grid gap-3 sm:grid-cols-2">
            <TextInput
              label="Clave (opcional)"
              placeholder="P-2026-014"
              value={form.code}
              onChange={(event) => setForm({ ...form, code: event.target.value })}
            />
            <TextInput
              label="Monto acordado (opcional)"
              type="number"
              step="0.01"
              value={form.budget}
              onChange={(event) => setForm({ ...form, budget: event.target.value })}
              hint="Es el presupuesto del proyecto: contra él se mide lo facturado."
            />
          </div>
          <SelectInput
            label="Cliente (opcional)"
            value={form.customer_id}
            onChange={(event) => setForm({ ...form, customer_id: event.target.value })}
            options={[
              { value: '', label: 'Sin cliente' },
              ...(customers ?? []).map((c) => ({ value: c.id, label: c.name })),
            ]}
          />
          <div className="grid gap-3 sm:grid-cols-2">
            <TextInput
              label="Empieza (opcional)"
              type="date"
              value={form.start_date}
              onChange={(event) => setForm({ ...form, start_date: event.target.value })}
            />
            <TextInput
              label="Termina (opcional)"
              type="date"
              value={form.end_date}
              onChange={(event) => setForm({ ...form, end_date: event.target.value })}
            />
          </div>
          <TextInput
            label="Otros nombres (separados por coma)"
            hint="Como aparece en tus archivos, por ejemplo Remo Norte. Al importar se reconoce por cualquiera de ellos."
            value={form.aliases}
            onChange={(event) => setForm({ ...form, aliases: event.target.value })}
          />
          <label className="flex cursor-pointer items-start gap-2 text-sm">
            <input
              type="checkbox"
              className="mt-0.5 accent-accent"
              checked={form.exclude_from_revenue}
              onChange={(event) => setForm({ ...form, exclude_from_revenue: event.target.checked })}
            />
            <span>
              No cuenta como ingreso
              <span className="block text-xs text-muted">
                Para dinero de paso, como depósitos de nómina. Sus cobros no suman a las ventas del
                estado de resultados ni de Inicio; la balanza sigue mostrando todo.
              </span>
            </span>
          </label>
          {editing ? (
            <SelectInput
              label="Estado"
              value={form.status}
              onChange={(event) => setForm({ ...form, status: event.target.value })}
              options={[
                { value: 'ACTIVE', label: 'Activo' },
                { value: 'CLOSED', label: 'Cerrado' },
              ]}
              hint="Un proyecto cerrado ya no aparece al registrar operaciones nuevas."
            />
          ) : null}
          <div className="flex justify-end gap-2 pt-1">
            <Button variant="ghost" onClick={closeModal}>
              Cancelar
            </Button>
            {editing ? (
              <Button type="submit" disabled={updateProject.isPending}>
                {updateProject.isPending ? 'Guardando…' : 'Guardar cambios'}
              </Button>
            ) : (
              <Button type="submit" disabled={createProject.isPending}>
                Crear proyecto
              </Button>
            )}
          </div>
        </form>
      </Modal>

      <Modal
        title={`¿Eliminar «${deleting?.name ?? ''}»?`}
        open={deleting !== null}
        onClose={() => setDeleting(null)}
      >
        <div className="space-y-3 text-sm">
          {usageQuery.isLoading || !usageQuery.data ? (
            <div className="h-10 animate-pulse rounded bg-surface-2" />
          ) : usageQuery.data.total === 0 ? (
            <p>Ninguna operación lleva este proyecto. Se elimina sin tocar nada más.</p>
          ) : (
            <p>
              <span className="font-medium">
                {usageQuery.data.total}{' '}
                {usageQuery.data.total === 1 ? 'operación quedará' : 'operaciones quedarán'} sin
                proyecto
              </span>{' '}
              ({usageSentence(usageQuery.data)}). No se borran ni cambian sus montos ni su
              contabilidad: sólo pierden la etiqueta.
            </p>
          )}
          <p className="text-muted">
            El proyecto deja de aparecer en la lista y en los formularios. La eliminación queda en la
            bitácora.
          </p>
          <div className="flex justify-end gap-2 pt-1">
            <Button variant="ghost" onClick={() => setDeleting(null)}>
              Cancelar
            </Button>
            <Button
              variant="danger"
              disabled={deleteProject.isPending || !usageQuery.data}
              onClick={() => deleteProject.mutate()}
            >
              {deleteProject.isPending ? 'Eliminando…' : 'Eliminar proyecto'}
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  )
}
