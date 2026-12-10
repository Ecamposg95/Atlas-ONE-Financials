/** Importar: el reporte de ventas de Toronja o un Excel/CSV de ingresos, gastos,
 *  efectivo, cuentas por pagar, préstamos o cortes de caja. Los tipos de archivo
 *  y sus campos vienen de `GET /api/imports/kinds`. Antes de registrar nada se ve
 *  qué entra, qué está mal y qué ya estaba; confirmar crea todo o nada. */

import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Banknote, Download, FileSpreadsheet, FileText, HandCoins, Receipt, TrendingDown, TrendingUp, Upload, Wallet } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { SelectInput } from '@/components/ui/Field'
import { PageHeader } from '@/components/ui/PageHeader'
import { TableFooter } from '@/components/ui/Pagination'
import { Segmented } from '@/components/ui/Segmented'
import { Card, Table } from '@/components/ui/Table'
import { categoryOptions } from '@/lib/categories'
import { formatDate, formatMoney } from '@/lib/format'
import { useAccounts, useCategories, useDimensions } from '@/lib/hooks'
import type { ImportBatch, ImportBatchDetail, ImportKind, ImportKindInfo, ImportRow, ImportRowStatus, Page } from '@/types/api'
import { NO_PERMISSION, usePermissions } from '@/lib/permissions'
import { confirmDialog } from '@/stores/dialogStore'

const PAGE_SIZE = 50

/** Lo visual de cada tipo; nombre, descripción y campos llegan de la API. */
const KIND_UI: Record<ImportKind, { label: string; description: string; icon: LucideIcon; accept: string }> = {
  TORONJA: {
    label: 'Ventas de Toronja',
    description: 'El reporte de ventas que exporta Toronja (.xls). Cada ticket cae en su unidad y su forma de pago.',
    icon: Receipt,
    accept: '.xls,.html,.htm',
  },
  INCOMES: {
    label: 'Ingresos',
    description: 'Un Excel o CSV con lo que cobraste: fecha, concepto, monto y, si quieres, categoría y cuenta.',
    icon: TrendingUp,
    accept: '.csv,.xlsx,.txt',
  },
  EXPENSES: {
    label: 'Gastos',
    description: 'Un Excel o CSV con lo que pagaste: fecha, concepto, monto y, si quieres, categoría y cuenta.',
    icon: TrendingDown,
    accept: '.csv,.xlsx,.txt',
  },
  CASH: {
    label: 'Efectivo',
    description: 'El control de caja en Excel: entradas y salidas, o una sola columna con signo.',
    icon: Wallet,
    accept: '.csv,.xlsx,.txt',
  },
  PAYABLES: {
    label: 'Por pagar',
    description: 'Facturas por pagar con su proveedor. Lo anterior al corte entra con la apertura.',
    icon: FileText,
    accept: '.csv,.xlsx,.txt',
  },
  LOANS: {
    label: 'Préstamos',
    description: 'Créditos con acreedor, monto, fecha, plazo y tasa.',
    icon: HandCoins,
    accept: '.csv,.xlsx,.txt',
  },
  CASH_CUTS: {
    label: 'Cortes de caja',
    description: 'Los cortes del día en lote: caja, fecha, contado y lo entregado.',
    icon: Banknote,
    accept: '.csv,.xlsx,.txt',
  },
}
const KIND_ORDER = Object.keys(KIND_UI) as ImportKind[]

function kindLabel(kind: ImportKind, kinds?: ImportKindInfo[]): string {
  return kinds?.find((k) => k.code === kind)?.label ?? KIND_UI[kind]?.label ?? kind
}

/** Los tipos de archivo que entiende el servidor, con sus campos y etiquetas. */
function useImportKinds() {
  return useQuery({
    queryKey: ['imports', 'kinds'],
    queryFn: async () => (await api.get<ImportKindInfo[]>('/imports/kinds')).data,
    staleTime: 60 * 60 * 1000,
  })
}

