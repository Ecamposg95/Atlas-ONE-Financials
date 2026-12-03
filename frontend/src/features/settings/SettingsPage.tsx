import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { SelectInput, TextInput } from '@/components/ui/Field'
import { TAX_RATES } from '@/lib/taxes'
import { Modal } from '@/components/ui/Modal'
import { PageHeader } from '@/components/ui/PageHeader'
import { Card } from '@/components/ui/Table'
import { ApprovalsCard } from '@/features/settings/ApprovalsCard'
import { AssistantCard } from '@/features/settings/AssistantCard'
import { CategoriesCard } from '@/features/settings/CategoriesCard'
import { DimensionsCard } from '@/features/settings/DimensionsCard'
import { FiscalDataCard } from '@/features/settings/FiscalDataCard'
import { HistoryCard } from '@/features/settings/HistoryCard'
import { ImportSettingsCard } from '@/features/settings/ImportSettingsCard'
import { RemindersCard } from '@/features/settings/RemindersCard'
import { TeamCard } from '@/features/settings/TeamCard'
import { NO_PERMISSION, usePermissions } from '@/lib/permissions'
import { useAuthStore } from '@/stores/authStore'
import type { AgentKey, Organization } from '@/types/api'
import { toast } from '@/stores/toastStore'
import { confirmDialog } from '@/stores/dialogStore'

export function SettingsPage() {
  const { organization, user } = useAuthStore()
  const { canAdmin, canAccounting } = usePermissions()
  const [form, setForm] = useState({
    name: organization?.name ?? '',
    default_tax_rate: organization?.default_tax_rate ?? '0.16',
  })
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const saveMutation = useMutation({
    mutationFn: async () => {
      const payload: Record<string, string> = { name: form.name }
      payload.default_tax_rate = form.default_tax_rate
      return (await api.patch<Organization>('/organizations/current', payload)).data
    },
    onSuccess: (updated) => {
      useAuthStore.setState((state) => ({
        organization: updated,
        // También en la lista de empresas: de ahí sale el selector, y cambiar
        // de empresa y volver restauraría los datos viejos.
        organizations: state.organizations.map((company) =>
          company.id === updated.id ? updated : company,
        ),
      }))
      setError(null)
      setMessage(null)
      toast('Datos de la empresa guardados.', 'pos')
    },
    onError: (err) => {
      setMessage(null)
      setError(errorMessage(err))
    },
  })

  return (
    <div>
      <PageHeader title="Configuración" description="Los datos de tu empresa." />
      <Card className="max-w-lg">
        <form
          onSubmit={(event) => {
            event.preventDefault()
            saveMutation.mutate()
          }}
          className="space-y-4"
        >
          {/* Los datos de la empresa sólo los cambia el dueño o un administrador:
              los demás los ven, sin un botón que el servidor rechazaría. */}
          <fieldset disabled={!canAdmin} className="space-y-4">
          <TextInput
            label="Nombre del negocio"
            required
            value={form.name}
            onChange={(event) => setForm({ ...form, name: event.target.value })}
          />
          <SelectInput
            label="Impuesto que se propone al registrar operaciones"
            options={TAX_RATES}
            value={form.default_tax_rate}
            onChange={(event) => setForm({ ...form, default_tax_rate: event.target.value })}
          />
          <div className="text-xs text-muted">
            Moneda: {organization?.currency} · País: {organization?.country} · Usuario: {user?.email}
          </div>
          </fieldset>
          {message ? <p className="text-sm text-pos">{message}</p> : null}
          {error ? <p className="text-sm text-neg">{error}</p> : null}
          {canAdmin ? (
            <Button type="submit" disabled={saveMutation.isPending}>
              Guardar cambios
            </Button>
          ) : (
            <p className="text-xs text-muted">{NO_PERMISSION.admin}</p>
          )}
        </form>
      </Card>

      <FiscalDataCard />
      {canAccounting ? <OpeningCard /> : null}
      {/* Categorías: dueño, administrador y contador (cada una toca una cuenta contable). */}
      {canAccounting ? <CategoriesCard /> : null}
      {/* Catálogos, importación, autorizaciones y llaves: el API los reserva
          al dueño y a los administradores. */}
      {canAdmin ? <DimensionsCard /> : null}
      {canAdmin ? <ImportSettingsCard /> : null}
      {canAdmin ? <ApprovalsCard /> : null}
      {canAdmin ? <RemindersCard /> : null}
      <TeamCard />
      <HistoryCard />
      {canAdmin ? <AgentKeysSection /> : null}
      <AssistantCard />
    </div>
  )
}

