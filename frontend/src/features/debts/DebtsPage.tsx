/** Página compartida de CxC / CxP: misma mecánica, conceptos explícitos. */

import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import { api, errorMessage } from '@/api/client'
import { ApprovalNotice } from '@/components/ui/ApprovalNotice'
import { handlePendingApproval, pendingApprovalCollector } from '@/lib/approvals'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { SelectInput, TextInput } from '@/components/ui/Field'
import { DebtDetailPanel } from '@/features/debts/DebtDetailPanel'
import { UpcomingLoanInstallments } from '@/features/debts/UpcomingLoanInstallments'
import {
  CfdiFields,
  EMPTY_CFDI,
  cfdiCreatePayload,
  withCustomerDefault,
} from '@/features/fiscal/CfdiOperationFields'
import { JournalEntryModal } from '@/components/ui/JournalEntryModal'
import { Modal } from '@/components/ui/Modal'
import { Money } from '@/components/ui/Money'
import { PageHeader } from '@/components/ui/PageHeader'
import { RowMenu } from '@/components/ui/RowMenu'
import { CardRow, Table, Card, STICKY_CELL, TableSkeleton } from '@/components/ui/Table'
import { TaxSelect } from '@/components/ui/TaxSelect'
import { defaultTreatment } from '@/lib/taxes'
import { TableFooter } from '@/components/ui/Pagination'
import {
  BatchBar,
  BatchNotice,
  RowCheckbox,
  SortableHeader,
  exportRowsCsv,
  runBatch,
  useRowSelection,
  type BatchOutcome,
} from '@/components/ui/TableTools'
import {
  DimensionChips,
  DimensionFilterSelects,
  DimensionSelects,
  EMPTY_DIMENSIONS,
  dimensionParams,
} from '@/components/ui/DimensionFields'
import {
  EMPTY_VENDOR_FILTER,
  VendorFilterChips,
  VendorFilterSelect,
  vendorFilterFromUrl,
  vendorFilterParams,
  type VendorFilterValues,
} from '@/components/ui/VendorFilter'
import { categoryOptions } from '@/lib/categories'
import { formatDate, formatMoney, today } from '@/lib/format'
import { useAccounts, useCategories, useContacts, useDimensions } from '@/lib/hooks'
import { usePermissions } from '@/lib/permissions'
import { useAuthStore } from '@/stores/authStore'
import { toast } from '@/stores/toastStore'
import type { Debt, Page, ReversalDateChoice } from '@/types/api'
import { confirmDialog, promptDialog } from '@/stores/dialogStore'

interface Config {
  kind: 'receivables' | 'payables'
  endpoint: string
  payEndpoint: string
  title: string
  description: string
  newLabel: string
  contactResource: 'customers' | 'vendors'
  contactLabel: string
  contactField: 'customer_id' | 'vendor_id'
  categoryKind: 'INCOME' | 'EXPENSE'
  categoryLabel: string
  totalLabel: string
  payAction: string
  payModalTitle: string
  accountLabel: string
  emptyTitle: string
  emptyMessage: string
}

export const RECEIVABLES_CONFIG: Config = {
  kind: 'receivables',
  endpoint: '/receivables',
  payEndpoint: 'collect',
  title: 'Por cobrar',
  description: 'Quién te debe y cuánto.',
  newLabel: 'Nueva cuenta por cobrar',
  contactResource: 'customers',
  contactLabel: 'Cliente',
  contactField: 'customer_id',
  categoryKind: 'INCOME',
  categoryLabel: 'Categoría del ingreso',
  totalLabel: 'Por cobrar',
  payAction: 'Registrar cobro',
  payModalTitle: 'Registrar cobro',
  accountLabel: '¿En qué cuenta recibiste el dinero?',
  emptyTitle: 'Nadie te debe (por ahora)',
  emptyMessage:
    'Cuando vendas a crédito, registra aquí la cuenta por cobrar para dar seguimiento a quién te debe y cuánto.',
}