/** Plantilla CSV del tipo: una columna por campo, con su nombre en español. */
function downloadTemplate(kind: ImportKindInfo) {
  const escape = (value: string) => (/[",\n]/.test(value) ? `"${value.replace(/"/g, '""')}"` : value)
  const header = kind.fields.map((field) => escape(field.label)).join(',')
  // BOM para que Excel abra bien los acentos.
  const blob = new Blob(['\ufeff' + header + '\n'], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `plantilla-${kind.label.toLowerCase().replace(/\s+/g, '-')}.csv`
  link.click()
  URL.revokeObjectURL(url)
}

const ROW_STATUS: Record<ImportRowStatus, { label: string; className: string }> = {
  OK: { label: 'Se creará', className: 'bg-pos/10 text-pos' },
  CREATED: { label: 'Creada', className: 'bg-pos/10 text-pos' },
  ERROR: { label: 'Error', className: 'bg-neg/10 text-neg' },
  DUPLICATE: { label: 'Duplicada', className: 'bg-warn/10 text-warn' },
  SKIPPED: { label: 'Omitida', className: 'bg-muted/10 text-muted' },
}
const BATCH_STATUS: Record<string, string> = { PREVIEW: 'Vista previa', CONFIRMED: 'Importada', DISCARDED: 'Descartada' }

function RowStatus({ status }: { status: ImportRowStatus }) {
  const config = ROW_STATUS[status] ?? { label: status, className: 'bg-muted/10 text-muted' }
  return <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ${config.className}`}>{config.label}</span>
}

function text(value: unknown): string {
  if (value === null || value === undefined) return ''
  return String(value)
}

function money(value: unknown): string {
  const numeric = Number(value ?? 0)
  return numeric === 0 ? '—' : formatMoney(numeric)
}

export function ImportPage() {
  const { canWrite } = usePermissions()
  const queryClient = useQueryClient()
  const fileInput = useRef<HTMLInputElement>(null)
  const [kind, setKind] = useState<ImportKind>('TORONJA')
  const [file, setFile] = useState<File | null>(null)
  // «Ver importación» desde el detalle de una operación llega con ?lote=<id>.
  const [searchParams] = useSearchParams()
  const [batchId, setBatchId] = useState<string | null>(() => searchParams.get('lote'))
  const [statusFilter, setStatusFilter] = useState<'' | ImportRowStatus>('')
  const [offset, setOffset] = useState(0)
  const [error, setError] = useState<string | null>(null)

  const kinds = useImportKinds()
  const history = useQuery({
    queryKey: ['imports', 'list'],
    queryFn: async () => (await api.get<Page<ImportBatch>>('/imports?limit=20')).data,
  })

  const detail = useQuery({
    queryKey: ['imports', batchId, statusFilter, offset],
    queryFn: async () =>
      (
        await api.get<ImportBatchDetail>(`/imports/${batchId}`, {
          params: { status: statusFilter || undefined, limit: PAGE_SIZE, offset },
        })
      ).data,
    enabled: batchId !== null,
  })

  function invalidate() {
    void queryClient.invalidateQueries({ queryKey: ['imports'] })
  }

  const uploadMutation = useMutation({
    mutationFn: async ({ chosen, sheet }: { chosen: File; sheet?: string }) => {
      const form = new FormData()
      form.append('file', chosen)
      form.append('kind', kind)
      if (sheet) form.append('sheet', sheet)
      return (await api.post<ImportBatchDetail>('/imports', form, { timeout: 120000 })).data
    },
    onSuccess: (created) => {
      setError(null)
      setStatusFilter('')
      setOffset(0)
      setBatchId(created.id)
      invalidate()
    },
    onError: (err) => setError(errorMessage(err)),
  })

  const confirmMutation = useMutation({
    mutationFn: async (id: string) => (await api.post<ImportBatchDetail>(`/imports/${id}/confirm`, null, { timeout: 120000 })).data,
    onSuccess: () => {
      setError(null)
      setStatusFilter('')
      setOffset(0)
      invalidate()
      // Las operaciones recién creadas deben aparecer en Ingresos, Gastos, Por cobrar y Cuentas.
      void queryClient.invalidateQueries({ queryKey: ['income'] })
      void queryClient.invalidateQueries({ queryKey: ['expenses'] })
      void queryClient.invalidateQueries({ queryKey: ['receivables'] })
      void queryClient.invalidateQueries({ queryKey: ['accounts'] })
      void queryClient.invalidateQueries({ queryKey: ['customers'] })
      void queryClient.invalidateQueries({ queryKey: ['payables'] })
      void queryClient.invalidateQueries({ queryKey: ['loans'] })
      void queryClient.invalidateQueries({ queryKey: ['cash-cuts'] })
    },
    onError: (err) => setError(errorMessage(err)),
  })

  const discardMutation = useMutation({
    mutationFn: async (id: string) => (await api.post<ImportBatch>(`/imports/${id}/discard`)).data,
    onSuccess: () => {
      setError(null)
      setBatchId(null)
      setFile(null)
      invalidate()
    },
    onError: (err) => setError(errorMessage(err)),
  })

  function chooseFile(chosen: File | null) {
    if (!chosen) return
    setFile(chosen)
    uploadMutation.mutate({ chosen })
  }

  function startOver() {
    setBatchId(null)
    setFile(null)
    setError(null)
    setStatusFilter('')
    setOffset(0)
  }

  const batch = detail.data
  const kindOptions = KIND_ORDER.filter((code) => !kinds.data || kinds.data.some((k) => k.code === code))
  const selectedUi = KIND_UI[kind]
  const selectedInfo = kinds.data?.find((k) => k.code === kind)
  const selectedLabel = selectedInfo?.label ?? selectedUi.label
  const hasHistory = (history.data?.total ?? 0) > 0

  return (
    <div>
      <PageHeader
        title="Importar"
        description="Sube un archivo, revisa qué entra y confirma. Nada se registra hasta que tú lo digas."
        actions={
          batchId ? (
            <Button variant="secondary" onClick={startOver}>
              Subir otro archivo
            </Button>
          ) : null
        }
      />

      {batchId === null ? (
        <div className="space-y-6">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {kindOptions.map((code) => {
              const ui = KIND_UI[code]
              const info = kinds.data?.find((k) => k.code === code)
              const Icon = ui.icon
              const active = code === kind
              return (
                <Card
                  key={code}
                  onClick={() => setKind(code)}
                  className={`cursor-pointer transition-colors ${active ? 'border-accent ring-1 ring-accent' : 'hover:bg-surface-2'}`}
                >
                  <Icon className={`h-5 w-5 ${active ? 'text-accent' : 'text-muted'}`} />
                  <h3 className="mt-3 font-display text-base font-semibold">{info?.label ?? ui.label}</h3>
                  <p className="mt-1 text-xs text-muted">{info?.description ?? ui.description}</p>
                </Card>
              )
            })}
          </div>

          {selectedInfo ? <KindColumns kind={selectedInfo} /> : null}

          <input
            ref={fileInput}
            type="file"
            accept={selectedUi.accept}
            className="hidden"
            onChange={(event) => {
              chooseFile(event.target.files?.[0] ?? null)
              event.target.value = ''
            }}
          />
          <div
            onDragOver={(event) => event.preventDefault()}
            onDrop={(event) => {
              event.preventDefault()
              chooseFile(event.dataTransfer.files?.[0] ?? null)
            }}
          >
            {uploadMutation.isPending ? (
              <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-border bg-surface px-6 py-14 text-center">
                <Upload className="h-6 w-6 animate-pulse text-accent" />
                <p className="mt-3 text-sm text-muted">Leyendo {file?.name ?? 'el archivo'}…</p>
              </div>
            ) : (
              <EmptyState
                title={hasHistory ? `Suelta aquí ${selectedLabel.toLowerCase()}` : 'Tu primera importación'}
                message="Sube el reporte de ventas de Toronja o un Excel de gastos; antes de registrar nada vas a ver qué entra."
                action={
                  canWrite ? (
                    <Button onClick={() => fileInput.current?.click()}>
                      <Upload className="h-4 w-4" /> Elegir archivo
                    </Button>
                  ) : (
                    <p className="text-xs text-muted">{NO_PERMISSION.write}</p>
                  )
                }
              />
            )}
          </div>
          {error ? <p className="text-sm text-neg">{error}</p> : null}

          {hasHistory ? (
            <HistoryTable page={history.data!} kinds={kinds.data} onOpen={(id) => { setBatchId(id); setOffset(0); setStatusFilter('') }} />
          ) : null}
        </div>
      ) : detail.isLoading || !batch ? (
        <div className="h-40 animate-pulse rounded-xl bg-surface-2" />
      ) : (
        <BatchView
          batch={batch}
          kindInfo={kinds.data?.find((k) => k.code === batch.kind)}
          kinds={kinds.data}
          statusFilter={statusFilter}
          onFilter={(next) => {
            setStatusFilter(next)
            setOffset(0)
          }}
          onOffset={setOffset}
          error={error}
          onError={setError}
          confirming={confirmMutation.isPending}
          onConfirm={() => confirmMutation.mutate(batch.id)}
          onDiscard={async () => {
            const ok = await confirmDialog({
              title: 'Descartar importación',
              message: '¿Descartar esta importación? No se registrará nada.',
              confirmLabel: 'Descartar',
              danger: true,
            })
            if (ok) discardMutation.mutate(batch.id)
          }}
          onResheet={(sheet) => (file ? uploadMutation.mutate({ chosen: file, sheet }) : undefined)}
          canResheet={file !== null}
        />
      )}
    </div>
  )
}

/** Qué columnas lleva el archivo de ese tipo y su plantilla. */
function KindColumns({ kind }: { kind: ImportKindInfo }) {
  const required = kind.fields.filter((field) => field.required)
  const optional = kind.fields.filter((field) => !field.required)
  return (
    <Card>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <h3 className="font-display text-base font-semibold">Columnas de {kind.label.toLowerCase()}</h3>
          <p className="mt-1 text-sm text-muted">
            {kind.mappable
              ? 'Los nombres de tus columnas no importan: después de subirlo eliges cuál es cuál.'
              : 'El archivo tal como sale del sistema, sin abrirlo ni guardarlo en Excel.'}
          </p>
          <p className="mt-2 text-sm">
            <span className="text-muted">Obligatorias: </span>
            {required.map((field) => field.label).join(', ')}
          </p>
          {optional.length ? (
            <p className="mt-1 text-sm">
              <span className="text-muted">Opcionales: </span>
              {optional.map((field) => field.label).join(', ')}
            </p>
          ) : null}
        </div>
        {kind.mappable ? (
          <Button variant="secondary" onClick={() => downloadTemplate(kind)}>
            <Download className="h-4 w-4" /> Descargar plantilla
          </Button>
        ) : null}
      </div>
    </Card>
  )
}

// --- Historial ------------------------------------------------------------------

function HistoryTable({
  page,
  kinds,
  onOpen,
}: {
  page: Page<ImportBatch>
  kinds?: ImportKindInfo[]
  onOpen: (id: string) => void
}) {
  return (
    <div>
      <h2 className="mb-2 font-display text-base font-semibold">Importaciones anteriores</h2>
      <Table headers={['Archivo', 'Formato', 'Fecha', 'Creadas', 'Estado']} secondary={[2]}>
        {page.items.map((item) => (
          <tr key={item.id} className="cursor-pointer hover:bg-surface-2" onClick={() => onOpen(item.id)}>
            <td className="px-4 py-2.5 font-medium">{item.filename}</td>
            <td className="px-4 py-2.5 text-muted">{kindLabel(item.kind, kinds)}</td>
            <td className="px-4 py-2.5 text-muted">{formatDate(item.created_at)}</td>
            <td className="figures px-4 py-2.5">
              {item.status === 'CONFIRMED' ? item.summary.created ?? 0 : `${item.summary.ok ?? 0} por crear`}
            </td>
            <td className="px-4 py-2.5 text-muted">{BATCH_STATUS[item.status] ?? item.status}</td>
          </tr>
        ))}
      </Table>
    </div>
  )
}

// --- Vista previa de un lote --------------------------------------------------------

function BatchView({
  batch,
  kindInfo,
  kinds,
  statusFilter,
  onFilter,
  onOffset,
  error,
  onError,
  confirming,
  onConfirm,
  onDiscard,
  onResheet,
  canResheet,
}: {
  batch: ImportBatchDetail
  kindInfo?: ImportKindInfo
  kinds?: ImportKindInfo[]
  statusFilter: '' | ImportRowStatus
  onFilter: (status: '' | ImportRowStatus) => void
  onOffset: (offset: number) => void
  error: string | null
  onError: (message: string | null) => void
  confirming: boolean
  onConfirm: () => void
  onDiscard: () => void
  onResheet: (sheet: string) => void
  canResheet: boolean
}) {
  const summary = batch.summary
  const isGeneric = batch.kind !== 'TORONJA'
  const needsMapping = isGeneric && Object.keys(batch.mapping).length === 0
  const preview = batch.status === 'PREVIEW'
  const operations = summary.operations ?? summary.ok ?? 0
  const sheets = batch.options.sheets ?? []

  const filterOptions: { key: '' | ImportRowStatus; label: string }[] = [
    { key: '', label: `Todas (${summary.rows ?? 0})` },
    ...(batch.status === 'CONFIRMED'
      ? [{ key: 'CREATED' as const, label: `Creadas (${summary.created ?? 0})` }]
      : [{ key: 'OK' as const, label: `A crear (${summary.ok ?? 0})` }]),
    { key: 'ERROR', label: `Errores (${summary.errors ?? 0})` },
    { key: 'DUPLICATE', label: `Duplicadas (${summary.duplicates ?? 0})` },
    { key: 'SKIPPED', label: `Omitidas (${summary.skipped ?? 0})` },
  ]

  return (
    <div className="space-y-5">
      <Card>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="flex items-center gap-2">
              <FileSpreadsheet className="h-4 w-4 text-muted" />
              <h2 className="font-display text-lg font-semibold">{batch.filename}</h2>
              <span className="rounded-full bg-surface-2 px-2 py-0.5 text-xs text-muted">{kindLabel(batch.kind, kinds)}</span>
              {batch.status !== 'PREVIEW' ? (
                <span className="rounded-full bg-surface-2 px-2 py-0.5 text-xs text-muted">{BATCH_STATUS[batch.status]}</span>
              ) : null}
            </div>
            {sheets.length > 1 && preview ? (
              <div className="mt-2 max-w-xs">
                <SelectInput
                  label="Hoja"
                  options={sheets.map((sheet) => ({ value: sheet, label: sheet }))}
                  value={batch.options.sheet ?? sheets[0]}
                  disabled={!canResheet}
                  onChange={(event) => onResheet(event.target.value)}
                />
              </div>
            ) : null}
          </div>
          {preview ? (
            <div className="flex items-center gap-2">
              <Button variant="ghost" onClick={onDiscard}>
                Descartar
              </Button>
              <Button onClick={onConfirm} disabled={confirming || operations === 0 || needsMapping}>
                {confirming
                  ? 'Importando…'
                  : `Importar ${operations} ${operations === 1 ? 'operación' : 'operaciones'}`}
              </Button>
            </div>
          ) : null}
        </div>

        <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Stat label={batch.status === 'CONFIRMED' ? 'Creadas' : 'A crear'} value={batch.status === 'CONFIRMED' ? summary.created ?? 0 : operations} tone="pos" />
          <Stat label="Errores" value={summary.errors ?? 0} tone={summary.errors ? 'neg' : 'muted'} />
          <Stat label="Duplicadas" value={summary.duplicates ?? 0} tone={summary.duplicates ? 'warn' : 'muted'} />
          <Stat label="Omitidas" value={summary.skipped ?? 0} tone="muted" />
        </div>

        {batch.status === 'CONFIRMED' ? <ResultLinks batch={batch} /> : null}
        {batch.status === 'PREVIEW' && (summary.ok ?? 0) === 0 && !needsMapping ? (
          <p className="mt-4 text-sm text-muted">
            {summary.duplicates ? 'Todo lo de este archivo ya estaba registrado: no hay nada nuevo que importar.' : 'No hay filas listas para importar. Revisa los errores.'}
          </p>
        ) : null}
        {error ? <p className="mt-4 text-sm text-neg">{error}</p> : null}
      </Card>

      {isGeneric && preview && kindInfo ? <MappingPanel batch={batch} kind={kindInfo} onError={onError} /> : null}

      <div className="space-y-3">
        <Segmented options={filterOptions} value={statusFilter} onChange={onFilter} size="sm" />
        <RowsTable batch={batch} onOffset={onOffset} />
      </div>
    </div>
  )
}

function Stat({ label, value, tone }: { label: string; value: number; tone: 'pos' | 'neg' | 'warn' | 'muted' }) {
  const tones = { pos: 'text-pos', neg: 'text-neg', warn: 'text-warn', muted: 'text-muted' }
  return (
    <div className="rounded-lg bg-surface-2 px-3 py-2.5">
      <div className="text-[11px] font-semibold uppercase tracking-wider text-muted">{label}</div>
      <div className={`figures mt-0.5 text-xl font-semibold ${tones[tone]}`}>{value}</div>
    </div>
  )
}

function ResultLinks({ batch }: { batch: ImportBatchDetail }) {
  const { from, to } = batch.summary
  const range = from && to ? `?desde=${from}&hasta=${to}` : ''
  const links: { to: string; label: string }[] = []
  if (batch.kind === 'TORONJA' || batch.kind === 'INCOMES' || batch.kind === 'CASH') links.push({ to: `/ingresos${range}`, label: 'Ver ingresos' })
  if (batch.kind === 'EXPENSES' || batch.kind === 'CASH') links.push({ to: `/gastos${range}`, label: 'Ver gastos' })
  if (batch.kind === 'TORONJA') links.push({ to: '/por-cobrar?q=Adeudos%20Toronja', label: 'Ver adeudos por cobrar' })
  if (batch.kind === 'PAYABLES') links.push({ to: '/por-pagar', label: 'Ver cuentas por pagar' })
  if (batch.kind === 'LOANS') links.push({ to: '/patrimonio', label: 'Ver préstamos' })
  if (batch.kind === 'CASH_CUTS') links.push({ to: '/caja', label: 'Ver cortes' })
  return (
    <div className="mt-4 flex flex-wrap items-center gap-3 text-sm">
      <span className="text-muted">
        Listo. {batch.summary.created ?? 0} {batch.summary.created === 1 ? 'operación registrada' : 'operaciones registradas'}
        {from && to ? ` del ${formatDate(from)} al ${formatDate(to)}` : ''}.
      </span>
      {links.map((link) => (
        <Link key={link.to} to={link.to} className="font-medium text-accent hover:underline">
          {link.label} →
        </Link>
      ))}
    </div>
  )
}

// --- Mapeo de columnas (genérico) -----------------------------------------------------

const GUESSES: Record<string, string[]> = {
  fecha: ['fecha', 'date', 'dia', 'día', 'inicio', 'fecha de inicio'],
  concepto: ['concepto', 'descripcion', 'descripción', 'detalle', 'description'],
  monto: ['monto', 'importe', 'total', 'amount', 'cantidad'],
  ingreso: ['ingreso', 'entrada', 'entradas', 'ingresos', 'abono'],
  egreso: ['egreso', 'salida', 'salidas', 'egresos', 'cargo', 'gasto'],
  categoria: ['categoria', 'categoría', 'rubro', 'tipo'],
  cuenta: ['cuenta', 'banco'],
  unidad: ['unidad', 'sucursal', 'vendedor'],
  contribuyente: ['contribuyente', 'razon social', 'razón social'],
  referencia: ['referencia', 'folio', 'ref', 'factura', 'contrato'],
  forma_pago: ['forma de pago', 'forma_pago', 'metodo', 'método', 'pago'],
  subtotal: ['subtotal', 'base'],
  iva: ['iva', 'impuesto'],
  tasa_iva: ['tasa iva', 'tasa de iva', '% iva'],
  notas: ['notas', 'nota', 'observaciones', 'comentarios'],
  proyecto: ['proyecto'],
  proveedor: ['proveedor', 'rfc proveedor'],
  cliente: ['cliente', 'paciente'],
  estado: ['estado', 'estatus', 'status', 'pagado'],
  vence: ['vence', 'vencimiento', 'fecha de vencimiento'],
  acreedor: ['acreedor', 'banco acreedor', 'prestamista'],
  plazo: ['plazo', 'meses', 'plazo (meses)'],
  tasa: ['tasa', 'tasa anual', 'interes', 'interés'],
  dia_pago: ['dia de pago', 'día de pago', 'dia pago'],
  saldo: ['saldo', 'saldo al corte', 'adeudo'],
  caja: ['caja'],
  contado: ['contado', 'conteo', 'arqueo'],
  entregado: ['entregado', 'entrega'],
  destino: ['destino', 'entregado a', 'recibe'],
  explicacion: ['explicacion', 'explicación', 'motivo'],
}

function normalizeHeader(text: string): string {
  return text
    .trim()
    .toLowerCase()
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
}

/** Columna → campo: por el nombre de la plantilla (la etiqueta del campo) o por sinónimos. */
function guessMapping(columns: string[], fields: { key: string; label: string }[]): Record<string, string> {
  const result: Record<string, string> = {}
  const taken = new Set<string>()
  for (const field of fields) {
    const names = [field.label, field.key, ...(GUESSES[field.key] ?? [])].map(normalizeHeader)
    const hit = columns.find((column) => !taken.has(column) && names.includes(normalizeHeader(column)))
    if (hit) {
      result[field.key] = hit
      taken.add(hit)
    }
  }
  return result
}

function MappingPanel({
  batch,
  kind,
  onError,
}: {
  batch: ImportBatchDetail
  kind: ImportKindInfo
  onError: (message: string | null) => void
}) {
  const queryClient = useQueryClient()
  const columns = batch.options.columns ?? []
  const { data: accounts } = useAccounts()
  const { data: incomeCategories } = useCategories('INCOME')
  const { data: expenseCategories } = useCategories('EXPENSE')
  const { activeUnits, hasUnits } = useDimensions()
  const isCash = batch.kind === 'CASH'
  const [twoColumns, setTwoColumns] = useState(Boolean(batch.mapping.ingreso))
  const [mapping, setMapping] = useState<Record<string, string>>(() =>
    Object.keys(batch.mapping).length ? batch.mapping : guessMapping(columns, kind.fields),
  )
  const [defaults, setDefaults] = useState<Record<string, string>>(batch.options.defaults ?? {})

  useEffect(() => {
    if (Object.keys(batch.mapping).length) setMapping(batch.mapping)
    setDefaults(batch.options.defaults ?? {})
  }, [batch.id, batch.mapping, batch.options.defaults])

  const mapMutation = useMutation({
    mutationFn: async () => {
      const cleanMapping = Object.fromEntries(Object.entries(mapping).filter(([, column]) => column))
      if (isCash && twoColumns) delete cleanMapping.monto
      else {
        delete cleanMapping.ingreso
        delete cleanMapping.egreso
      }
      return (await api.post<ImportBatchDetail>(`/imports/${batch.id}/map`, { mapping: cleanMapping, defaults })).data
    },
    onSuccess: () => {
      onError(null)
      void queryClient.invalidateQueries({ queryKey: ['imports'] })
    },
    onError: (err) => onError(errorMessage(err)),
  })

  const columnOptions = columns.map((column) => ({ value: column, label: column }))
  const toOptions = (items: { id: string; name: string }[] | undefined) =>
    (items ?? []).map((item) => ({ value: item.id, label: item.name }))
  const activeAccounts = (accounts ?? []).filter((account) => account.active)

  // Efectivo: una columna con signo o dos (entradas y salidas).
  const fields = kind.fields.filter((field) => {
    if (field.key === 'unidad' && !hasUnits) return false
    if (!isCash) return true
    if (field.key === 'monto') return !twoColumns
    if (field.key === 'ingreso' || field.key === 'egreso') return twoColumns
    return true
  })
  const requiredKeys = new Set(kind.required)
  if (isCash && twoColumns) {
    requiredKeys.delete('monto')
    requiredKeys.add('ingreso')
    requiredKeys.add('egreso')
  }

  /** Las opciones de cada valor por defecto que declara el tipo. */
  function defaultOptions(key: string) {
    switch (key) {
      case 'category_id':
        return categoryOptions(batch.kind === 'INCOMES' ? incomeCategories : expenseCategories)
      case 'income_category_id':
        return categoryOptions(incomeCategories)
      case 'expense_category_id':
        return categoryOptions(expenseCategories)
      case 'financial_account_id':
        return toOptions(activeAccounts.filter((account) => !isCash || account.type === 'CASH'))
      case 'to_account_id':
        return toOptions(activeAccounts.filter((account) => account.type === 'CASH' || account.type === 'BANK'))
      case 'business_unit_id':
        return activeUnits.map((unit) => ({ value: unit.id, label: unit.name }))
      case 'status':
        // Vacío es «Pagados», como siempre ha importado.
        return [{ value: 'PENDING', label: 'Pendientes' }]
      default:
        return []
    }
  }
  const defaultFields = kind.defaults.filter((field) => field.key !== 'business_unit_id' || hasUnits)

  return (
    <Card>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="font-display text-base font-semibold">¿Qué columna es qué?</h3>
          <p className="mt-1 text-sm text-muted">
            Columnas detectadas: <span className="figures">{columns.length}</span>. Lo que no mapees se ignora.
          </p>
        </div>
        {isCash ? (
          <Segmented
            size="sm"
            options={[
              { key: 'one', label: 'Una columna con signo' },
              { key: 'two', label: 'Entradas y salidas' },
            ]}
            value={twoColumns ? 'two' : 'one'}
            onChange={(key) => setTwoColumns(key === 'two')}
          />
        ) : null}
      </div>
      <form
        className="mt-4 space-y-4"
        onSubmit={(event) => {
          event.preventDefault()
          mapMutation.mutate()
        }}
      >
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {fields.map((field) => {
            const required = requiredKeys.has(field.key)
            return (
              <SelectInput
                key={field.key}
                label={required ? field.label : `${field.label} (opcional)`}
                hint={field.hint ?? undefined}
                required={required}
                placeholder="—"
                options={columnOptions}
                value={mapping[field.key] ?? ''}
                onChange={(event) => setMapping({ ...mapping, [field.key]: event.target.value })}
              />
            )
          })}
        </div>
        {defaultFields.length ? (
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-wider text-muted">Para todo el lote, si el archivo no lo trae</p>
            <div className="mt-2 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {defaultFields.map((field) => (
                <SelectInput
                  key={field.key}
                  label={field.label}
                  hint={field.hint ?? undefined}
                  placeholder={field.key === 'status' ? 'Pagados' : '—'}
                  options={defaultOptions(field.key)}
                  value={defaults[field.key] ?? ''}
                  onChange={(event) => setDefaults({ ...defaults, [field.key]: event.target.value })}
                />
              ))}
            </div>
          </div>
        ) : null}
        <Button type="submit" variant="secondary" disabled={mapMutation.isPending}>
          {mapMutation.isPending ? 'Clasificando…' : 'Aplicar y revisar'}
        </Button>
      </form>
    </Card>
  )
}