function OpeningCard() {
  return (
    <Card className="mt-6 max-w-lg">
      <h2 className="font-display text-lg font-semibold">Apertura</h2>
      <p className="mt-1 text-sm text-muted">
        La fecha de corte y los saldos con los que empezaste en Atlas Financials. Captúralos provisionales y corrígelos
        cuando lleguen los estados de cuenta.
      </p>
      <Link
        to="/configuracion/apertura"
        className="mt-4 inline-flex rounded border border-border px-3.5 py-2 text-sm font-medium hover:bg-surface-2"
      >
        Revisar la apertura
      </Link>
    </Card>
  )
}

function AgentKeysSection() {
  const queryClient = useQueryClient()
  const [form, setForm] = useState({ name: '', scopes: 'READ' })
  const [createdToken, setCreatedToken] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const { data: keys } = useQuery({
    queryKey: ['agent-keys'],
    queryFn: async () => (await api.get<AgentKey[]>('/agent-keys')).data,
  })

  const createMutation = useMutation({
    mutationFn: async () => (await api.post<AgentKey>('/agent-keys', form)).data,
    onSuccess: (created) => {
      void queryClient.invalidateQueries({ queryKey: ['agent-keys'] })
      setCreatedToken(created.token ?? null)
      setForm({ name: '', scopes: 'READ' })
      setError(null)
    },
    onError: (err) => setError(errorMessage(err)),
  })

  const revokeMutation = useMutation({
    mutationFn: async (id: string) => {
      await api.delete(`/agent-keys/${id}`)
    },
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['agent-keys'] }),
    onError: (err) => toast(errorMessage(err), 'neg'),
  })

  return (
    <Card className="mt-6 max-w-lg">
      <h2 className="font-display text-lg font-semibold">Agentes</h2>
      <p className="mt-1 text-sm text-muted">
        Llaves para que agentes de IA lean tus números y propongan operaciones. Los agentes nunca
        registran nada: tú apruebas cada propuesta.
      </p>

      <form
        onSubmit={(event) => {
          event.preventDefault()
          createMutation.mutate()
        }}
        className="mt-4 space-y-3"
      >
        <div className="grid grid-cols-2 gap-3">
          <TextInput
            label="Nombre del agente"
            required
            placeholder="Claude — mi asistente"
            value={form.name}
            onChange={(event) => setForm({ ...form, name: event.target.value })}
          />
          <SelectInput
            label="Permisos"
            options={[
              { value: 'READ', label: 'Solo lectura' },
              { value: 'READ,PROPOSE', label: 'Lectura + proponer' },
            ]}
            value={form.scopes}
            onChange={(event) => setForm({ ...form, scopes: event.target.value })}
          />
        </div>
        {error ? <p className="text-sm text-neg">{error}</p> : null}
        <Button type="submit" disabled={createMutation.isPending}>
          Crear llave
        </Button>
      </form>

      {(keys ?? []).length > 0 ? (
        <ul className="mt-5 divide-y divide-border">
          {(keys ?? []).map((key) => (
            <li key={key.id} className="flex items-center justify-between py-2.5 text-sm">
              <div>
                <span className={key.active ? 'font-medium' : 'font-medium text-muted line-through'}>
                  {key.name}
                </span>
                <span className="figures ml-2 text-xs text-muted">{key.key_prefix}…</span>
                <span className="ml-2 text-xs text-muted">
                  {key.scopes === 'READ' ? 'lectura' : 'lectura + proponer'}
                </span>
              </div>
              {key.active ? (
                <Button
                  variant="ghost"
                  className="!px-2 !py-1 text-xs"
                  onClick={async () => {
                    const ok = await confirmDialog({
                      title: 'Revocar llave',
                      message: `¿Revocar la llave «${key.name}»? El agente perderá acceso.`,
                      confirmLabel: 'Revocar',
                      danger: true,
                    })
                    if (ok) revokeMutation.mutate(key.id)
                  }}
                >
                  Revocar
                </Button>
              ) : (
                <span className="text-xs text-muted">Revocada</span>
              )}
            </li>
          ))}
        </ul>
      ) : null}

      <Modal title="Guarda tu llave" open={createdToken !== null} onClose={() => setCreatedToken(null)}>
        <p className="text-sm text-muted">
          Esta es la única vez que verás la llave completa. Cópiala y guárdala en un lugar seguro.
        </p>
        <div className="figures mt-3 break-all rounded-lg bg-surface-2 p-3 text-sm">{createdToken}</div>
        <div className="mt-4 flex justify-end gap-2">
          <Button
            variant="secondary"
            onClick={() => {
              if (createdToken) void navigator.clipboard.writeText(createdToken)
            }}
          >
            Copiar
          </Button>
          <Button onClick={() => setCreatedToken(null)}>Listo, la guardé</Button>
        </div>
      </Modal>
    </Card>
  )
}