export const PAYABLES_CONFIG: Config = {
  kind: 'payables',
  endpoint: '/payables',
  payEndpoint: 'pay',
  title: 'Por pagar',
  description: 'A quién le debes y cuánto.',
  newLabel: 'Nueva cuenta por pagar',
  contactResource: 'vendors',
  contactLabel: 'Proveedor',
  contactField: 'vendor_id',
  categoryKind: 'EXPENSE',
  categoryLabel: 'Categoría del gasto',
  totalLabel: 'Por pagar',
  payAction: 'Registrar pago',
  payModalTitle: 'Registrar pago',
  accountLabel: '¿Desde qué cuenta pagaste?',
  emptyTitle: 'No debes nada (por ahora)',
  emptyMessage:
    'Cuando compres a crédito, registra aquí la cuenta por pagar para no perder de vista tus compromisos.',
}

const STATUS_FILTERS = [
  { value: '', label: 'Todas' },
  { value: 'OPEN', label: 'Abiertas' },
  { value: 'DUE_SOON', label: 'Por vencer' },
  { value: 'OVERDUE', label: 'Vencidas' },
  { value: 'PAID', label: 'Pagadas' },
  { value: 'CANCELLED', label: 'Canceladas' },
]

function DebtStatusBadge({ debt }: { debt: Debt }) {
  const map: Record<string, { label: string; className: string }> = {
    OPEN: { label: 'Abierta', className: 'bg-accent-soft text-accent' },
    PARTIAL: { label: 'Parcial', className: 'bg-warn/10 text-warn' },
    OVERDUE: { label: 'Vencida', className: 'bg-neg/10 text-neg' },
    PAID: { label: 'Liquidada', className: 'bg-pos/10 text-pos' },
    CANCELLED: { label: 'Cancelada', className: 'bg-muted/10 text-muted' },
  }
  const config = map[debt.display_status] ?? map.OPEN
  return (
    <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ${config.className}`}>
      {config.label}
    </span>
  )
}

export function DebtsPage({ config }: { config: Config }) {
  const queryClient = useQueryClient()
  const { canWrite, canAccounting } = usePermissions()
  const defaultTaxRate = useAuthStore((state) => state.organization?.default_tax_rate ?? '0.16')
  const [searchParams, setSearchParams] = useSearchParams()
  const [modalOpen, setModalOpen] = useState(searchParams.has('nueva'))
  const [payTarget, setPayTarget] = useState<Debt | null>(null)
  const [entryFor, setEntryFor] = useState<Debt | null>(null)
  // El panel FINNOVA: la fila seleccionada abre su detalle sin perder la lista.
  const [detailFor, setDetailFor] = useState<Debt | null>(null)
  const [statusFilter, setStatusFilter] = useState('')
  const [offset, setOffset] = useState(0)
  // `?q=` llega desde Importar: "ver los adeudos que acabo de registrar".
  const [search, setSearch] = useState(searchParams.get('q') ?? '')
  const [dimensions, setDimensionsState] = useState(EMPTY_DIMENSIONS)
  const setDimensions = (next: Partial<typeof dimensions>) => {
    setDimensionsState({ ...dimensions, ...next })
    setOffset(0)
  }
  const { hasUnits } = useDimensions()
  // R2·HU-08: en Por pagar, varios proveedores a la vez y por grupo
  // (`?proveedor=&grupo=` llega de la vista de grupos de proveedores).
  const isPayables = config.kind === 'payables'
  const [vendorFilter, setVendorFilterState] = useState<VendorFilterValues>(() =>
    isPayables ? vendorFilterFromUrl(searchParams) : EMPTY_VENDOR_FILTER,
  )
  const setVendorFilter = (next: Partial<VendorFilterValues>) => {
    setVendorFilterState({ ...vendorFilter, ...next })
    setOffset(0)
  }

  // El orden vive en la URL: una cartera ordenada se comparte tal cual.
  const sort = searchParams.get('orden') ?? ''
  const setSort = (next: string) => {
    const params = new URLSearchParams(searchParams)
    if (next) params.set('orden', next)
    else params.delete('orden')
    setSearchParams(params, { replace: true })
    setOffset(0)
  }

  const [batchOutcome, setBatchOutcome] = useState<BatchOutcome | null>(null)
  const [batchPayOpen, setBatchPayOpen] = useState(false)
  const [batchRunning, setBatchRunning] = useState(false)
  // El estado tarda un render; el ref frena el doble clic en el mismo instante.
  const batchLock = useRef(false)
  const [batchAccountId, setBatchAccountId] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [payError, setPayError] = useState<string | null>(null)
  // Datos para la factura: sólo en cuentas por cobrar, opcionales.
  const [cfdi, setCfdi] = useState(EMPTY_CFDI)
  const [form, setForm] = useState({
    contact_id: '',
    description: '',
    amount: '',
    due_date: '',
    category_id: '',
    tax_rate: defaultTaxRate,
    tax_treatment: defaultTreatment(defaultTaxRate),
    notes: '',
    ...EMPTY_DIMENSIONS,
  })
  const [payForm, setPayForm] = useState({ amount: '', financial_account_id: '', date: today() })

  const { data: accounts } = useAccounts()
  const { data: categories } = useCategories(config.categoryKind)
  const { data: contacts } = useContacts(config.contactResource)

  const { data, isLoading } = useQuery({
    queryKey: [config.kind, statusFilter, search, sort, dimensions, vendorFilter, offset],
    queryFn: async () =>
      (
        await api.get<Page<Debt>>(config.endpoint, {
          params: {
            ...(statusFilter ? { status: statusFilter } : {}),
            ...(search ? { q: search } : {}),
            ...dimensionParams(dimensions),
            ...vendorFilterParams(vendorFilter),
            ...(sort ? { sort } : {}),
            offset,
          },
        })
      ).data,
  })

  const contactName = useMemo(() => {
    const map = new Map((contacts ?? []).map((contact) => [contact.id, contact.name]))
    return (debt: Debt) => map.get(debt.customer_id ?? debt.vendor_id ?? '') ?? '—'
  }, [contacts])

  function invalidate() {
    void queryClient.invalidateQueries({ queryKey: [config.kind] })
    void queryClient.invalidateQueries({ queryKey: ['accounts'] })
    void queryClient.invalidateQueries({ queryKey: ['dashboard'] })
    void queryClient.invalidateQueries({ queryKey: ['history'] })
  }

  const createMutation = useMutation({
    mutationFn: async () => {
      const payload: Record<string, unknown> = {
        [config.contactField]: form.contact_id,
        description: form.description,
        amount: form.amount,
        tax_rate: form.tax_rate,
        tax_treatment: form.tax_treatment,
        due_date: form.due_date,
        category_id: form.category_id,
      }
      if (form.notes) payload.notes = form.notes
      if (form.business_unit_id) payload.business_unit_id = form.business_unit_id
      if (form.fiscal_entity_id) payload.fiscal_entity_id = form.fiscal_entity_id
      if (config.kind === 'receivables') Object.assign(payload, cfdiCreatePayload(cfdi))
      return handlePendingApproval(await api.post(config.endpoint, payload))
    },
    onSuccess: (pending) => {
      invalidate()
      closeModal()
      if (!pending) toast(config.kind === 'receivables' ? 'Cuenta por cobrar registrada.' : 'Cuenta por pagar registrada.', 'pos')
    },
    onError: (err) => setError(errorMessage(err)),
  })

  const payMutation = useMutation({
    mutationFn: async () => {
      if (!payTarget) return true
      return handlePendingApproval(
        await api.post(`${config.endpoint}/${payTarget.id}/${config.payEndpoint}`, payForm),
      )
    },
    onSuccess: async (pending) => {
      invalidate()
      if (!pending) {
        toast(`${config.kind === 'receivables' ? 'Cobro' : 'Pago'} de ${formatMoney(payForm.amount)} registrado.`, 'pos')
      }
      // El detalle abierto se vuelve a pedir: con la copia vieja, el siguiente
      // pago propondría el saldo anterior y el servidor lo rechazaría.
      if (detailFor && payTarget && detailFor.id === payTarget.id) {
        const fresh = await api.get<Debt>(`${config.endpoint}/${detailFor.id}`).catch(() => null)
        if (fresh) setDetailFor(fresh.data)
      }
      closePayModal()
    },
    onError: (err) => setPayError(errorMessage(err)),
  })

  const cancelMutation = useMutation({
    mutationFn: async ({ id, reason, reversalDate }: { id: string; reason: string; reversalDate?: ReversalDateChoice }) => {
      await api.post(`${config.endpoint}/${id}/cancel`, {
        reason: reason.trim(),
        ...(reversalDate ? { reversal_date: reversalDate } : {}),
      })
    },
    onSuccess: () => {
      invalidate()
      toast('Cuenta cancelada; su registro contable quedó revertido.', 'pos')
    },
    onError: (err) => toast(errorMessage(err), 'neg'),
  })

  async function askCancel(debt: Debt) {
    const reason = await promptDialog({
      title: 'Cancelar cuenta',
      message: `«${debt.description}» por ${formatMoney(debt.amount)}. Se revierte su registro contable; el original no se borra.`,
      inputLabel: 'Motivo de la cancelación',
      placeholder: 'Se capturó dos veces',
      minLength: 3,
      confirmLabel: 'Cancelar cuenta',
      cancelLabel: 'Regresar',
      danger: true,
    })
    if (reason === null) return
    // R3-04: por pagar puede revertir en el mes de cada póliza (si sigue abierto).
    let reversalDate: ReversalDateChoice | undefined
    if (config.kind === 'payables') {
      const original = await confirmDialog({
        title: '¿En qué fecha va el reverso?',
        message: `En su fecha original, el reverso cae en el mes del registro (${formatDate(debt.date)}) y de cada pago; esos meses deben estar abiertos. Con fecha de hoy, cae en el mes en curso.`,
        confirmLabel: 'En su fecha original',
        cancelLabel: 'Con fecha de hoy',
      })
      reversalDate = original ? 'original' : 'today'
    }
    cancelMutation.mutate({ id: debt.id, reason, reversalDate })
  }

  /** Tras editar desde el detalle: la lista y el detalle abierto, frescos. */
  async function afterDetailSaved() {
    invalidate()
    if (!detailFor) return
    const fresh = await api.get<Debt>(`${config.endpoint}/${detailFor.id}`).catch(() => null)
    if (fresh) setDetailFor(fresh.data)
  }

  /** Acciones de una cuenta: las mismas en la tabla y en la tarjeta de teléfono. */
  function rowActions(debt: Debt) {
    const open = ['OPEN', 'PARTIAL', 'OVERDUE'].includes(debt.display_status)
    return (
      <>
        {canWrite && open ? (
          <Button variant="secondary" className="!px-2.5 !py-1 text-xs" onClick={() => openPayModal(debt)}>
            {config.payAction}
          </Button>
        ) : (
          <Button variant="ghost" className="!px-2 !py-1 text-xs" onClick={() => setDetailFor(debt)}>
            Detalle
          </Button>
        )}
        <RowMenu
          label={`Más acciones de ${debt.description}`}
          items={[
            ...(canWrite && open ? [{ label: 'Ver detalle', onSelect: () => setDetailFor(debt) }] : []),
            // La póliza vive en Contabilidad: Captura y Consulta no la ven (403).
            ...(canAccounting ? [{ label: 'Ver póliza', onSelect: () => setEntryFor(debt) }] : []),
            ...(canWrite && open && Number(debt.amount_paid) === 0
              ? [{ label: 'Cancelar…', danger: true, onSelect: () => void askCancel(debt) }]
              : []),
          ]}
        />
      </>
    )
  }

  function closeModal() {
    setModalOpen(false)
    setError(null)
    setCfdi(EMPTY_CFDI)
    setForm({
      contact_id: '',
      description: '',
      amount: '',
      due_date: '',
      category_id: '',
      tax_rate: defaultTaxRate,
      tax_treatment: defaultTreatment(defaultTaxRate),
      notes: '',
      ...EMPTY_DIMENSIONS,
    })
    if (searchParams.has('nueva')) {
      searchParams.delete('nueva')
      setSearchParams(searchParams, { replace: true })
    }
  }

  function openPayModal(debt: Debt) {
    setPayTarget(debt)
    setPayForm({
      amount: debt.balance,
      financial_account_id: accounts?.length === 1 ? accounts[0].id : '',
      date: today(),
    })
  }

  function closePayModal() {
    setPayTarget(null)
    setPayError(null)
  }

  const items = data?.items ?? []

  // `?open=<id>` llega desde Inicio: abre el detalle de ese documento. Si no
  // está en la página cargada, se pide por id.
  const openId = searchParams.get('open')
  useEffect(() => {
    if (!openId) return
    const found = items.find((item) => item.id === openId)
    const clear = () => {
      const params = new URLSearchParams(searchParams)
      params.delete('open')
      setSearchParams(params, { replace: true })
    }
    if (found) {
      setDetailFor(found)
      clear()
      return
    }
    if (!data) return
    api
      .get<Debt>(`${config.endpoint}/${openId}`)
      .then((response) => setDetailFor(response.data))
      .catch(() => undefined)
      .finally(clear)
  }, [openId, data])
  // La versión de la lista gana a la copia con que se abrió el detalle: trae el saldo al día.
  const currentDetail = detailFor ? (items.find((item) => item.id === detailFor.id) ?? detailFor) : null
  const selection = useRowSelection(items)
  const selectedOpen = selection.selectedItems.filter((debt) =>
    ['OPEN', 'PARTIAL', 'OVERDUE'].includes(debt.display_status),
  )

  async function batchPay() {
    if (batchLock.current) return
    batchLock.current = true
    setBatchRunning(true)
    // Un pago que alcanza el umbral responde 202: espera autorización, no se pagó.
    const approvals = pendingApprovalCollector()
    const outcome = await runBatch(
      selectedOpen,
      (debt) => debt.description,
      async (debt) =>
        // El lote liquida el SALDO de cada cuenta: cobros parciales se hacen
        // uno por uno desde su propio modal.
        approvals.track(
          await api.post(`${config.endpoint}/${debt.id}/${config.payEndpoint}`, {
            amount: debt.balance,
            financial_account_id: batchAccountId,
          }),
        ),
      errorMessage,
    )
    approvals.notify()
    batchLock.current = false
    setBatchRunning(false)
    setBatchOutcome(outcome)
    setBatchPayOpen(false)
    selection.clear()
    invalidate()
  }

  function exportSelection() {
    exportRowsCsv(
      `${config.kind}-seleccion.csv`,
      [config.contactLabel, 'Concepto', 'Vence', 'Estado', 'Pagado', 'Total', 'Saldo'],
      selection.selectedItems.map((debt) => [
        contactName(debt),
        debt.description,
        debt.due_date,
        debt.display_status,
        String(debt.amount_paid),
        String(debt.amount),
        String(debt.balance),
      ]),
    )
  }
  // R2·HU-20: totales de TODO lo filtrado (el servidor suma todas las páginas).
  const totalOutstanding = Number(data?.total_balance ?? 0)
  const totalOverdue = Number(data?.total_overdue ?? 0)
  const filtered = Boolean(statusFilter || search || dimensions.business_unit_id || dimensions.fiscal_entity_id)

  return (
    <div>
      {config.kind === 'payables' ? <ApprovalNotice /> : null}
      <PageHeader
        title={config.title}
        description={config.description}
        actions={
          canWrite ? <Button onClick={() => setModalOpen(true)}>+ {config.newLabel}</Button> : undefined
        }
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap gap-2">
            {STATUS_FILTERS.map((filter) => (
              <button
                key={filter.value}
                type="button"
                onClick={() => {
                  setStatusFilter(filter.value)
                  setOffset(0)
                }}
                className={`rounded-full px-3 py-1 text-xs font-medium transition-colors ${
                  statusFilter === filter.value
                    ? 'bg-accent text-on-accent'
                    : 'border border-border bg-surface text-muted hover:text-ink'
                }`}
              >
                {filter.label}
              </button>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <DimensionFilterSelects value={dimensions} onChange={setDimensions} />
            {isPayables ? (
              <VendorFilterSelect value={vendorFilter} onChange={setVendorFilter} vendors={contacts} />
            ) : null}
            <input
              type="search"
              placeholder="Buscar por concepto…"
              value={search}
              onChange={(event) => {
                setSearch(event.target.value)
                setOffset(0)
              }}
              className="w-full rounded-lg border border-border bg-surface px-3 py-1.5 text-sm sm:w-56"
            />
          </div>
        </div>
        {dimensions.business_unit_id ||
        dimensions.fiscal_entity_id ||
        vendorFilter.vendor_ids.length > 0 ||
        vendorFilter.vendor_group ? (
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <DimensionChips value={dimensions} onChange={setDimensions} />
            <VendorFilterChips value={vendorFilter} onChange={setVendorFilter} vendors={contacts} />
          </div>
        ) : null}
      </PageHeader>
      {isPayables ? <UpcomingLoanInstallments /> : null}

      {items.length > 0 && statusFilter !== 'CANCELLED' ? (
        <div className="mb-4 grid grid-cols-2 gap-4 sm:max-w-md">
          <Card>
            <div className="text-xs font-medium uppercase tracking-wide text-muted">
              {config.totalLabel}
              {filtered ? ' · filtrado' : ''}
            </div>
            <div className="mt-1.5">
              <Money value={totalOutstanding} size="lg" />
            </div>
          </Card>
          <Card>
            <div className="text-xs font-medium uppercase tracking-wide text-muted">Vencido</div>
            <div className="mt-1.5">
              <Money value={totalOverdue} size="lg" tone={totalOverdue > 0 ? 'neg' : 'ink'} />
            </div>
          </Card>
        </div>
      ) : null}

      {isLoading ? (
        <TableSkeleton columns={6} />
      ) : items.length === 0 ? (
        <EmptyState
          title={config.emptyTitle}
          message={config.emptyMessage}
          action={
            canWrite ? <Button onClick={() => setModalOpen(true)}>{config.newLabel}</Button> : undefined
          }
        />
      ) : (
        <>
        <BatchNotice
          outcome={batchOutcome}
          noun={config.kind === 'receivables' ? 'cobradas' : 'pagadas'}
          onClose={() => setBatchOutcome(null)}
        />
        <BatchBar
          count={selection.selected.size}
          onClear={selection.clear}
          total={selection.sumSelected((debt) => (debt.display_status === 'CANCELLED' ? 0 : debt.balance))}
          totalLabel="saldo"
        >
          {canWrite && selectedOpen.length > 0 ? (
            <Button
              variant="secondary"
              className="!px-2.5 !py-1 text-xs"
              onClick={() => {
                setBatchAccountId(accounts?.length === 1 ? accounts[0].id : '')
                setBatchPayOpen(true)
              }}
            >
              {config.payAction} ({selectedOpen.length})
            </Button>
          ) : null}
          <Button variant="secondary" className="!px-2.5 !py-1 text-xs" onClick={exportSelection}>
            Exportar CSV
          </Button>
        </BatchBar>
        <Table
          dense
          headers={[
            <RowCheckbox
              key="all"
              checked={selection.allOnPage}
              onChange={selection.togglePage}
              label="Seleccionar página"
            />,
            config.contactLabel,
            'Concepto',
            <SortableHeader key="v" field="due_date" label="Vence" sort={sort} onSort={setSort} />,
            ...(hasUnits ? ['Unidad'] : []),
            'Estado',
            <span key="s" className="block text-right">
              <SortableHeader field="amount" label="Saldo" sort={sort} onSort={setSort} align="right" />
            </span>,
            '',
          ]}
          secondary={hasUnits ? [5, 6] : [5]}
          stickyLast
          footer={<TableFooter page={data!} onOffsetChange={setOffset} noun="cuentas" />}
          cards={items.map((debt) => (
            <CardRow
              key={debt.id}
              selected={selection.selected.has(debt.id)}
              leading={
                <RowCheckbox
                  checked={selection.selected.has(debt.id)}
                  onChange={() => selection.toggle(debt.id)}
                  label={`Seleccionar ${debt.description}`}
                />
              }
              onOpen={() => setDetailFor(debt)}
              title={
                <>
                  <span className="block truncate">{contactName(debt)}</span>
                  <span className="line-clamp-2 text-xs font-normal text-muted">{debt.description}</span>
                </>
              }
              figure={
                <>
                  <Money value={debt.balance} tone={debt.display_status === 'CANCELLED' ? 'muted' : 'ink'} />
                  <span className="figures block text-[11px] text-muted">de {formatMoney(debt.amount)}</span>
                </>
              }
              meta={
                <>
                  <span className={`figures ${debt.is_overdue ? 'font-medium text-neg' : ''}`}>
                    Vence {formatDate(debt.due_date)}
                  </span>
                  {hasUnits && debt.business_unit_name ? (
                    <span className="truncate">· {debt.business_unit_name}</span>
                  ) : null}
                  <DebtStatusBadge debt={debt} />
                </>
              }
              actions={rowActions(debt)}
            />
          ))}
        >
          {items.map((debt) => (
            <tr
              key={debt.id}
              className={`hover:bg-surface-2/50 ${selection.selected.has(debt.id) ? 'bg-accent-soft/40' : ''}`}
            >
              <td className="w-10 px-3 py-2.5">
                <RowCheckbox
                  checked={selection.selected.has(debt.id)}
                  onChange={() => selection.toggle(debt.id)}
                  label={`Seleccionar ${debt.description}`}
                />
              </td>
              <td
                className="cursor-pointer px-3 py-2.5 font-medium"
                onClick={() => setDetailFor(debt)}
              >
                {contactName(debt)}
              </td>
              <td className="max-w-[18rem] cursor-pointer px-3 py-2.5" onClick={() => setDetailFor(debt)}>
                <span className="line-clamp-2 underline-offset-2 hover:underline" title={debt.description}>
                  {debt.description}
                </span>
              </td>
              <td className={`whitespace-nowrap px-3 py-2.5 ${debt.is_overdue ? 'font-medium text-neg' : 'text-muted'}`}>
                {formatDate(debt.due_date)}
              </td>
              {hasUnits ? (
                <td className="whitespace-nowrap px-3 py-2.5 text-muted">{debt.business_unit_name ?? '—'}</td>
              ) : null}
              <td className="px-3 py-2.5">
                <DebtStatusBadge debt={debt} />
              </td>
              <td className="whitespace-nowrap px-3 py-2.5 text-right">
                <Money value={debt.balance} tone={debt.display_status === 'CANCELLED' ? 'muted' : 'ink'} />
                {/* Lo pagado vive bajo el saldo: una columna menos y la tabla cabe. */}
                <span className="figures block text-[11px] text-muted">
                  {Number(debt.amount_paid) > 0
                    ? `${formatMoney(debt.amount_paid)} de ${formatMoney(debt.amount)}`
                    : `de ${formatMoney(debt.amount)}`}
                </span>
              </td>
              <td className={`px-3 py-2.5 text-right ${STICKY_CELL}`}>
                <div className="flex items-center justify-end gap-1 whitespace-nowrap">{rowActions(debt)}</div>
              </td>
            </tr>
          ))}
        </Table>
        </>
      )}

      <Modal
        title={`${config.payAction} en lote`}
        open={batchPayOpen}
        onClose={() => {
          if (!batchRunning) setBatchPayOpen(false)
        }}
      >
        <form
          onSubmit={(event) => {
            event.preventDefault()
            void batchPay()
          }}
          className="space-y-3"
        >
          <p className="text-sm text-muted">
            Se liquidará el saldo completo de {selectedOpen.length} cuenta
            {selectedOpen.length === 1 ? '' : 's'}. Para un cobro parcial usa el botón de la
            fila. Si alguna falla, verás cuál y por qué.
          </p>
          <SelectInput
            label={config.accountLabel}
            required
            placeholder="Elige la cuenta"
            options={(accounts ?? [])
              .filter((account) => account.active)
              .map((account) => ({ value: account.id, label: account.name }))}
            value={batchAccountId}
            onChange={(event) => setBatchAccountId(event.target.value)}
          />
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setBatchPayOpen(false)} disabled={batchRunning}>
              Cancelar
            </Button>
            <Button type="submit" disabled={batchRunning}>
              {batchRunning ? 'Registrando…' : config.payAction}
            </Button>
          </div>
        </form>
      </Modal>

      {currentDetail ? (
        <DebtDetailPanel
          debt={currentDetail}
          kind={config.kind}
          contactName={contactName(currentDetail)}
          customer={(contacts ?? []).find((contact) => contact.id === currentDetail.customer_id)}
          onSaved={() => void afterDetailSaved()}
          vendors={config.kind === 'payables' ? contacts : undefined}
          customers={config.kind === 'receivables' ? contacts : undefined}
          payLabel={config.payAction}
          canWrite={canWrite}
          canAccounting={canAccounting}
          onClose={() => setDetailFor(null)}
          onPay={() => {
            openPayModal(currentDetail)
          }}
        />
      ) : null}

      <JournalEntryModal
        sourceType={config.kind === 'receivables' ? 'receivable' : 'payable'}
        sourceId={entryFor?.id ?? null}
        title={`Así lo registró Atlas Financials · ${entryFor?.description ?? ''}`}
        open={entryFor !== null}
        onClose={() => setEntryFor(null)}
      />

      <Modal title={config.newLabel} open={modalOpen} onClose={closeModal}>
        <form
          onSubmit={(event) => {
            event.preventDefault()
            setError(null)
            createMutation.mutate()
          }}
          className="space-y-4"
        >
          <SelectInput
            label={config.contactLabel}
            required
            placeholder="Elige uno"
            options={(contacts ?? []).map((contact) => ({ value: contact.id, label: contact.name }))}
            value={form.contact_id}
            onChange={(event) => {
              if (config.kind === 'receivables') {
                const find = (id: string) => (contacts ?? []).find((contact) => contact.id === id)
                setCfdi(withCustomerDefault(cfdi, find(form.contact_id), find(event.target.value)))
              }
              setForm({ ...form, contact_id: event.target.value })
            }}
          />
          <TextInput
            label="Concepto"
            required
            placeholder={config.kind === 'receivables' ? 'Factura 001 — venta a crédito' : 'Factura del proveedor'}
            value={form.description}
            onChange={(event) => setForm({ ...form, description: event.target.value })}
          />
          <div className="grid grid-cols-2 gap-4">
            <TextInput
              label="Monto"
              type="number"
              min="0.01"
              step="0.01"
              required
              placeholder="0.00"
              value={form.amount}
              onChange={(event) => setForm({ ...form, amount: event.target.value })}
            />
            <TextInput
              label="Fecha de vencimiento"
              type="date"
              required
              value={form.due_date}
              onChange={(event) => setForm({ ...form, due_date: event.target.value })}
            />
          </div>
          <TaxSelect
            total={form.amount}
            rate={form.tax_rate}
            treatment={form.tax_treatment}
            onRateChange={(rate) => setForm({ ...form, tax_rate: rate })}
            onTaxChange={(rate, treatment) => setForm({ ...form, tax_rate: rate, tax_treatment: treatment })}
          />
          <SelectInput
            label={config.categoryLabel}
            required
            placeholder="Elige una"
            options={categoryOptions(categories)}
            value={form.category_id}
            onChange={(event) => setForm({ ...form, category_id: event.target.value })}
          />
          <DimensionSelects value={form} onChange={(next) => setForm({ ...form, ...next })} />
          <TextInput
            label="Notas (opcional)"
            placeholder="Opcional"
            value={form.notes}
            onChange={(event) => setForm({ ...form, notes: event.target.value })}
          />
          {config.kind === 'receivables' ? (
            <CfdiFields
              title="Datos para la factura (opcional)"
              value={cfdi}
              onChange={setCfdi}
              customer={(contacts ?? []).find((contact) => contact.id === form.contact_id)}
            />
          ) : null}
          {error ? <p className="text-sm text-neg">{error}</p> : null}
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="ghost" onClick={closeModal}>
              Cancelar
            </Button>
            <Button type="submit" disabled={createMutation.isPending}>
              {createMutation.isPending ? 'Guardando…' : 'Guardar'}
            </Button>
          </div>
        </form>
      </Modal>

      <Modal title={config.payModalTitle} open={payTarget !== null} onClose={closePayModal}>
        {payTarget ? (
          <form
            onSubmit={(event) => {
              event.preventDefault()
              setPayError(null)
              payMutation.mutate()
            }}
            className="space-y-4"
          >
            <p className="text-sm text-muted">
              {contactName(payTarget)} — {payTarget.description}. Saldo pendiente:{' '}
              <span className="figures font-medium text-ink">{formatMoney(payTarget.balance)}</span>
            </p>
            <div className="grid grid-cols-2 gap-4">
              <TextInput
                label="Monto"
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
            <SelectInput
              label={config.accountLabel}
              required
              placeholder="Elige la cuenta"
              options={(accounts ?? [])
                .filter((account) => account.active)
                .map((account) => ({ value: account.id, label: account.name }))}
              value={payForm.financial_account_id}
              onChange={(event) => setPayForm({ ...payForm, financial_account_id: event.target.value })}
            />
            {payError ? <p className="text-sm text-neg">{payError}</p> : null}
            <div className="flex justify-end gap-2 pt-2">
              <Button variant="ghost" onClick={closePayModal}>
                Cancelar
              </Button>
              <Button type="submit" disabled={payMutation.isPending}>
                {payMutation.isPending ? 'Registrando…' : config.payAction}
              </Button>
            </div>
          </form>
        ) : null}
      </Modal>
    </div>
  )
}
