/** Página compartida de Ingresos / Gastos: misma mecánica, conceptos explícitos. */

import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import { Paperclip } from 'lucide-react'
import { api, errorMessage } from '@/api/client'
import { ApprovalNotice } from '@/components/ui/ApprovalNotice'
import { handlePendingApproval, pendingApprovalCollector } from '@/lib/approvals'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { SelectInput, TextInput } from '@/components/ui/Field'
import { Modal } from '@/components/ui/Modal'
import { Money } from '@/components/ui/Money'
import { PageHeader } from '@/components/ui/PageHeader'
import { StatusBadge } from '@/components/ui/StatusBadge'
import { RowMenu } from '@/components/ui/RowMenu'
import { CardRow, Table, TableSkeleton } from '@/components/ui/Table'
import { TaxSelect } from '@/components/ui/TaxSelect'
import { ISR_RETENTION_RATES, IVA_RETENTION_RATES, defaultTreatment, splitTotal } from '@/lib/taxes'
import { JournalEntryModal } from '@/components/ui/JournalEntryModal'
import { OperationDetailModal } from '@/features/operations/OperationDetailModal'
import { TableFooter } from '@/components/ui/Pagination'
import {
  BatchBar,
  BatchNotice,
  FilterChip,
  FilterToggle,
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
  DownloadExcelButton,
  EMPTY_FINE_FILTERS,
  FineFilterChips,
  FineFilterSelects,
  countFineFilters,
  fineFilterParams,
} from '@/components/ui/ListFilters'
import {
  EMPTY_VENDOR_FILTER,
  VendorFilterChips,
  VendorFilterSelect,
  countVendorFilter,
  vendorFilterFromUrl,
  vendorFilterParams,
} from '@/components/ui/VendorFilter'
import { categoryOptions } from '@/lib/categories'
import { formatDate, formatMoney, today, tomorrow } from '@/lib/format'
import { useAccounts, useCategories, useContacts, useDimensions } from '@/lib/hooks'
import { usePermissions } from '@/lib/permissions'
import { useAuthStore } from '@/stores/authStore'
import { toast } from '@/stores/toastStore'
import { AttachmentsPanel, PendingAttachments, uploadAttachment } from './Attachments'
import { PayableMatchNotice } from './PayableMatchNotice'
import { BulkCorrectionModal } from './BulkCorrectionModal'
import {
  CfdiXmlButton,
  ExpenseLinesEditor,
  attachCfdi,
  emptyLine,
  linesPayload,
  linesReady,
  type LineDraft,
} from './ExpenseLines'
import {
  CfdiFields,
  EMPTY_CFDI,
  cfdiCreatePayload,
  withCustomerDefault,
} from '@/features/fiscal/CfdiOperationFields'
import type { Expense, FinancialAccount, Income, Page, TaxTreatment } from '@/types/api'
import { DateInput } from '@/components/ui/DateInput'

type Operation = Income & Expense

const PAYMENT_OPTIONS = [
  { value: 'EFECTIVO', label: 'Efectivo' },
  { value: 'TRANSFERENCIA', label: 'Transferencia' },
  { value: 'TARJETA_DEBITO', label: 'Tarjeta de débito' },
  { value: 'TARJETA_CREDITO', label: 'Tarjeta de crédito' },
]

// L4-9: la forma de cobro identifica débito, crédito y liga aunque todo caiga
// en el mismo procesador; el reporte «Ventas por forma de cobro» la suma por unidad.
const INCOME_PAYMENT_OPTIONS = [
  ...PAYMENT_OPTIONS,
  { value: 'PASARELA', label: 'Liga de pago' },
  { value: 'OTRO', label: 'Otra' },
]
const PROCESSOR_METHODS = new Set(['TARJETA_DEBITO', 'TARJETA_CREDITO', 'PASARELA'])

const normalized = (text: string) =>
  text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').trim().toLowerCase()

// La caja central es la caja de efectivo sin unidad (la misma regla que agrupa
// "Caja central" en el tablero de Inicio); las cajas de sucursal llevan la suya.
// Si hay varias, se toma la que se llama "Caja central"; si no se distingue
// ninguna, no se propone nada.
function centralCashAccount(accounts: FinancialAccount[] | undefined) {
  const candidates = (accounts ?? []).filter(
    (account) => account.active && account.type === 'CASH' && !account.business_unit_id,
  )
  if (candidates.length === 1) return candidates[0]
  return candidates.find((account) => normalized(account.name) === 'caja central')
}

interface Config {
  kind: 'income' | 'expense'
  endpoint: string
  title: string
  description: string
  newLabel: string
  contactResource: 'customers' | 'vendors'
  contactLabel: string
  contactField: 'customer_id' | 'vendor_id'
  categoryKind: 'INCOME' | 'EXPENSE'
  accountLabel: string
  paidLabel: string
  payAction: string
  emptyTitle: string
  emptyMessage: string
  /** Plural para el pie de tabla: "ingresos" | "gastos" */
  noun: string
}

export const INCOME_CONFIG: Config = {
  kind: 'income',
  endpoint: '/income',
  title: 'Ingresos',
  description: 'Lo que vendes y lo que te pagan.',
  newLabel: 'Nuevo ingreso',
  contactResource: 'customers',
  contactLabel: 'Cliente (opcional)',
  contactField: 'customer_id',
  categoryKind: 'INCOME',
  accountLabel: '¿En qué cuenta recibiste el dinero?',
  paidLabel: 'Cobrado',
  payAction: 'Registrar cobro',
  emptyTitle: 'Aún no tienes ingresos',
  emptyMessage:
    'Registra tu primera venta o ingreso para comenzar a entender cómo se mueve tu negocio.',
  noun: 'ingresos',
}

export const EXPENSE_CONFIG: Config = {
  kind: 'expense',
  endpoint: '/expenses',
  title: 'Gastos',
  description: 'Lo que compras y lo que pagas.',
  newLabel: 'Nuevo gasto',
  contactResource: 'vendors',
  contactLabel: 'Proveedor (opcional)',
  contactField: 'vendor_id',
  categoryKind: 'EXPENSE',
  accountLabel: '¿Desde qué cuenta pagaste?',
  paidLabel: 'Pagado',
  payAction: 'Registrar pago',
  emptyTitle: 'Aún no tienes gastos',
  emptyMessage: 'Registra tu primer gasto para saber a dónde se va el dinero.',
  noun: 'gastos',
}

