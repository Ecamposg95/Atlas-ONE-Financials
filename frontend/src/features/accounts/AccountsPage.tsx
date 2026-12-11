import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { SelectInput, TextInput } from '@/components/ui/Field'
import { Modal } from '@/components/ui/Modal'
import { Money } from '@/components/ui/Money'
import { PageHeader } from '@/components/ui/PageHeader'
import { Card } from '@/components/ui/Table'
import { EquityRegularizationModal } from '@/features/accounts/EquityRegularizationModal'
import { ProcessorSettingsModal } from '@/features/accounts/ProcessorSettingsModal'
import { SettlementsModal } from '@/features/accounts/SettlementsModal'
import { formatMoney, today } from '@/lib/format'
import { useAccounts, useDimensions } from '@/lib/hooks'
import type { FinancialAccount } from '@/types/api'
import { usePermissions } from '@/lib/permissions'
import { confirmDialog } from '@/stores/dialogStore'
import { toast } from '@/stores/toastStore'

const TYPE_LABELS: Record<string, string> = {
  CASH: 'Efectivo',
  BANK: 'Banco',
  CREDIT_CARD: 'Tarjeta de crédito',
  PROCESSOR: 'Procesador de pagos (NetPay, Mercado Pago)',
  OTHER: 'Otra',
}

/** L3-4 · Sólo efectivo, bancos y otras pueden ser cuenta de control. */
const CONTROL_CAPABLE = new Set(['CASH', 'BANK', 'OTHER'])

/** 0.0350 → "3.5": la tasa se enseña en porcentaje, sin ceros de relleno. */
function formatRate(rate: string): string {
  return String(Number((Number(rate) * 100).toFixed(2)))
}