// --- Filas -----------------------------------------------------------------------

function RowsTable({ batch, onOffset }: { batch: ImportBatchDetail; onOffset: (offset: number) => void }) {
  const rows = batch.rows
  const isToronja = batch.kind === 'TORONJA'
  const mapped = !isToronja && Object.keys(batch.mapping).length > 0
  const rawColumns = useMemo(() => (batch.options.columns ?? []).slice(0, 5), [batch.options.columns])

  if (rows.total === 0) {
    return (
      <EmptyState
        title="Sin filas en este filtro"
        message="Cambia el filtro de arriba para ver el resto del archivo."
      />
    )
  }

  const headers = isToronja
    ? ['Folio', 'Fecha', 'Unidad', 'Efectivo', 'Débito', 'Crédito', 'Transferencia', 'Adeudo', 'Estado', 'Detalle']
    : mapped
      ? ['Fila', 'Fecha', 'Concepto', 'Monto', 'Categoría / Cuenta', 'Estado', 'Detalle']
      : ['Fila', ...rawColumns, 'Estado']

  return (
    <Table
      headers={headers}
      secondary={isToronja ? [5, 6, 7, 10] : mapped ? [5, 7] : []}
      footer={<TableFooter page={rows} onOffsetChange={onOffset} noun="filas" />}
    >
      {rows.items.map((row) =>
        isToronja ? <ToronjaRow key={row.id} row={row} /> : mapped ? <MappedRow key={row.id} row={row} /> : <RawRow key={row.id} row={row} columns={rawColumns} />,
      )}
    </Table>
  )
}