export function OperationsPage({ config }: { config: Config }) {
  const queryClient = useQueryClient()
  // Mismas reglas que el API: capturar/pagar/cancelar (WRITE_ROLES) y ver pólizas (ACCOUNTING_ROLES).
  const { canWrite, canAccounting } = usePermissions()
  const defaultTaxRate = useAuthStore((state) => state.organization?.default_tax_rate ?? '0.16')
  const [searchParams, setSearchParams] = useSearchParams()
  const [modalOpen, setModalOpen] = useState(searchParams.has('nuevo'))
  const [statusFilter, setStatusFilter] = useState('')
  const [offset, setOffset] = useState(0)
  const [entryFor, setEntryFor] = useState<Operation | null>(null)
  const [attachmentsFor, setAttachmentsFor] = useState<Operation | null>(null)
  const [pendingFiles, setPendingFiles] = useState<File[]>([])
  const [detailFor, setDetailFor] = useState<Operation | null>(null)
  const [cancelFor, setCancelFor] = useState<Operation | null>(null)
  const [cancelReason, setCancelReason] = useState('')
  // R3-02: el reverso de lo pagado va en la fecha original (mes de la operación) o hoy.
  const [reversalDate, setReversalDate] = useState<'original' | 'today'>('original')
  const [error, setError] = useState<string | null>(null)
  // Datos para la factura: sólo en ingresos, opcionales.
  const [cfdi, setCfdi] = useState(EMPTY_CFDI)
  // Puntos 3 y 4 de La Fe: el XML de la factura recibida y el reparto en renglones.
  const [xmlFile, setXmlFile] = useState<File | null>(null)
  const [xmlNotes, setXmlNotes] = useState<string[]>([])
  const [lines, setLines] = useState<LineDraft[]>([])
  const [form, setForm] = useState({
    date: today(),
    description: '',
    amount: '',
    category_id: '',
    project_id: '',
    retention_isr: '',
    retention_iva: '',
    retention_isr_rate: '',
    retention_iva_rate: '',
    tax_treatment: defaultTreatment(defaultTaxRate) as TaxTreatment,
    contact_id: '',
    financial_account_id: '',
    payment_method: '',
    tax_rate: defaultTaxRate,
    paid: true,
    notes: '',
    ...EMPTY_DIMENSIONS,
  })

  // Un filtro nuevo debe volver a la primera página: si no, la lista sale vacía
  // sin explicación cuando el resultado cabe en menos páginas que el offset.
  // `?desde=&hasta=` llega desde Importar: "ver lo que acabo de registrar".
  const [filters, setFiltersState] = useState({
    q: '',
    start: searchParams.get('desde') ?? '',
    end: searchParams.get('hasta') ?? '',
    project_id: '',
    non_deductible: false,
    ...EMPTY_DIMENSIONS,
    ...EMPTY_FINE_FILTERS,
    // `?business_unit_id=` llega desde Inicio (Sucursales): la lista de esa unidad.
    business_unit_id: searchParams.get('business_unit_id') ?? '',
    // `?iva=UNCLASSIFIED` llega desde el reporte de IVA: lo que falta clasificar.
    tax_treatment: searchParams.get('iva') ?? '',
    // R2·HU-08: `?proveedor=&grupo=` llega de la vista de grupos de proveedores.
    ...(config.kind === 'expense' ? vendorFilterFromUrl(searchParams) : EMPTY_VENDOR_FILTER),
    // L4-12: `?excluidos=1` llega del estado de resultados: los excluidos de ventas.
    excluded_only: config.kind === 'income' && searchParams.get('excluidos') === '1',
  })
  const emptyFilters = {
    q: '',
    start: '',
    end: '',
    project_id: '',
    non_deductible: false,
    ...EMPTY_DIMENSIONS,
    ...EMPTY_FINE_FILTERS,
    ...EMPTY_VENDOR_FILTER,
    excluded_only: false,
  }
  const setFilters = (next: Partial<typeof filters>) => {
    setFiltersState({ ...filters, ...next })
    setOffset(0)
  }
  const activeFilterCount =
    Number(Boolean(filters.q)) +
    Number(Boolean(filters.start || filters.end)) +
    Number(Boolean(filters.project_id)) +
    Number(filters.non_deductible) +
    Number(filters.excluded_only) +
    Number(Boolean(filters.business_unit_id)) +
    Number(Boolean(filters.fiscal_entity_id)) +
    countFineFilters(filters) +
    countVendorFilter(filters)
  const hasFilters = activeFilterCount > 0
  const [filtersOpen, setFiltersOpen] = useState(false)
  const [moreOpen, setMoreOpen] = useState(false)
  // Con un filtro fino aplicado el panel no se esconde: se vería sin explicación.
  const showMore = moreOpen || countFineFilters(filters) > 0

  // El orden vive en la URL: una vista ordenada se comparte tal cual.
  const sort = searchParams.get('orden') ?? ''
  const setSort = (next: string) => {
    const params = new URLSearchParams(searchParams)
    if (next) params.set('orden', next)
    else params.delete('orden')
    setSearchParams(params, { replace: true })
    setOffset(0)
  }

  const [batchOutcome, setBatchOutcome] = useState<BatchOutcome | null>(null)
  const [batchNoun, setBatchNoun] = useState('aplicadas')
  const [batchPayOpen, setBatchPayOpen] = useState(false)
  const [batchProjectOpen, setBatchProjectOpen] = useState(false)
  const [bulkOpen, setBulkOpen] = useState(false)
  const [selectingAll, setSelectingAll] = useState(false)
  const [batchAccountId, setBatchAccountId] = useState('')
  const [batchProjectId, setBatchProjectId] = useState('')
  // Con tasa, la retención es sobre la base sin IVA (como la calcula el servidor).
  const retentionBase = splitTotal(form.amount, form.tax_rate).subtotal
  const retentionOf = (rate: string, amount: string) =>
    rate ? Math.round(retentionBase * Number(rate) * 100) / 100 : Number(amount || 0)
  const retentionIsr = retentionOf(form.retention_isr_rate, form.retention_isr)
  const retentionIva = retentionOf(form.retention_iva_rate, form.retention_iva)
  const retentionTotal = retentionIsr + retentionIva

  const { data: accounts } = useAccounts()
  const { hasUnits } = useDimensions()
  // El procesador de pagos de la empresa (el más antiguo activo), si tiene.
  const processor = (accounts ?? []).find((account) => account.type === 'PROCESSOR' && account.active)
  // En un gasto en efectivo se propone la caja central (HU-16.a): el efectivo se
  // concentra ahí, no en las cajas de sucursal. Sólo se propone, no se impone.
  const centralCash = centralCashAccount(accounts)
  const [accountProposed, setAccountProposed] = useState(false)
  // Sólo los proyectos abiertos: etiquetar contra uno cerrado ensucia el reporte.
  const { data: projects } = useQuery({
    queryKey: ['projects', 'ACTIVE'],
    queryFn: async () =>
      (await api.get<{ items: { id: string; name: string }[] }>('/projects?status=ACTIVE')).data
        .items,
  })
  const { data: categories } = useCategories(config.categoryKind)
  // Nombres y filtros: también las desactivadas (la historia conserva su categoría).
  const { data: allCategories } = useCategories(config.categoryKind, { includeInactive: true })
  const { data: contacts } = useContacts(config.contactResource)

  // Los mismos parámetros para la lista y la descarga: baja lo que se ve.
  const listParams: Record<string, string | boolean | string[]> = {
    ...(statusFilter ? { status: statusFilter } : {}),
    ...(filters.q ? { q: filters.q } : {}),
    ...(filters.start ? { start: filters.start } : {}),
    ...(filters.end ? { end: filters.end } : {}),
    ...(filters.project_id ? { project_id: filters.project_id } : {}),
    ...(filters.non_deductible ? { non_deductible: true } : {}),
    ...(filters.excluded_only ? { excluded_from_revenue: true } : {}),
    ...dimensionParams(filters),
    ...fineFilterParams(filters),
    ...vendorFilterParams(filters),
    ...(sort ? { sort } : {}),
  }

  const { data, isLoading } = useQuery({
    queryKey: [config.kind, listParams, offset],
    queryFn: async () =>
      (await api.get<Page<Operation>>(config.endpoint, { params: { ...listParams, offset } })).data,
  })

  // R2·REQ-04: lo pagado o cobrado con fecha posterior a hoy infla o adelanta
  // saldos. Sólo se cuenta (limit=1 trae el total); "Revisar" aplica el filtro.
  const futureFrom = tomorrow()
  const { data: futurePaid } = useQuery({
    queryKey: [config.kind, 'future-paid', futureFrom],
    queryFn: async () =>
      (
        await api.get<Page<Operation>>(config.endpoint, {
          params: { status: 'PAID', start: futureFrom, limit: 1 },
        })
      ).data,
  })
  const futureCount = futurePaid?.total ?? 0
  // Si es una sola, el aviso lleva directo a corregirla (R3-02).
  const futureOnly = futureCount === 1 ? (futurePaid?.items[0] ?? null) : null
  const reviewingFuture = statusFilter === 'PAID' && filters.start === futureFrom && !filters.end

  const categoryName = useMemo(() => {
    const map = new Map((allCategories ?? []).map((category) => [category.id, category.name]))
    return (id: string) => map.get(id) ?? '—'
  }, [allCategories])

  const contactName = useMemo(() => {
    const map = new Map((contacts ?? []).map((contact) => [contact.id, contact.name]))
    return (id: string | null) => (id ? (map.get(id) ?? '—') : '—')
  }, [contacts])

  const accountLabel = useMemo(() => {
    const map = new Map((accounts ?? []).map((account) => [account.id, account.name]))
    // Sin cuenta significa que el dinero todavía no se mueve, no que falte un dato.
    return (id: string | null) => (id ? (map.get(id) ?? '—') : 'Sin pagar')
  }, [accounts])

  function invalidate() {
    void queryClient.invalidateQueries({ queryKey: [config.kind] })
    void queryClient.invalidateQueries({ queryKey: ['accounts'] })
    void queryClient.invalidateQueries({ queryKey: ['dashboard'] })
    void queryClient.invalidateQueries({ queryKey: ['history'] })
  }

  const createMutation = useMutation({
    mutationFn: async () => {
      const split = config.kind === 'expense' && lines.length > 0
      if (split && !linesReady(form.amount, lines)) {
        throw new Error('Los renglones deben ser al menos dos, cada uno con categoría, y sumar el total al centavo.')
      }
      const payload: Record<string, unknown> = {
        date: form.date,
        description: form.description,
        amount: form.amount,
        tax_rate: form.tax_rate,
        tax_treatment: form.tax_treatment,
        category_id: form.category_id,
        status: form.paid ? 'PAID' : 'PENDING',
      }
      if (form.contact_id) payload[config.contactField] = form.contact_id
      if (form.project_id) payload.project_id = form.project_id
      // Con tasa, el servidor calcula el importe sobre la base.
      if (form.retention_isr_rate) payload.retention_isr_rate = form.retention_isr_rate
      else if (form.retention_isr) payload.retention_isr = form.retention_isr
      if (form.retention_iva_rate) payload.retention_iva_rate = form.retention_iva_rate
      else if (form.retention_iva) payload.retention_iva = form.retention_iva
      if (form.financial_account_id) payload.financial_account_id = form.financial_account_id
      if (form.payment_method) payload.payment_method = form.payment_method
      if (form.business_unit_id) payload.business_unit_id = form.business_unit_id
      if (form.fiscal_entity_id) payload.fiscal_entity_id = form.fiscal_entity_id
      if (form.notes) payload.notes = form.notes
      if (config.kind === 'income') Object.assign(payload, cfdiCreatePayload(cfdi))
      if (split) {
        payload.lines = linesPayload(lines)
        // La categoría del encabezado la fija el servidor (la del renglón mayor).
        payload.category_id = form.category_id || lines[0].category_id
        delete payload.project_id
        delete payload.business_unit_id
      }
      // 202: alcanzó el umbral y espera autorización. El formulario se cierra igual.
      const response = await api.post<Operation>(config.endpoint, payload)
      if (handlePendingApproval(response)) {
        if (pendingFiles.length > 0 || xmlFile) {
          toast('Los adjuntos no se subieron: el gasto espera autorización. Súbelos cuando quede registrado.')
        }
        return false
      }
      if (xmlFile) {
        // La factura se liga ya creado el gasto: XML como adjunto y sus datos.
        try {
          const notes = await attachCfdi(response.data.id, xmlFile)
          if (notes.length > 0) toast(notes.join(' '))
        } catch (err) {
          toast(`El gasto se guardó, pero no se ligó la factura: ${errorMessage(err)}`, 'neg')
          return false
        }
      }
      // Los adjuntos necesitan el id del gasto: se suben ya creado. Si uno
      // falla, el gasto queda y el aviso dice cuál faltó.
      const failed: string[] = []
      for (const file of pendingFiles) {
        try {
          await uploadAttachment(response.data.id, file)
        } catch (err) {
          failed.push(`${file.name} (${errorMessage(err)})`)
        }
      }
      if (failed.length > 0) {
        toast(`El gasto se guardó, pero no se subió: ${failed.join('; ')}.`, 'neg')
        return false
      }
      return true
    },
    onSuccess: (saved) => {
      invalidate()
      closeModal()
      // Confirmación visible: el registro nuevo puede quedar fuera de la página o del filtro.
      if (saved) toast(config.kind === 'income' ? 'Ingreso registrado.' : 'Gasto registrado.', 'pos')
    },
    onError: (err) => setError(errorMessage(err)),
  })

  const payMutation = useMutation({
    mutationFn: async ({ id, accountId }: { id: string; accountId: string }) =>
      !handlePendingApproval(
        await api.post(`${config.endpoint}/${id}/pay`, { financial_account_id: accountId }),
      ),
    onSuccess: (paid) => {
      invalidate()
      if (paid) toast(config.kind === 'income' ? 'Cobro registrado.' : 'Pago registrado.', 'pos')
    },
    onError: (err) => toast(errorMessage(err), 'neg'),
  })

  const cancelMutation = useMutation({
    mutationFn: async ({ id, reason, when }: { id: string; reason: string; when: 'original' | 'today' }) => {
      await api.post(`${config.endpoint}/${id}/cancel`, { reason: reason.trim(), reversal_date: when })
    },
    onSuccess: () => {
      invalidate()
      closeCancel()
      toast('Operación cancelada.', 'pos')
    },
    onError: (err) => setError(errorMessage(err)),
  })

  function openCancel(item: Operation) {
    setError(null)
    setCancelReason('')
    setReversalDate('original')
    setCancelFor(item)
  }

  function closeCancel() {
    setCancelFor(null)
    setCancelReason('')
    setError(null)
  }

  function closeModal() {
    setModalOpen(false)
    setError(null)
    setPendingFiles([])
    setCfdi(EMPTY_CFDI)
    setXmlFile(null)
    setXmlNotes([])
    setLines([])
    setAccountProposed(false)
    setForm({
      date: today(),
      description: '',
      amount: '',
      category_id: '',
      project_id: '',
      retention_isr: '',
      retention_iva: '',
      retention_isr_rate: '',
      retention_iva_rate: '',
      tax_treatment: defaultTreatment(defaultTaxRate),
      contact_id: '',
      financial_account_id: '',
      payment_method: '',
      tax_rate: defaultTaxRate,
      paid: true,
      notes: '',
      ...EMPTY_DIMENSIONS,
    })
    if (searchParams.has('nuevo')) {
      searchParams.delete('nuevo')
      setSearchParams(searchParams, { replace: true })
    }
  }

  const items = data?.items ?? []
  // `?open=<id>` llega del buscador general (Ctrl K): abre el detalle de esa
  // operación, esté o no en la página cargada.
  const openId = searchParams.get('open')
  useEffect(() => {
    if (!openId || !data) return
    const params = new URLSearchParams(searchParams)
    params.delete('open')
    const found = items.find((item) => item.id === openId)
    if (found) {
      setDetailFor(found)
      setSearchParams(params, { replace: true })
      return
    }
    api
      .get<Operation>(`${config.endpoint}/${openId}`)
      .then((response) => setDetailFor(response.data))
      .catch(() => toast('Esa operación ya no existe.', 'neg'))
      .finally(() => setSearchParams(params, { replace: true }))
  }, [openId, data])
  const selection = useRowSelection(items)
  const selectedPending = selection.selectedItems.filter((item) => item.status === 'PENDING')

  async function batchPay() {
    // Un pago que alcanza el umbral responde 202: espera autorización, no se
    // pagó. Se cuenta aparte y se avisa una sola vez al final.
    const approvals = pendingApprovalCollector()
    const outcome = await runBatch(
      selectedPending,
      (item) => item.description,
      async (item) =>
        approvals.track(
          await api.post(`${config.endpoint}/${item.id}/pay`, {
            financial_account_id: batchAccountId,
          }),
        ),
      errorMessage,
    )
    approvals.notify()
    setBatchNoun(config.kind === 'income' ? 'cobradas' : 'pagadas')
    setBatchOutcome(outcome)
    setBatchPayOpen(false)
    selection.clear()
    invalidate()
  }

  // R2·HU-04: el lote puede ir más allá de la página: todos los que coinciden
  // con el filtro, hasta el máximo que acepta el servidor.
  const BULK_MAX = 500
  const total = data?.total ?? 0
  async function selectAllMatching() {
    setSelectingAll(true)
    try {
      const rows: Operation[] = []
      for (let start = 0; start < Math.min(total, BULK_MAX); start += 200) {
        const page = (
          await api.get<Page<Operation>>(config.endpoint, { params: { ...listParams, limit: 200, offset: start } })
        ).data
        rows.push(...page.items)
        if (page.items.length < 200) break
      }
      selection.selectItems(rows.slice(0, BULK_MAX))
    } catch (err) {
      toast(errorMessage(err), 'neg')
    } finally {
      setSelectingAll(false)
    }
  }

  async function batchAssignProject() {
    const outcome = await runBatch(
      selection.selectedItems,
      (item) => item.description,
      async (item) => {
        await api.patch(`${config.endpoint}/${item.id}`, {
          project_id: batchProjectId || null,
        })
      },
      errorMessage,
    )
    setBatchNoun('etiquetadas')
    setBatchOutcome(outcome)
    setBatchProjectOpen(false)
    selection.clear()
    invalidate()
    void queryClient.invalidateQueries({ queryKey: ['projects'] })
  }

  function exportSelection() {
    exportRowsCsv(
      `${config.noun}-seleccion.csv`,
      ['Fecha', 'Concepto', config.contactResource === 'customers' ? 'Cliente' : 'Proveedor', 'Categoría', 'Cuenta', 'Unidad', 'Contribuyente', 'Estado', 'Monto'],
      selection.selectedItems.map((item) => [
        item.date,
        item.description,
        contactName(config.contactField === 'customer_id' ? item.customer_id : item.vendor_id),
        categoryName(item.category_id),
        accountLabel(item.financial_account_id),
        item.business_unit_name ?? '',
        item.fiscal_entity_name ?? '',
        item.status,
        String(item.amount),
      ]),
    )
  }

  /** Acciones de una fila: las mismas en la tabla y en la tarjeta de teléfono. */
  function rowActions(item: Operation) {
    return (
      <>
        {config.kind === 'expense' ? (
          <Button
            variant="ghost"
            className={`!px-2 !py-1 text-xs ${item.attachments_count > 0 ? '!text-ink' : ''}`}
            aria-label={
              item.attachments_count > 0
                ? `Adjuntos de ${item.description} (${item.attachments_count})`
                : `Adjuntar ticket o factura a ${item.description}`
            }
            title={item.attachments_count > 0 ? 'Ver adjuntos' : 'Adjuntar ticket o factura'}
            onClick={() => setAttachmentsFor(item)}
          >
            <Paperclip className="h-3.5 w-3.5" />
            {item.attachments_count > 0 ? <span className="figures">{item.attachments_count}</span> : null}
          </Button>
        ) : null}
        {canWrite && item.status === 'PENDING' ? (
          <Button
            variant="secondary"
            className="!px-2.5 !py-1 text-xs"
            onClick={() => {
              const accountId = item.financial_account_id || (accounts?.length === 1 ? accounts[0].id : '')
              if (!accountId) {
                toast('Primero elige la cuenta: edita la operación o crea una cuenta de dinero.', 'neg')
                return
              }
              payMutation.mutate({ id: item.id, accountId })
            }}
          >
            {config.payAction}
          </Button>
        ) : canWrite && item.status === 'PAID' ? (
          // L3-7: corregir lo pagado o cobrado no exige cancelar; la acción se ve en la fila.
          <Button
            variant="ghost"
            className="!px-2 !py-1 text-xs"
            title="Corregir fecha, monto, cuenta, concepto o IVA sin cancelar"
            onClick={() => setDetailFor(item)}
          >
            Corregir
          </Button>
        ) : (
          <Button variant="ghost" className="!px-2 !py-1 text-xs" onClick={() => setDetailFor(item)}>
            Detalle
          </Button>
        )}
        <RowMenu
          label={`Más acciones de ${item.description}`}
          items={[
            ...(canWrite && item.status === 'PENDING' ? [{ label: 'Editar', onSelect: () => setDetailFor(item) }] : []),
            // La póliza vive en Contabilidad: Captura y Consulta no la ven (403).
            ...(item.status === 'PAID' && canAccounting
              ? [{ label: 'Ver póliza', onSelect: () => setEntryFor(item) }]
              : []),
            // Pendiente o ya pagada: el API cancela las dos; la pagada con reverso.
            ...(canWrite && item.status !== 'CANCELLED'
              ? [{ label: 'Cancelar…', onSelect: () => openCancel(item), danger: true }]
              : []),
          ]}
        />
      </>
    )
  }

  return (
    <div>
      {config.kind === 'expense' ? <ApprovalNotice /> : null}
      {futureCount > 0 && !reviewingFuture ? (
        <div
          className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-warn/40 bg-warn/10 px-4 py-2.5 text-sm"
          role="status"
        >
          <span>
            Hay <span className="figures font-semibold">{futureCount}</span>{' '}
            {futureCount === 1
              ? `${config.noun.slice(0, -1)} ${config.paidLabel.toLowerCase()}`
              : `${config.noun} ${config.paidLabel.toLowerCase()}s`}{' '}
            con fecha futura: lo ya {config.kind === 'income' ? 'cobrado' : 'pagado'} debe llevar la fecha en que ocurrió.
            {canWrite ? ' Corrígelo con la fecha real: el registro con fecha futura queda revertido.' : null}
          </span>
          {futureOnly && canWrite ? (
            <button
              type="button"
              onClick={() => setDetailFor(futureOnly)}
              className="text-xs font-medium text-accent underline"
            >
              Corregir fecha
            </button>
          ) : (
            <button
              type="button"
              onClick={() => {
                setStatusFilter('PAID')
                setFilters({ start: futureFrom, end: '' })
              }}
              className="text-xs font-medium text-accent underline"
            >
              Revisar y corregir
            </button>
          )}
        </div>
      ) : null}
      <PageHeader
        title={config.title}
        description={config.description}
        actions={
          <>
            <DownloadExcelButton
              path={`${config.endpoint}/export`}
              params={listParams}
              fallbackName={`${config.noun}.xlsx`}
            />
            {canWrite ? (
              <Button onClick={() => setModalOpen(true)}>+ {config.newLabel}</Button>
            ) : null}
          </>
        }
      >
        <div className="flex gap-2">
          {['', 'PENDING', 'PAID', 'CANCELLED'].map((status) => (
            <button
              key={status}
              type="button"
              onClick={() => {
                setStatusFilter(status)
                setOffset(0)
              }}
              className={`rounded-full px-3 py-1 text-xs font-medium transition-colors ${
                statusFilter === status
                  ? 'bg-accent text-on-accent'
                  : 'bg-surface text-muted hover:text-ink border border-border'
              }`}
            >
              {status === ''
                ? 'Todos'
                : status === 'PENDING'
                  ? 'Pendientes'
                  : status === 'PAID'
                    ? config.paidLabel + 's'
                    : 'Cancelados'}
            </button>
          ))}
        </div>

        <div className="mt-3 flex flex-wrap items-center gap-2">
          {/* R2·HU-21: la búsqueda siempre a la vista, no dentro de "Filtros". */}
          <input
            type="search"
            aria-label={`Buscar ${config.kind === 'income' ? 'ingresos' : 'gastos'}`}
            placeholder={
              config.kind === 'income'
                ? 'Buscar por concepto, notas, referencia, cliente o monto'
                : 'Buscar por concepto, notas, referencia, proveedor o monto'
            }
            value={filters.q}
            onChange={(event) => setFilters({ q: event.target.value })}
            className="w-full rounded-lg border border-border bg-surface px-3 py-1.5 text-sm sm:w-72"
          />
          <FilterToggle
            count={activeFilterCount}
            open={filtersOpen}
            onToggle={() => setFiltersOpen(!filtersOpen)}
          />
          {/* Chips: lo aplicado se ve y se quita sin abrir el panel. */}
          {filters.start || filters.end ? (
            <FilterChip
              label={`${filters.start ? formatDate(filters.start) : '…'} → ${filters.end ? formatDate(filters.end) : '…'}`}
              onRemove={() => setFilters({ start: '', end: '' })}
            />
          ) : null}
          {filters.project_id ? (
            <FilterChip
              label={
                (projects ?? []).find((project) => project.id === filters.project_id)?.name ??
                'Proyecto'
              }
              onRemove={() => setFilters({ project_id: '' })}
            />
          ) : null}
          {filters.non_deductible ? (
            <FilterChip
              label="Sólo no deducibles"
              onRemove={() => setFilters({ non_deductible: false })}
            />
          ) : null}
          {filters.excluded_only ? (
            <FilterChip
              label="Sólo excluidos de ventas"
              onRemove={() => setFilters({ excluded_only: false })}
            />
          ) : null}
          <DimensionChips value={filters} onChange={setFilters} />
          <FineFilterChips
            value={filters}
            onChange={setFilters}
            categories={allCategories}
            contacts={contacts}
          />
          <VendorFilterChips value={filters} onChange={setFilters} vendors={contacts} />
          {hasFilters ? (
            <button
              type="button"
              onClick={() => {
                setFiltersState(emptyFilters)
                setOffset(0)
              }}
              className="text-xs text-muted underline hover:text-ink"
            >
              Limpiar todo
            </button>
          ) : null}
        </div>

        {filtersOpen ? (
          <div className="mt-2 flex flex-wrap items-end gap-2 rounded-xl border border-border bg-surface px-3 py-2.5">
            <div className="flex items-center gap-1.5 text-xs text-muted">
              <span>Del</span>
              <DateInput
                aria-label="Desde"
                value={filters.start}
                onChange={(event) => setFilters({ start: event.target.value })}
                className="rounded-lg border border-border bg-surface px-2 py-1.5 text-sm text-ink"
              />
              <span>al</span>
              <DateInput
                aria-label="Hasta"
                value={filters.end}
                onChange={(event) => setFilters({ end: event.target.value })}
                className="rounded-lg border border-border bg-surface px-2 py-1.5 text-sm text-ink"
              />
            </div>
            {(projects ?? []).length > 0 ? (
              <select
                value={filters.project_id}
                onChange={(event) => setFilters({ project_id: event.target.value })}
                className="rounded-lg border border-border bg-surface px-2 py-1.5 text-sm"
              >
                <option value="">Todos los proyectos</option>
                {(projects ?? []).map((project) => (
                  <option key={project.id} value={project.id}>
                    {project.name}
                  </option>
                ))}
              </select>
            ) : null}
            <DimensionFilterSelects value={filters} onChange={setFilters} />
            {/* R2·HU-08: en Gastos, varios proveedores a la vez y por grupo. */}
            {config.kind === 'expense' ? (
              <VendorFilterSelect value={filters} onChange={setFilters} vendors={contacts} />
            ) : null}
            {config.kind === 'expense' ? (
              <label className="flex cursor-pointer items-center gap-1.5 text-sm">
                <input
                  type="checkbox"
                  checked={filters.non_deductible}
                  onChange={(event) => setFilters({ non_deductible: event.target.checked })}
                  className="h-4 w-4 accent-[hsl(var(--accent))]"
                />
                Sólo no deducibles
              </label>
            ) : null}
            {config.kind === 'income' ? (
              <label className="flex cursor-pointer items-center gap-1.5 text-sm">
                <input
                  type="checkbox"
                  checked={filters.excluded_only}
                  onChange={(event) => setFilters({ excluded_only: event.target.checked })}
                  className="h-4 w-4 accent-[hsl(var(--accent))]"
                />
                Sólo excluidos de ventas
              </label>
            ) : null}
            <button
              type="button"
              onClick={() => setMoreOpen(!showMore)}
              aria-expanded={showMore}
              className="text-xs font-medium text-muted underline hover:text-ink"
            >
              {showMore ? 'Menos filtros ▴' : 'Más filtros ▾'}
            </button>
            {showMore ? (
              <div className="flex w-full flex-wrap items-center gap-2 border-t border-border pt-2">
                <FineFilterSelects
                  value={filters}
                  onChange={setFilters}
                  categories={allCategories}
                  contacts={config.kind === 'income' ? contacts : undefined}
                  contactPlaceholder={
                    config.kind === 'income' ? 'Todos los clientes' : 'Todos los proveedores'
                  }
                  treatments
                />
              </div>
            ) : null}
          </div>
        ) : null}
      </PageHeader>

      {/* Llega desde Inicio o del reporte de IVA: decir cómo resolverlo rápido. */}
      {filters.tax_treatment === 'UNCLASSIFIED' && canWrite && items.length > 0 ? (
        <div className="panel mb-4 border-accent/30 bg-accent-soft/40 px-4 py-3 text-sm text-ink-soft">
          <span className="font-medium text-ink">Estas operaciones tienen el IVA sin clasificar.</span>{' '}
          Para resolver varias a la vez, márcalas y usa «Corregir en lote» → Tratamiento de IVA.
        </div>
      ) : null}

      {isLoading ? (
        <TableSkeleton columns={7} />
      ) : items.length === 0 ? (
        hasFilters ? (
          <EmptyState
            title="Nada coincide con lo que buscas"
            message="Prueba con otro concepto o amplía el rango de fechas."
            action={
              <Button
                variant="secondary"
                onClick={() => {
                  setFiltersState(emptyFilters)
                  setOffset(0)
                }}
              >
                Limpiar filtros
              </Button>
            }
          />
        ) : (
          <EmptyState
            title={config.emptyTitle}
            message={config.emptyMessage}
            action={
              canWrite ? <Button onClick={() => setModalOpen(true)}>{config.newLabel}</Button> : undefined
            }
          />
        )
      ) : (
        <>
        <BatchNotice outcome={batchOutcome} noun={batchNoun} onClose={() => setBatchOutcome(null)} />
        <BatchBar
          count={selection.selected.size}
          onClear={selection.clear}
          total={selection.sumSelected((item) => item.amount)}
        >
          {canWrite && selectedPending.length > 0 ? (
            <Button
              variant="secondary"
              className="!px-2.5 !py-1 text-xs"
              onClick={() => {
                setBatchAccountId(accounts?.length === 1 ? accounts[0].id : '')
                setBatchPayOpen(true)
              }}
            >
              {config.payAction} ({selectedPending.length})
            </Button>
          ) : null}
          {canWrite && (projects ?? []).length > 0 ? (
            <Button
              variant="secondary"
              className="!px-2.5 !py-1 text-xs"
              onClick={() => setBatchProjectOpen(true)}
            >
              Asignar proyecto
            </Button>
          ) : null}
          {canWrite ? (
            <Button variant="secondary" className="!px-2.5 !py-1 text-xs" onClick={() => setBulkOpen(true)}>
              Corregir en lote
            </Button>
          ) : null}
          {selection.allOnPage && total > selection.selected.size ? (
            <Button
              variant="ghost"
              className="!px-2 !py-1 text-xs"
              disabled={selectingAll}
              onClick={() => void selectAllMatching()}
            >
              {selectingAll
                ? 'Seleccionando…'
                : total > BULK_MAX
                  ? `Seleccionar los primeros ${BULK_MAX} de ${total}`
                  : `Seleccionar los ${total} que coinciden`}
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
            <SortableHeader key="f" field="date" label="Fecha" sort={sort} onSort={setSort} />,
            'Concepto',
            config.contactResource === 'customers' ? 'Cliente' : 'Proveedor',
            'Categoría',
            config.kind === 'income' ? 'Entró a' : 'Se pagó con',
            // La columna sólo existe si la empresa tiene unidades.
            ...(hasUnits ? ['Unidad'] : []),
            'Estado',
            <span key="m" className="block text-right">
              <SortableHeader field="amount" label="Monto" sort={sort} onSort={setSort} align="right" />
            </span>,
            '',
          ]}
          secondary={hasUnits ? [4, 5, 6, 7] : [4, 5, 6]}
          footer={<TableFooter page={data!} onOffsetChange={setOffset} noun={config.noun} />}
          cards={items.map((item) => {
            const contact = contactName(config.contactField === 'customer_id' ? item.customer_id : item.vendor_id)
            return (
              <CardRow
                key={item.id}
                selected={selection.selected.has(item.id)}
                leading={
                  <RowCheckbox
                    checked={selection.selected.has(item.id)}
                    onChange={() => selection.toggle(item.id)}
                    label={`Seleccionar ${item.description}`}
                  />
                }
                onOpen={() => setDetailFor(item)}
                title={
                  <>
                    {item.description}
                    {item.notes ? (
                      <span className="block truncate text-xs font-normal text-muted" title={item.notes}>
                        {item.notes}
                      </span>
                    ) : null}
                  </>
                }
                figure={<Money value={item.amount} tone={item.status === 'CANCELLED' ? 'muted' : 'ink'} />}
                meta={
                  <>
                    <span className="figures">{formatDate(item.date)}</span>
                    {contact !== '—' ? <span className="truncate">· {contact}</span> : null}
                    {hasUnits && item.business_unit_name ? (
                      <span className="truncate">· {item.business_unit_name}</span>
                    ) : null}
                    <StatusBadge status={item.status} paidLabel={config.paidLabel} />
                    {item.exclude_from_revenue ? (
                      <span className="rounded-full bg-surface-2 px-1.5 py-0.5 text-[11px] font-medium text-muted">
                        Excluido de ventas
                      </span>
                    ) : null}
                    {item.deductibility_warning ? (
                      <span className="rounded-full bg-warn/10 px-1.5 py-0.5 text-[11px] font-medium text-warn">
                        No deducible
                      </span>
                    ) : null}
                  </>
                }
                actions={rowActions(item)}
              />
            )
          })}
        >
          {items.map((item) => (
            <tr
              key={item.id}
              className={`hover:bg-surface-2/50 ${selection.selected.has(item.id) ? 'bg-accent-soft/40' : ''}`}
            >
              <td className="w-10 px-3 py-2.5">
                <RowCheckbox
                  checked={selection.selected.has(item.id)}
                  onChange={() => selection.toggle(item.id)}
                  label={`Seleccionar ${item.description}`}
                />
              </td>
              <td className="whitespace-nowrap px-3 py-2.5 text-muted">{formatDate(item.date)}</td>
              <td className="min-w-[8rem] px-3 py-2.5 font-medium">
                {item.description}
                {item.deductibility_warning ? (
                  <span
                    className="ml-2 inline-block cursor-help whitespace-nowrap rounded-full bg-warn/10 px-1.5 py-0.5 align-[1px] text-[11px] font-medium text-warn"
                    title={item.deductibility_warning}
                  >
                    No deducible
                  </span>
                ) : null}
                {item.notes ? (
                  <span className="block max-w-xs truncate text-xs font-normal text-muted" title={item.notes}>
                    {item.notes}
                  </span>
                ) : null}
              </td>
              <td className="px-3 py-2.5 text-muted">
                {contactName(config.contactField === 'customer_id' ? item.customer_id : item.vendor_id)}
              </td>
              <td className="px-3 py-2.5 text-muted">{categoryName(item.category_id)}</td>
              {/* Con qué se movió el dinero: es la pregunta que da origen a Atlas Financials. */}
              <td className="max-w-[10rem] px-3 py-2.5 text-muted">
                <span className="block truncate" title={accountLabel(item.financial_account_id)}>
                  {accountLabel(item.financial_account_id)}
                </span>
              </td>
              {hasUnits ? (
                <td className="max-w-[9rem] px-3 py-2.5 text-muted">
                  <span className="block truncate" title={item.business_unit_name ?? undefined}>
                    {item.business_unit_name ?? '—'}
                  </span>
                </td>
              ) : null}
              <td className="px-3 py-2.5">
                <StatusBadge status={item.status} paidLabel={config.paidLabel} />
                {item.exclude_from_revenue ? (
                  <span className="ml-1 rounded-full bg-surface-2 px-1.5 py-0.5 text-[11px] font-medium text-muted">
                    Excluido de ventas
                  </span>
                ) : null}
              </td>
              <td className="px-3 py-2.5 text-right">
                {/* Sin color: en una lista donde todo es ingreso (o todo gasto), pintar
                    cada cifra no informa. El estado ya lo dice la insignia. */}
                <Money value={item.amount} tone={item.status === 'CANCELLED' ? 'muted' : 'ink'} />
              </td>
              <td className="px-3 py-2.5 text-right">
                <div className="flex justify-end gap-1.5">{rowActions(item)}</div>
              </td>
            </tr>
          ))}
        </Table>
        </>
      )}

      <Modal
        title={`${config.payAction} en lote`}
        open={batchPayOpen}
        onClose={() => setBatchPayOpen(false)}
      >
        <form
          onSubmit={(event) => {
            event.preventDefault()
            void batchPay()
          }}
          className="space-y-3"
        >
          <p className="text-sm text-muted">
            Se aplicará a {selectedPending.length} operación
            {selectedPending.length === 1 ? '' : 'es'} pendiente
            {selectedPending.length === 1 ? '' : 's'}. Si alguna falla, verás cuál y por qué.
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
            <Button variant="ghost" onClick={() => setBatchPayOpen(false)}>
              Cancelar
            </Button>
            <Button type="submit">{config.payAction}</Button>
          </div>
        </form>
      </Modal>

      <Modal
        title="Asignar proyecto en lote"
        open={batchProjectOpen}
        onClose={() => setBatchProjectOpen(false)}
      >
        <form
          onSubmit={(event) => {
            event.preventDefault()
            void batchAssignProject()
          }}
          className="space-y-3"
        >
          <p className="text-sm text-muted">
            Etiqueta {selection.selected.size} operación
            {selection.selected.size === 1 ? '' : 'es'}. No cambia la contabilidad: es la
            dimensión analítica.
          </p>
          <SelectInput
            label="Proyecto"
            placeholder="Sin proyecto (quitar etiqueta)"
            options={(projects ?? []).map((project) => ({
              value: project.id,
              label: project.name,
            }))}
            value={batchProjectId}
            onChange={(event) => setBatchProjectId(event.target.value)}
          />
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setBatchProjectOpen(false)}>
              Cancelar
            </Button>
            <Button type="submit">Asignar</Button>
          </div>
        </form>
      </Modal>

      <Modal
        title={`Adjuntos · ${attachmentsFor?.description ?? ''}`}
        open={attachmentsFor !== null}
        onClose={() => setAttachmentsFor(null)}
      >
        {attachmentsFor ? <AttachmentsPanel expenseId={attachmentsFor.id} /> : null}
      </Modal>
      <Modal
        title={`Cancelar ${config.kind === 'income' ? 'ingreso' : 'gasto'} · ${cancelFor?.description ?? ''}`}
        open={cancelFor !== null}
        onClose={closeCancel}
      >
        {cancelFor ? (
          <form
            onSubmit={(event) => {
              event.preventDefault()
              setError(null)
              cancelMutation.mutate({ id: cancelFor.id, reason: cancelReason, when: reversalDate })
            }}
            className="space-y-3"
          >
            {cancelFor.status === 'PAID' ? (
              <div className="rounded-lg border border-warn/40 bg-warn/10 px-3 py-2.5 text-sm">
                <p className="font-medium">
                  Ya movió dinero: se registra un reverso{' '}
                  {reversalDate === 'original' ? `con su fecha original (${formatDate(cancelFor.date)})` : 'con fecha de hoy'}.
                </p>
                <p className="mt-1 text-muted">
                  {config.kind === 'income' ? (
                    <>
                      Los <span className="figures">{formatMoney(cancelFor.amount)}</span> salen de{' '}
                      {accountLabel(cancelFor.financial_account_id)}: el saldo queda como si este cobro no
                      hubiera entrado.
                    </>
                  ) : (
                    <>
                      Los <span className="figures">{formatMoney(cancelFor.amount)}</span> regresan a{' '}
                      {accountLabel(cancelFor.financial_account_id)}: el saldo queda como si este pago no
                      hubiera salido.
                    </>
                  )}{' '}
                  Nada se borra: la operación original y su reverso quedan en el historial.
                </p>
              </div>
            ) : null}
            {cancelFor.status === 'PAID' ? (
              <SelectInput
                label="¿En qué fecha va el reverso?"
                hint="En la fecha original, el mes de la operación queda como si no hubiera ocurrido (ese mes debe estar abierto). Hoy, el reverso cae en este mes."
                options={[
                  { value: 'original', label: `En su fecha original (${formatDate(cancelFor.date)})` },
                  { value: 'today', label: 'Hoy' },
                ]}
                value={reversalDate}
                onChange={(event) => setReversalDate(event.target.value as 'original' | 'today')}
              />
            ) : (
              <p className="text-sm text-muted">
                Todavía no movió dinero: sólo deja de estar pendiente. Queda en el historial.
              </p>
            )}
            <TextInput
              label="¿Por qué la cancelas?"
              hint="Queda en el historial junto con quién la canceló."
              required
              minLength={3}
              maxLength={500}
              value={cancelReason}
              onChange={(event) => setCancelReason(event.target.value)}
            />
            {error ? <p className="text-sm text-neg">{error}</p> : null}
            <div className="flex justify-end gap-2">
              <Button variant="ghost" onClick={closeCancel}>
                No cancelar
              </Button>
              <Button type="submit" disabled={cancelMutation.isPending}>
                {cancelMutation.isPending
                  ? 'Cancelando…'
                  : cancelFor.status === 'PAID'
                    ? 'Cancelar y revertir'
                    : 'Cancelar operación'}
              </Button>
            </div>
          </form>
        ) : null}
      </Modal>

      <BulkCorrectionModal
        open={bulkOpen}
        kind={config.kind}
        ids={[...selection.selected]}
        categories={categories ?? []}
        contacts={contacts ?? []}
        projects={projects ?? []}
        onClose={() => setBulkOpen(false)}
        onApplied={() => {
          selection.clear()
          invalidate()
        }}
      />

      <OperationDetailModal
        operation={detailFor ? (items.find((item) => item.id === detailFor.id) ?? detailFor) : null}
        canWrite={canWrite}
        endpoint={config.endpoint}
        paidLabel={config.paidLabel}
        accountLabel={config.kind === 'income' ? 'Cuenta donde entra' : 'Cuenta con la que se paga'}
        categories={allCategories ?? []}
        accounts={accounts ?? []}
        categoryName={categoryName}
        accountName={accountLabel}
        onClose={() => setDetailFor(null)}
        onSaved={invalidate}
        customers={config.kind === 'income' ? (contacts ?? []) : undefined}
        paidCorrections
      />

      <JournalEntryModal
        sourceType={config.kind === 'income' ? 'income' : 'expense'}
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
          {config.kind === 'expense' ? (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <CfdiXmlButton
                  onError={setError}
                  onRead={(proposal, file) => {
                    setError(null)
                    setXmlFile(file)
                    setXmlNotes([
                      ...(proposal.vendor_is_new
                        ? [`${proposal.vendor_name} (${proposal.issuer_rfc}) se dará de alta como proveedor al guardar.`]
                        : []),
                      ...proposal.warnings,
                    ])
                    const isr = Number(proposal.retention_isr) > 0 ? proposal.retention_isr : ''
                    const iva = Number(proposal.retention_iva) > 0 ? proposal.retention_iva : ''
                    setForm((current) => ({
                      ...current,
                      date: proposal.date,
                      description: proposal.description,
                      amount: proposal.amount,
                      tax_rate: proposal.tax_rate,
                      tax_treatment: defaultTreatment(proposal.tax_rate),
                      retention_isr: isr,
                      retention_iva: iva,
                      retention_isr_rate: '',
                      retention_iva_rate: '',
                      contact_id: proposal.vendor_id ?? current.contact_id,
                    }))
                    setLines(
                      proposal.lines.length > 1
                        ? proposal.lines.map((line) => ({
                            ...emptyLine(form.category_id),
                            description: line.description ?? '',
                            amount: line.amount,
                          }))
                        : [],
                    )
                  }}
                />
                {xmlFile ? (
                  <span className="text-xs text-muted">
                    {xmlFile.name} · se guarda como adjunto del gasto
                  </span>
                ) : (
                  <span className="text-xs text-muted">Llena el gasto con el XML de la factura.</span>
                )}
              </div>
              {xmlNotes.length > 0 ? (
                <ul className="space-y-1 rounded-lg border border-warn/40 bg-warn/10 p-2 text-xs">
                  {xmlNotes.map((note) => (
                    <li key={note}>{note}</li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}
          <div className="grid grid-cols-2 gap-4">
            <TextInput
              label="Fecha"
              type="date"
              required
              // Lo pagado ya ocurrió: no puede tener fecha futura (lo pendiente sí).
              max={form.paid ? today() : undefined}
              value={form.date}
              onChange={(event) => setForm({ ...form, date: event.target.value })}
            />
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
          </div>
          <TaxSelect
            total={form.amount}
            rate={form.tax_rate}
            treatment={form.tax_treatment}
            onRateChange={(rate) => setForm({ ...form, tax_rate: rate })}
            onTaxChange={(rate, treatment) => setForm({ ...form, tax_rate: rate, tax_treatment: treatment })}
          />
          <TextInput
            label="Concepto"
            required
            placeholder={config.kind === 'income' ? 'Venta de mostrador' : 'Renta del local'}
            value={form.description}
            onChange={(event) => setForm({ ...form, description: event.target.value })}
          />
          <div className="grid grid-cols-2 gap-4">
            {lines.length > 0 ? (
              <div className="space-y-1 text-sm">
                <p className="text-muted">Categoría</p>
                <p>Por renglón</p>
              </div>
            ) : (
              <SelectInput
                label="Categoría"
                required
                placeholder="Elige una"
                options={categoryOptions(categories)}
                value={form.category_id}
                onChange={(event) => setForm({ ...form, category_id: event.target.value })}
              />
            )}
            <SelectInput
              label={config.contactLabel}
              placeholder="Sin asignar"
              options={(contacts ?? []).map((contact) => ({ value: contact.id, label: contact.name }))}
              value={form.contact_id}
              onChange={(event) => {
                if (config.kind === 'income') {
                  const find = (id: string) => (contacts ?? []).find((contact) => contact.id === id)
                  setCfdi(withCustomerDefault(cfdi, find(form.contact_id), find(event.target.value)))
                }
                setForm({ ...form, contact_id: event.target.value })
              }}
            />
          </div>
          {config.kind === 'expense' ? (
            <PayableMatchNotice vendorId={form.contact_id} amount={form.amount} />
          ) : null}
          {config.kind === 'expense' ? (
            <details className="rounded-lg border border-border bg-surface-2/40 px-3 py-2">
              <summary className="cursor-pointer text-sm text-muted">
                ¿Le retienes impuestos al proveedor?
              </summary>
              <p className="mt-2 text-xs text-muted">
                Honorarios y arrendamiento a personas físicas retienen ISR e IVA. Lo retenido no
                se le paga al proveedor: se lo entregas al SAT.
              </p>
              <div className="mt-2 grid gap-3 sm:grid-cols-2">
                <div className="space-y-2">
                  <SelectInput
                    label="ISR retenido"
                    placeholder="Capturar importe"
                    options={ISR_RETENTION_RATES}
                    value={form.retention_isr_rate}
                    onChange={(event) => setForm({ ...form, retention_isr_rate: event.target.value })}
                  />
                  {form.retention_isr_rate ? (
                    <p className="text-xs text-muted">
                      <span className="figures text-ink">{formatMoney(retentionIsr)}</span> sobre la base
                    </p>
                  ) : (
                    <TextInput
                      label="Importe de ISR"
                      type="number"
                      step="0.01"
                      placeholder="0.00"
                      value={form.retention_isr}
                      onChange={(event) => setForm({ ...form, retention_isr: event.target.value })}
                    />
                  )}
                </div>
                <div className="space-y-2">
                  <SelectInput
                    label="IVA retenido"
                    placeholder="Capturar importe"
                    options={IVA_RETENTION_RATES}
                    value={form.retention_iva_rate}
                    onChange={(event) => setForm({ ...form, retention_iva_rate: event.target.value })}
                  />
                  {form.retention_iva_rate ? (
                    <p className="text-xs text-muted">
                      <span className="figures text-ink">{formatMoney(retentionIva)}</span> sobre la base
                    </p>
                  ) : (
                    <TextInput
                      label="Importe de IVA"
                      type="number"
                      step="0.01"
                      placeholder="0.00"
                      value={form.retention_iva}
                      onChange={(event) => setForm({ ...form, retention_iva: event.target.value })}
                    />
                  )}
                </div>
              </div>
              {retentionTotal > 0 ? (
                <p className="mt-2 text-xs">
                  Al proveedor le llegan{' '}
                  <span className="figures font-medium">
                    {formatMoney(Math.max(Number(form.amount || 0) - retentionTotal, 0))}
                  </span>{' '}
                  y le debes {formatMoney(retentionTotal)} al SAT.
                </p>
              ) : null}
            </details>
          ) : null}
          {(projects ?? []).length > 0 && lines.length === 0 ? (
            <SelectInput
              label="Proyecto (opcional)"
              placeholder="Sin proyecto"
              options={(projects ?? []).map((project) => ({
                value: project.id,
                label: project.name,
              }))}
              value={form.project_id}
              onChange={(event) => setForm({ ...form, project_id: event.target.value })}
            />
          ) : null}
          {config.kind === 'expense' ? (
            lines.length > 0 ? (
              <div className="space-y-2">
                <ExpenseLinesEditor
                  lines={lines}
                  onChange={setLines}
                  total={form.amount}
                  taxRate={form.tax_rate}
                  categoryChoices={categoryOptions(categories)}
                  projects={projects ?? []}
                />
                <Button variant="ghost" onClick={() => setLines([])}>
                  No repartir: una sola categoría y unidad
                </Button>
              </div>
            ) : (
              <Button
                variant="secondary"
                onClick={() =>
                  setLines([
                    {
                      ...emptyLine(form.category_id),
                      amount: form.amount,
                      business_unit_id: form.business_unit_id,
                      project_id: form.project_id,
                    },
                    emptyLine(form.category_id),
                  ])
                }
              >
                Repartir en renglones
              </Button>
            )
          ) : null}
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={form.paid}
              onChange={(event) => setForm({ ...form, paid: event.target.checked })}
              className="h-4 w-4 accent-[hsl(var(--accent))]"
            />
            {config.kind === 'income' ? 'Ya me pagaron' : 'Ya lo pagué'}
          </label>
          {form.paid && config.kind === 'income' ? (
            // Con terminal, tarjeta y liga caen al procesador (no están en el
            // banco todavía). La cuenta se puede cambiar después.
            <SelectInput
              label="¿Cómo te pagaron?"
              placeholder="Elige cómo"
              options={INCOME_PAYMENT_OPTIONS}
              value={form.payment_method}
              onChange={(event) => {
                const method = event.target.value
                const isCard = Boolean(processor) && PROCESSOR_METHODS.has(method)
                setForm({
                  ...form,
                  payment_method: method,
                  financial_account_id: isCard && processor ? processor.id : form.financial_account_id,
                  business_unit_id:
                    isCard && processor ? processor.business_unit_id ?? form.business_unit_id : form.business_unit_id,
                })
              }}
            />
          ) : null}
          {form.paid && config.kind === 'expense' ? (
            <SelectInput
              label="¿Cómo lo pagaste?"
              placeholder="Elige cómo"
              options={PAYMENT_OPTIONS}
              value={form.payment_method}
              onChange={(event) => {
                const method = event.target.value
                const wasProposed = accountProposed && form.financial_account_id === centralCash?.id
                let accountId = form.financial_account_id
                let proposed = wasProposed
                if (method === 'EFECTIVO' && centralCash && (!accountId || wasProposed)) {
                  accountId = centralCash.id
                  proposed = true
                } else if (method !== 'EFECTIVO' && wasProposed) {
                  // La propuesta era por el efectivo: con otro método, que elija.
                  accountId = ''
                  proposed = false
                }
                setAccountProposed(proposed)
                setForm({ ...form, payment_method: method, financial_account_id: accountId })
              }}
            />
          ) : null}
          {form.paid ? (
            <SelectInput
              label={config.accountLabel}
              required
              placeholder="Elige la cuenta"
              hint={
                accountProposed && centralCash && form.financial_account_id === centralCash.id
                  ? `Se propone ${centralCash.name} para pagos en efectivo; puedes elegir otra.`
                  : undefined
              }
              options={(accounts ?? [])
                .filter((account) => account.active)
                .map((account) => ({ value: account.id, label: account.name }))}
              value={form.financial_account_id}
              onChange={(event) => {
                // La unidad se preselecciona con la de la caja elegida; se puede
                // cambiar después (un gasto de Morelos pagado desde la central).
                const account = (accounts ?? []).find((item) => item.id === event.target.value)
                setAccountProposed(false)
                setForm({
                  ...form,
                  financial_account_id: event.target.value,
                  business_unit_id: account?.business_unit_id ?? form.business_unit_id,
                })
              }}
            />
          ) : null}
          <DimensionSelects
            value={form}
            onChange={(next) => setForm({ ...form, ...next })}
            unitHint={
              lines.length > 0
                ? 'Repartido: cuenta la unidad de cada renglón.'
                : form.paid
                  ? 'Si no eliges, se toma la de la cuenta.'
                  : undefined
            }
          />
          <TextInput
            label="Notas (opcional)"
            placeholder="Opcional"
            value={form.notes}
            onChange={(event) => setForm({ ...form, notes: event.target.value })}
          />
          {config.kind === 'income' ? (
            <CfdiFields
              title="Datos para la factura (opcional)"
              value={cfdi}
              onChange={setCfdi}
              customer={(contacts ?? []).find((contact) => contact.id === form.contact_id)}
            />
          ) : null}
          {config.kind === 'expense' ? (
            <PendingAttachments files={pendingFiles} onChange={setPendingFiles} />
          ) : null}
          {error ? <p className="text-sm text-neg">{error}</p> : null}
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="ghost" onClick={closeModal}>
              Cancelar
            </Button>
            <Button type="submit" disabled={createMutation.isPending}>
              {createMutation.isPending
                ? pendingFiles.length > 0
                  ? 'Guardando y subiendo…'
                  : 'Guardando…'
                : 'Guardar'}
            </Button>
          </div>
        </form>
      </Modal>
    </div>
  )
}