export function AccountsPage() {
  const { canWrite, canAccounting } = usePermissions()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  const [modalOpen, setModalOpen] = useState(searchParams.has('nueva'))
  const [form, setForm] = useState({
    name: '',
    type: 'BANK',
    opening_balance: '',
    institution: '',
    credit_limit: '',
    business_unit_id: '',
    fee_rate: '',
    settlement_days: '',
    settlement_account_id: '',
    control: false,
  })
  const [error, setError] = useState<string | null>(null)
  // El procesador cuyas liquidaciones se están viendo o registrando.
  const [settling, setSettling] = useState<FinancialAccount | null>(null)
  // El procesador cuya comisión, depósito y cierre al corte se están configurando.
  const [configuring, setConfiguring] = useState<FinancialAccount | null>(null)
  // L4-5: la cuenta que se regulariza contra patrimonio.
  const [regularizing, setRegularizing] = useState<FinancialAccount | null>(null)
  const [payError, setPayError] = useState<string | null>(null)
  // La tarjeta que se está pagando, con el formulario del traspaso.
  const [payingCard, setPayingCard] = useState<{ id: string; name: string } | null>(null)
  const [payForm, setPayForm] = useState({ from_account_id: '', amount: '', date: today() })
  const { data: accounts, isLoading } = useAccounts()
  const { activeUnits, hasUnits } = useDimensions()

  const payCardMutation = useMutation({
    mutationFn: async () => {
      // Pagar la tarjeta ES un traspaso banco→tarjeta: baja la deuda sin
      // duplicar el gasto, que ya se reconoció al comprar.
      await api.post('/transactions/transfer', {
        from_account_id: payForm.from_account_id,
        to_account_id: payingCard!.id,
        amount: payForm.amount,
        date: payForm.date,
      })
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['accounts'] })
      void queryClient.invalidateQueries({ queryKey: ['dashboard'] })
      void queryClient.invalidateQueries({ queryKey: ['transactions'] })
      toast(`Pago a ${payingCard?.name ?? 'la tarjeta'} registrado.`, 'pos')
      setPayingCard(null)
      setPayError(null)
    },
    onError: (err) => setPayError(errorMessage(err)),
  })

  const createMutation = useMutation({
    mutationFn: async () => {
      const payload: Record<string, unknown> = { name: form.name, type: form.type }
      if (form.opening_balance) payload.opening_balance = form.opening_balance
      if (form.institution) payload.institution = form.institution
      if (form.type === 'CREDIT_CARD' && form.credit_limit) payload.credit_limit = form.credit_limit
      if (form.business_unit_id) payload.business_unit_id = form.business_unit_id
      if (form.control && CONTROL_CAPABLE.has(form.type)) payload.counts_as_available = false
      if (form.type === 'PROCESSOR') {
        // La tasa se captura en porcentaje (3.5) y viaja como fracción (0.035).
        if (form.fee_rate) payload.fee_rate = (Number(form.fee_rate) / 100).toFixed(4)
        if (form.settlement_days) payload.settlement_days = Number(form.settlement_days)
        if (form.settlement_account_id) payload.settlement_account_id = form.settlement_account_id
      }
      await api.post('/accounts', payload)
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['accounts'] })
      void queryClient.invalidateQueries({ queryKey: ['dashboard'] })
      void queryClient.invalidateQueries({ queryKey: ['business-units'] })
      toast(`Cuenta «${form.name}» creada.`, 'pos')
      closeModal()
    },
    onError: (err) => setError(errorMessage(err)),
  })

  function closeModal() {
    setModalOpen(false)
    setForm({
      name: '',
      type: 'BANK',
      opening_balance: '',
      institution: '',
      credit_limit: '',
      business_unit_id: '',
      fee_rate: '',
      settlement_days: '',
      settlement_account_id: '',
      control: false,
    })
    setError(null)
    if (searchParams.has('nueva')) {
      searchParams.delete('nueva')
      setSearchParams(searchParams, { replace: true })
    }
  }

  // L3-4: marca o desmarca una cuenta de control.
  const controlMutation = useMutation({
    mutationFn: async ({ id, control }: { id: string; control: boolean }) => {
      await api.patch(`/accounts/${id}`, { counts_as_available: !control })
    },
    onSuccess: (_data, { control }) => {
      void queryClient.invalidateQueries({ queryKey: ['accounts'] })
      void queryClient.invalidateQueries({ queryKey: ['dashboard'] })
      toast(control ? 'La cuenta salió del Disponible.' : 'La cuenta vuelve a contar en el Disponible.', 'pos')
    },
    onError: (err) => toast(errorMessage(err), 'neg'),
  })

  async function toggleControl(account: FinancialAccount) {
    const control = account.counts_as_available !== false
    const ok = await confirmDialog({
      title: control ? `¿«${account.name}» es cuenta de control?` : `¿«${account.name}» vuelve al Disponible?`,
      message: control
        ? 'Una cuenta de control (puente o por identificar) sigue en la balanza y el balance, pero su saldo deja de sumarse al Disponible. Se muestra aparte.'
        : 'Su saldo se vuelve a sumar al Disponible en Inicio, en Cuentas y en la proyección.',
      confirmLabel: control ? 'Marcar como cuenta de control' : 'Contar en el Disponible',
    })
    if (ok) controlMutation.mutate({ id: account.id, control })
  }

  // Punto 1 de La Fe (ola 4): archivar oculta la cuenta, sin tocar sus
  // movimientos ni los reportes. Sólo con saldo en cero.
  const archiveMutation = useMutation({
    mutationFn: async ({ id, active }: { id: string; active: boolean }) => {
      await api.patch(`/accounts/${id}`, { active })
    },
    onSuccess: (_data, { active }) => {
      void queryClient.invalidateQueries({ queryKey: ['accounts'] })
      void queryClient.invalidateQueries({ queryKey: ['dashboard'] })
      toast(active ? 'La cuenta está activa de nuevo.' : 'Cuenta archivada. Sus movimientos se conservan.', 'pos')
    },
    onError: (err) => toast(errorMessage(err), 'neg'),
  })

  async function archive(account: FinancialAccount) {
    if (Number(account.current_balance) !== 0) {
      toast(
        `«${account.name}» tiene saldo de ${formatMoney(account.current_balance)}. Déjala en $0.00 con un traspaso o un ajuste para archivarla.`,
        'neg',
      )
      return
    }
    const ok = await confirmDialog({
      title: `¿Archivar «${account.name}»?`,
      message:
        'Deja de aparecer en Cuentas y en los selectores de captura, y ya no recibe movimientos. Sus movimientos se conservan y los reportes siguen igual. La puedes reactivar cuando quieras desde «Archivadas».',
      confirmLabel: 'Archivar',
    })
    if (ok) archiveMutation.mutate({ id: account.id, active: false })
  }

  const archivadas = (accounts ?? []).filter((account) => !account.active)
  const activos = (accounts ?? []).filter((account) => account.active && account.available)
  // Activo en los libros, no dinero gastable: va aparte y no suma al Disponible.
  const control = (accounts ?? []).filter(
    (account) => account.active && CONTROL_CAPABLE.has(account.type) && account.counts_as_available === false,
  )
  const totalControl = control.reduce((sum, account) => sum + Number(account.current_balance), 0)
  const procesadores = (accounts ?? []).filter((account) => account.active && account.type === 'PROCESSOR')
  const pasivos = (accounts ?? []).filter((account) => account.active && account.is_liability)
  const bancos = activos.filter((account) => account.type === 'BANK')
  // Nunca sumar una tarjeta al disponible: su saldo es deuda, no dinero. Ni un
  // procesador: ese dinero es tuyo, pero todavía no está en el banco.
  const total = activos.reduce((sum, account) => sum + Number(account.current_balance), 0)
  const enTransito = procesadores.reduce((sum, account) => sum + Number(account.current_balance), 0)
  const deuda = pasivos.reduce((sum, account) => sum + Number(account.current_balance), 0)

  return (
    <div>
      <PageHeader
        title="Cuentas de dinero"
        description="Dónde vive tu dinero: caja, bancos y tarjetas."
        actions={canWrite ? <Button onClick={() => setModalOpen(true)}>+ Nueva cuenta</Button> : undefined}
      />

      {isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3" aria-busy="true" aria-label="Cargando">
          {[0, 1, 2].map((card) => (
            <div key={card} className="h-36 animate-pulse rounded-panel bg-surface-2" />
          ))}
        </div>
      ) : (accounts ?? []).length === 0 ? (
        <EmptyState
          title="Sin cuentas todavía"
          message="Agrega tu caja o tu cuenta de banco para empezar a registrar movimientos."
          action={canWrite ? <Button onClick={() => setModalOpen(true)}>Agregar cuenta</Button> : undefined}
        />
      ) : (
        <>
          <div className="mb-4 grid gap-4 sm:grid-cols-2">
            <Card className="flex items-center justify-between">
              <span className="text-sm text-muted">Disponible</span>
              <Money value={total} size="lg" />
            </Card>
            {procesadores.length > 0 ? (
              <Card className="flex items-center justify-between">
                <span className="text-sm text-muted">Por recibir de procesadores</span>
                <Money value={enTransito} size="lg" tone="muted" />
              </Card>
            ) : null}
            {control.length > 0 ? (
              <Card className="flex items-center justify-between">
                <span className="text-sm text-muted">
                  Cuentas de control
                  <span className="block text-xs">Fuera del Disponible</span>
                </span>
                <Money value={totalControl} size="lg" tone={totalControl < 0 ? 'neg' : 'muted'} />
              </Card>
            ) : null}
            {pasivos.length > 0 ? (
              <Card className="flex items-center justify-between">
                <span className="text-sm text-muted">Deuda en tarjetas</span>
                <Money value={deuda} size="lg" tone={deuda > 0 ? 'neg' : 'ink'} />
              </Card>
            ) : null}
          </div>

          {[
            { title: 'Dónde está tu dinero', items: activos, liability: false },
            { title: 'En tránsito: cobrado con tarjeta, aún no depositado', items: procesadores, liability: false },
            { title: 'Lo que debes', items: pasivos, liability: true },
            { title: 'Cuentas de control: en los libros, fuera del Disponible', items: control, liability: false },
          ]
            .filter((group) => group.items.length > 0)
            .map((group) => (
              <div key={group.title} className="mb-6">
                <h2 className="mb-2 text-[10px] font-semibold uppercase tracking-[0.14em] text-muted">
                  {group.title}
                </h2>
                <div className="grid gap-4 sm:grid-cols-2">
                  {group.items.map((account) => {
                    // Un activo en negativo es sobregiro: se dice, no se esconde.
                    const overdrawn = !group.liability && Number(account.current_balance) < 0
                    return (
                    <Card
                      key={account.id}
                      className={`cursor-pointer transition-colors hover:border-accent/40 ${overdrawn ? 'border-neg/50!' : ''}`}
                      onClick={() => navigate(`/movimientos?cuenta=${account.id}`)}
                    >
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <span className="truncate font-medium">{account.name}</span>
                            {overdrawn ? (
                              <span className="rounded-full bg-neg/10 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-neg">
                                Sobregirada
                              </span>
                            ) : null}
                          </div>
                          <div className="mt-0.5 text-xs text-muted">
                            {TYPE_LABELS[account.type] ?? account.type}
                            {account.institution ? ` · ${account.institution}` : ''}
                            {account.last_four ? ` ····${account.last_four}` : ''}
                            {account.business_unit_name ? ` · ${account.business_unit_name}` : ''}
                          </div>
                          {account.available_credit !== null ? (
                            <div className="mt-1.5 text-xs text-muted">
                              Disponible del límite{' '}
                              <span className="figures text-ink">
                                {formatMoney(account.available_credit)}
                              </span>
                            </div>
                          ) : null}
                          {account.type === 'PROCESSOR' ? (
                            <div className="mt-1.5 text-xs text-muted">
                              {account.fee_rate
                                ? `Comisión ${formatRate(account.fee_rate)} %`
                                : 'Sin comisión pactada'}
                              {account.settlement_days !== null ? ` · liquida en ${account.settlement_days} días` : ''}
                            </div>
                          ) : null}
                        </div>
                        <div className="text-right">
                          <Money
                            value={account.current_balance}
                            size="lg"
                            tone={
                              overdrawn || (group.liability && Number(account.current_balance) > 0)
                                ? 'neg'
                                : 'ink'
                            }
                          />
                          {group.liability ? (
                            <div className="text-[10px] uppercase tracking-wide text-muted">debes</div>
                          ) : null}
                        </div>
                      </div>
                      <div className="mt-3 flex items-center justify-between border-t border-border pt-2.5">
                        <span className="flex items-center gap-3 text-xs text-muted">
                          Ver movimientos →
                          {canAccounting && CONTROL_CAPABLE.has(account.type) ? (
                            <button
                              type="button"
                              className="text-xs text-muted underline-offset-2 hover:text-ink hover:underline"
                              disabled={controlMutation.isPending}
                              onClick={(event) => {
                                event.stopPropagation()
                                void toggleControl(account)
                              }}
                            >
                              {account.counts_as_available === false ? 'Contar en el Disponible' : 'Es cuenta de control'}
                            </button>
                          ) : null}
                          {canAccounting &&
                          CONTROL_CAPABLE.has(account.type) &&
                          Number(account.current_balance) !== 0 ? (
                            <button
                              type="button"
                              className="text-xs text-muted underline-offset-2 hover:text-ink hover:underline"
                              onClick={(event) => {
                                event.stopPropagation()
                                setRegularizing(account)
                              }}
                            >
                              Regularizar contra patrimonio
                            </button>
                          ) : null}
                          {canWrite ? (
                            <button
                              type="button"
                              className="text-xs text-muted underline-offset-2 hover:text-ink hover:underline"
                              disabled={archiveMutation.isPending}
                              onClick={(event) => {
                                event.stopPropagation()
                                void archive(account)
                              }}
                            >
                              Archivar
                            </button>
                          ) : null}
                        </span>
                        {account.type === 'PROCESSOR' ? (
                          <div className="flex items-center gap-2">
                            {canWrite || canAccounting ? (
                              <Button
                                variant="ghost"
                                className="px-2.5! py-1! text-xs"
                                onClick={(event) => {
                                  event.stopPropagation()
                                  setConfiguring(account)
                                }}
                              >
                                Configurar
                              </Button>
                            ) : null}
                            <Button
                              variant="secondary"
                              className="px-2.5! py-1! text-xs"
                              onClick={(event) => {
                                event.stopPropagation()
                                setSettling(account)
                              }}
                            >
                              Registrar liquidación
                            </Button>
                          </div>
                        ) : null}
                        {canWrite && group.liability && Number(account.current_balance) > 0 ? (
                          <Button
                            variant="secondary"
                            className="px-2.5! py-1! text-xs"
                            onClick={(event) => {
                              event.stopPropagation()
                              setPayingCard({ id: account.id, name: account.name })
                              setPayForm({
                                from_account_id: '',
                                // Precargado con la deuda actual: liquidar es lo común.
                                amount: String(account.current_balance),
                                date: today(),
                              })
                            }}
                          >
                            Pagar la tarjeta
                          </Button>
                        ) : null}
                      </div>
                    </Card>
                    )
                  })}
                </div>
              </div>
            ))}

          {archivadas.length > 0 ? (
            <details className="mb-6">
              <summary className="mb-2 cursor-pointer text-[10px] font-semibold uppercase tracking-[0.14em] text-muted">
                Archivadas ({archivadas.length})
              </summary>
              <div className="grid gap-4 sm:grid-cols-2">
                {archivadas.map((account) => (
                  <Card
                    key={account.id}
                    className="cursor-pointer transition-colors hover:border-accent/40"
                    onClick={() => navigate(`/movimientos?cuenta=${account.id}`)}
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0">
                        <span className="truncate font-medium text-muted">{account.name}</span>
                        <div className="mt-0.5 text-xs text-muted">
                          {TYPE_LABELS[account.type] ?? account.type}
                          {account.institution ? ` · ${account.institution}` : ''}
                          {' · archivada'}
                        </div>
                      </div>
                      <Money value={account.current_balance} size="lg" tone="muted" />
                    </div>
                    <div className="mt-3 flex items-center justify-between border-t border-border pt-2.5">
                      <span className="text-xs text-muted">Ver movimientos →</span>
                      {canWrite ? (
                        <Button
                          variant="secondary"
                          className="px-2.5! py-1! text-xs"
                          disabled={archiveMutation.isPending}
                          onClick={(event) => {
                            event.stopPropagation()
                            archiveMutation.mutate({ id: account.id, active: true })
                          }}
                        >
                          Reactivar
                        </Button>
                      ) : null}
                    </div>
                  </Card>
                ))}
              </div>
            </details>
          ) : null}
        </>
      )}

      <Modal
        title={`Pagar la tarjeta · ${payingCard?.name ?? ''}`}
        open={payingCard !== null}
        onClose={() => setPayingCard(null)}
      >
        <form
          onSubmit={(event) => {
            event.preventDefault()
            payCardMutation.mutate()
          }}
          className="space-y-4"
        >
          <p className="text-sm text-muted">
            Es un traspaso: baja tu deuda y tu banco, sin registrar un gasto nuevo — el gasto ya
            se reconoció cuando compraste.
          </p>
          <SelectInput
            label="¿Desde qué cuenta pagas?"
            required
            placeholder="Elige la cuenta"
            options={activos.map((account) => ({ value: account.id, label: account.name }))}
            value={payForm.from_account_id}
            onChange={(event) => setPayForm({ ...payForm, from_account_id: event.target.value })}
          />
          <div className="grid grid-cols-2 gap-4">
            <TextInput
              label="¿Cuánto pagas?"
              type="number"
              min="0.01"
              step="0.01"
              required
              value={payForm.amount}
              onChange={(event) => setPayForm({ ...payForm, amount: event.target.value })}
            />
            <TextInput
              label="Fecha"
              type="date"
              required
              max={today()}
              value={payForm.date}
              onChange={(event) => setPayForm({ ...payForm, date: event.target.value })}
            />
          </div>
          {payError ? <p className="text-sm text-neg">{payError}</p> : null}
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="ghost" onClick={() => setPayingCard(null)}>
              Cancelar
            </Button>
            <Button type="submit" disabled={payCardMutation.isPending}>
              {payCardMutation.isPending ? 'Pagando…' : 'Registrar pago'}
            </Button>
          </div>
        </form>
      </Modal>

      {settling ? (
        <SettlementsModal
          // Clave por id: al cambiar de procesador el formulario arranca limpio.
          key={settling.id}
          processor={settling}
          banks={bancos}
          onClose={() => setSettling(null)}
        />
      ) : null}

      <ProcessorSettingsModal processor={configuring} banks={bancos} onClose={() => setConfiguring(null)} />
      <EquityRegularizationModal account={regularizing} onClose={() => setRegularizing(null)} />

      <Modal title="Nueva cuenta de dinero" open={modalOpen} onClose={closeModal}>
        <form
          onSubmit={(event) => {
            event.preventDefault()
            createMutation.mutate()
          }}
          className="space-y-4"
        >
          <TextInput
            label="Nombre"
            required
            autoFocus
            placeholder="BBVA Operativa"
            value={form.name}
            onChange={(event) => setForm({ ...form, name: event.target.value })}
          />
          <div className="grid grid-cols-2 gap-4">
            <SelectInput
              label="Tipo"
              required
              options={Object.entries(TYPE_LABELS).map(([value, label]) => ({ value, label }))}
              value={form.type}
              onChange={(event) => setForm({ ...form, type: event.target.value })}
            />
            <TextInput
              label={form.type === 'CREDIT_CARD' ? 'Deuda actual' : 'Saldo actual'}
              type="number"
              min="0"
              step="0.01"
              placeholder="0.00"
              hint={
                form.type === 'CREDIT_CARD'
                  ? 'Lo que ya debes en esta tarjeta hoy.'
                  : 'Con cuánto arranca esta cuenta en Atlas Financials.'
              }
              value={form.opening_balance}
              onChange={(event) => setForm({ ...form, opening_balance: event.target.value })}
            />
          </div>
          <TextInput
            label="Institución (opcional)"
            placeholder="BBVA, Santander… (opcional)"
            value={form.institution}
            onChange={(event) => setForm({ ...form, institution: event.target.value })}
          />
          {form.type === 'PROCESSOR' ? (
            <>
              <p className="text-xs text-muted">
                Lo que cobres con esta terminal no cuenta como disponible hasta que lo liquides al banco.
              </p>
              <div className="grid grid-cols-2 gap-4">
                <TextInput
                  label="Comisión pactada (%)"
                  type="number"
                  min="0"
                  max="100"
                  step="0.01"
                  placeholder="3.5"
                  hint="Precarga la comisión de cada liquidación."
                  value={form.fee_rate}
                  onChange={(event) => setForm({ ...form, fee_rate: event.target.value })}
                />
                <TextInput
                  label="Días en que deposita"
                  type="number"
                  min="0"
                  max="365"
                  step="1"
                  placeholder="2"
                  value={form.settlement_days}
                  onChange={(event) => setForm({ ...form, settlement_days: event.target.value })}
                />
              </div>
              <SelectInput
                label="Banco donde liquida"
                placeholder="Elige el banco"
                options={bancos.map((bank) => ({ value: bank.id, label: bank.name }))}
                value={form.settlement_account_id}
                onChange={(event) => setForm({ ...form, settlement_account_id: event.target.value })}
              />
            </>
          ) : null}
          {canAccounting && CONTROL_CAPABLE.has(form.type) ? (
            <label className="flex items-start gap-2 text-sm">
              <input
                type="checkbox"
                checked={form.control}
                onChange={(event) => setForm({ ...form, control: event.target.checked })}
                className="mt-0.5 h-4 w-4 accent-[hsl(var(--accent))]"
              />
              <span>
                Cuenta de control
                <span className="block text-xs text-muted">
                  Puente o por identificar: queda en los libros, pero su saldo no suma al Disponible.
                </span>
              </span>
            </label>
          ) : null}
          {hasUnits ? (
            <SelectInput
              label="Unidad (opcional)"
              placeholder="Sin unidad"
              options={activeUnits.map((unit) => ({ value: unit.id, label: unit.name }))}
              value={form.business_unit_id}
              onChange={(event) => setForm({ ...form, business_unit_id: event.target.value })}
            />
          ) : null}
          {error ? <p className="text-sm text-neg">{error}</p> : null}
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="ghost" onClick={closeModal}>
              Cancelar
            </Button>
            <Button type="submit" disabled={createMutation.isPending}>
              Guardar
            </Button>
          </div>
        </form>
      </Modal>
    </div>
  )
}