function ToronjaRow({ row }: { row: ImportRow }) {
  const p = row.payload
  const owed = p.owed ?? Number(p.debt ?? 0) + Number(p.credit ?? 0)
  return (
    <tr className={row.status === 'ERROR' ? 'bg-neg/5' : undefined}>
      <td className="figures px-4 py-2.5">{text(p.folio)}</td>
      <td className="px-4 py-2.5 text-muted">{p.date ? formatDate(String(p.date)) : '—'}</td>
      <td className="px-4 py-2.5">{text(p.unit_name) || <span className="text-muted">{text(p.vendor)}</span>}</td>
      <td className="figures px-4 py-2.5 text-right">{money(p.cash)}</td>
      <td className="figures px-4 py-2.5 text-right">{money(p.debit_card)}</td>
      <td className="figures px-4 py-2.5 text-right">{money(p.credit_card)}</td>
      <td className="figures px-4 py-2.5 text-right">{money(p.transfer)}</td>
      <td className="figures px-4 py-2.5 text-right">{money(owed)}</td>
      <td className="px-4 py-2.5">
        <RowStatus status={row.status} />
      </td>
      <td className="max-w-xs px-4 py-2.5 text-xs text-muted">{row.message ?? ''}</td>
    </tr>
  )
}

/** Lo que identifica la fila según su tipo: concepto, acreedor o caja. */
function rowTitle(p: Record<string, unknown>): string {
  return text(p.description) || text(p.lender) || text(p.account_name)
}

/** El detalle secundario: proveedor, categoría, cuenta, destino o unidad. */
function rowContext(p: Record<string, unknown>): string {
  return (
    [p.vendor_name, p.category_name, p.account_name && p.description ? p.account_name : null, p.to_account_name ? `→ ${text(p.to_account_name)}` : null, p.unit_name]
      .map(text)
      .filter(Boolean)
      .join(' · ') || '—'
  )
}

function MappedRow({ row }: { row: ImportRow }) {
  const p = row.payload
  const sign = p.direction === 'EXPENSE' ? '-' : ''
  return (
    <tr className={row.status === 'ERROR' ? 'bg-neg/5' : undefined}>
      <td className="figures px-4 py-2.5 text-muted">{row.row_number}</td>
      <td className="px-4 py-2.5 text-muted">{p.date ? formatDate(String(p.date)) : '—'}</td>
      <td className="max-w-xs truncate px-4 py-2.5">
        {rowTitle(p)}
        {p.status === 'PENDING' ? (
          <span className="ml-2 rounded-full bg-surface-2 px-2 py-0.5 text-[11px] text-muted" title="Se crea sin pago ni póliza">
            Pendiente
          </span>
        ) : null}
        {p.opening_date ? (
          <span className="ml-2 rounded-full bg-surface-2 px-2 py-0.5 text-[11px] text-muted" title="Anterior a la fecha de corte">
            Con la apertura
          </span>
        ) : null}
      </td>
      <td className="figures px-4 py-2.5 text-right">{p.amount ? `${sign}${formatMoney(String(p.amount))}` : '—'}</td>
      <td className="px-4 py-2.5 text-xs text-muted">{rowContext(p)}</td>
      <td className="px-4 py-2.5">
        <RowStatus status={row.status} />
      </td>
      <td className="max-w-xs px-4 py-2.5 text-xs text-muted">{row.message ?? ''}</td>
    </tr>
  )
}

function RawRow({ row, columns }: { row: ImportRow; columns: string[] }) {
  const raw = (row.payload.raw ?? {}) as Record<string, unknown>
  return (
    <tr>
      <td className="figures px-4 py-2.5 text-muted">{row.row_number}</td>
      {columns.map((column) => (
        <td key={column} className="max-w-[12rem] truncate px-4 py-2.5">
          {text(raw[column])}
        </td>
      ))}
      <td className="px-4 py-2.5">
        <RowStatus status={row.status} />
      </td>
    </tr>
  )
}
