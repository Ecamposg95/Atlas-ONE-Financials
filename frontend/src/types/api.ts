export interface Page<T> {
  items: T[]
  total: number
  limit: number
  offset: number
  /** Suma de TODO el filtro (no sólo de la página). Sólo en listas de dinero. */
  total_amount?: string | number
  /** La suma deja fuera lo cancelado (salvo que se filtren sólo cancelados). */
  sum_excludes_cancelled?: boolean
  /** Cuentas por pagar y cobrar: saldo y vencido de TODO el filtro. */
  total_balance?: string | number
  total_overdue?: string | number
}

export interface User {
  id: string
  email: string
  name: string
  status: string
}

export interface Organization {
  id: string
  name: string
  legal_name: string | null
  tax_id: string | null
  currency: string
  country: string
  timezone: string
  business_type: string | null
  default_tax_rate: string
  ai_budget_usd: string | null
  ai_enabled: boolean
  /** Marca propia de la empresa (logotipo y colores); null = Atlas Financials. */
  brand?: string | null
  /** Si la empresa definió unidades o contribuyentes (sólo en /organizations/current). */
  has_business_units?: boolean
  has_fiscal_entities?: boolean
  /** Emisor de CFDI: claves del SAT (c_RegimenFiscal, c_CodigoPostal). */
  fiscal_regime?: string | null
  fiscal_postal_code?: string | null
  /** Qué falta para emitir facturas; lo calcula el backend. */
  fiscal_readiness?: FiscalReadiness
}

/** Sucursal, toma de muestra, unidad móvil o canal: una etiqueta del libro, no una cuenta. */
export interface BusinessUnit {
  id: string
  name: string
  code: string
  kind: 'MATRIZ' | 'TOMA_MUESTRA' | 'UNIDAD_MOVIL' | 'CANAL' | 'OTRA'
  active: boolean
  opened_on: string | null
  aliases: string[]
  sort_order: number
  accounts_count: number
  created_at: string
}

/** Contribuyente bajo el que se declara una operación. */
export interface FiscalEntity {
  id: string
  name: string
  tax_id: string | null
  regime: string | null
  active: boolean
  sort_order: number
  created_at: string
  legal_name?: string | null
  fiscal_regime?: string | null
  fiscal_postal_code?: string | null
  fiscal_readiness?: FiscalReadiness
}

/** ¿Listo para facturar? `faltantes` impide timbrar; `advertencias` no. */
export interface FiscalReadiness {
  listo: boolean
  faltantes: string[]
  advertencias: string[]
}

/** Clave de un catálogo del SAT para un selector. */
export interface SatOption {
  clave: string
  descripcion: string
}

/** Datos del SAT para el CFDI de un ingreso o cuenta por cobrar (opcionales). */
export interface CfdiOperationFields {
  cfdi_use?: string | null
  cfdi_payment_form?: string | null
  cfdi_payment_method?: string | null
}

/** Las dos dimensiones opcionales que lleva cada operación y su póliza. */
export interface Dimensioned {
  business_unit_id: string | null
  business_unit_name: string | null
  fiscal_entity_id: string | null
  fiscal_entity_name: string | null
}

export interface AuthResponse {
  access_token: string
  refresh_token: string
  user: User
  organization: Organization | null
}

export interface FinancialAccount {
  id: string
  name: string
  type: 'CASH' | 'BANK' | 'CREDIT_CARD' | 'PROCESSOR' | 'OTHER'
  currency: string
  opening_balance: string
  current_balance: string
  institution: string | null
  last_four: string | null
  credit_limit: string | null
  is_liability: boolean
  /** false en un procesador de pagos: el cobro es tuyo pero aún no llega al banco. */
  available: boolean
  available_credit: string | null
  active: boolean
  /** A qué unidad pertenece la caja; las operaciones pagadas con ella la heredan. */
  business_unit_id: string | null
  business_unit_name: string | null
  /** Sólo procesadores: comisión pactada (0.0350 = 3.5 %), días en que deposita y banco destino. */
  fee_rate: string | null
  settlement_days: number | null
  settlement_account_id: string | null
  /** NP3b · IVA de la comisión por omisión al liquidar: "0" sin desglose, "0.08" o "0.16". */
  fee_tax_rate?: string
  /** Apertura ajustable: null = nunca revisada. */
  opening_status?: OpeningStatus | null
  opening_note?: string | null
  /** L3-4 · false = cuenta de control: en los libros, fuera del Disponible. */
  counts_as_available?: boolean
  created_at: string
}

/** Apertura al corte: provisional hasta que llega el documento que la respalda. */
export type OpeningStatus = 'PROVISIONAL' | 'CONFIRMED'

export interface OpeningAccountRow {
  id: string
  name: string
  type: FinancialAccount['type']
  active: boolean
  is_liability: boolean
  opening_balance: string
  current_balance: string
  opening_status: OpeningStatus
  opening_note: string | null
}

export interface OpeningOtherRow {
  account_id: string
  code: string
  name: string
  type: string
  amount: string
}

export interface OpeningSummary {
  organization_id: string
  opening_date: string | null
  opening_status: OpeningStatus | null
  /** Saldo de 3901: lo capturado al corte que todavía no se identifica. */
  bridge_balance: string
  accounts: OpeningAccountRow[]
  loans: {
    id: string
    lender: string
    description: string
    principal: string
    outstanding: string
    start_date: string
  }[]
  fixed_assets: {
    id: string
    name: string
    cost: string
    accumulated_depreciation: string
    book_value: string
    acquisition_date: string
  }[]
  other_entry_id: string | null
  other_entry_folio: string | null
  other_balancing_code: string | null
  others: OpeningOtherRow[]
  other_candidates: { account_id: string; code: string; name: string; type: string }[]
}

/** Liquidación de un procesador: el neto pasa al banco y la comisión es gasto. */
export interface Settlement {
  id: string
  processor_account_id: string
  bank_account_id: string
  date: string
  gross_amount: string
  fee_amount: string
  net_amount: string
  reference: string | null
  notes: string | null
  status: 'ACTIVE' | 'CANCELLED'
  transfer_group_id: string
  expense_id: string | null
  created_by: string | null
  cancelled_at: string | null
  created_at: string
  /** NP3b · IVA de la comisión según su comprobante: base en 5910 e IVA acreditable. */
  fee_tax_rate: string
  fee_subtotal: string | null
  fee_tax_amount: string
  /** NP4 · Ligada a un movimiento que ya estaba en el banco. */
  linked_transaction_id: string | null
  link_kind: 'TRANSFER' | 'DUPLICATE_INCOME' | null
  cancelled_income_id: string | null
  restored_income_id: string | null
  link_reason: string | null
}

/** NP4 · Una entrada del banco en el cruce con el procesador. */
export interface SettlementCandidate {
  transaction_id: string
  date: string
  amount: string
  description: string
  reference: string | null
  transaction_type: string
  /** PROCESSOR_TRANSFER: traspaso desde el procesador · INCOME: venta cobrada en el banco · OTHER: no se liga. */
  kind: 'PROCESSOR_TRANSFER' | 'INCOME' | 'OTHER'
  linked_settlement_id: string | null
  income_id: string | null
  origin_name: string | null
  reconciled: boolean
  linkable: boolean
  note: string | null
}

export interface SettlementCandidates {
  processor_account_id: string
  bank_account_id: string
  bank_name: string
  start: string
  end: string
  items: SettlementCandidate[]
}

export interface LinkedSettlementPreview {
  kind: 'TRANSFER' | 'DUPLICATE_INCOME'
  transaction_id: string
  date: string
  description: string
  processor_account_id: string
  processor_name: string
  bank_account_id: string
  bank_name: string
  net_amount: string
  fee_amount: string
  gross_amount: string
  fee_tax_rate: string
  entries: {
    title: string
    action: 'CREATE' | 'REVERSE'
    lines: { code: string; name: string; debit: string; credit: string }[]
  }[]
  cancels: { type: string; id: string; date: string; amount: string; description: string }[]
  processor_balance_before: string
  processor_balance_after: string
  bank_balance_before: string
  bank_balance_after: string
  enough: boolean
  requires_confirmation: boolean
  explanation: string
}

/** Cierre de un procesador al corte (L3-3): lo anterior al corte ya está en el banco. */
export interface ProcessorCutoffClose {
  id: string
  processor_account_id: string
  cutoff_date: string
  amount: string
  reason: string
  status: 'ACTIVE' | 'REVERSED'
  journal_entry_id: string
  reversal_entry_id: string | null
  created_at: string
  reversed_at: string | null
  reversal_reason: string | null
}

export interface ProcessorCutoffPreview {
  processor_account_id: string
  processor_name: string
  cutoff_date: string
  amount: string
  opening_balance: string
  before_cutoff: string
  after_cutoff: string
  current_balance: string
  can_close: boolean
  active_close: ProcessorCutoffClose | null
}

export type CashCutStatus = 'OPEN' | 'COUNTED' | 'DELIVERED' | 'CANCELLED'

/** Corte de caja de un día: esperado vs contado, diferencia y entrega. */
export interface CashCut {
  id: string
  financial_account_id: string
  account_name: string | null
  business_unit_id: string | null
  business_unit_name: string | null
  date: string
  opening_balance: string
  inflows: string
  outflows: string
  expected_closing: string
  counted_amount: string | null
  difference: string | null
  explanation: string | null
  status: CashCutStatus
  delivered_amount: string | null
  delivered_to_account_id: string | null
  delivered_to_account_name: string | null
  delivered_by: string | null
  delivered_by_name: string | null
  delivered_at: string | null
  received_by: string | null
  received_by_name: string | null
  received_at: string | null
  transfer_group_id: string | null
  adjustment_transaction_id: string | null
  closed_at: string | null
  cancelled_at: string | null
  created_at: string
}

export interface TodayCashRow {
  account_id: string
  account_name: string
  business_unit_id: string | null
  business_unit_name: string | null
  current_balance: string
  cut: CashCut | null
}

/** Una caja de sucursal en el recordatorio de cortes (GET /cash-cuts/pending). */
export interface PendingCashRow {
  account_id: string
  account_name: string
  business_unit_id: string | null
  business_unit_name: string | null
  current_balance: string
  expected_today: string
  today_cut_id: string | null
  today_cut_status: CashCutStatus | null
  last_delivered_on: string | null
  /** null: nunca ha entregado. */
  days_without_delivery: number | null
  pending: boolean
}

export interface PendingCashSummary {
  date: string
  central_account_id: string | null
  central_account_name: string | null
  pending_count: number
  pending_amount: string
  items: PendingCashRow[]
}

export interface Category {
  id: string
  name: string
  kind: 'INCOME' | 'EXPENSE'
  account_code: string
  active: boolean
  system?: boolean
  /** Subcategoría (L3-5): id de su categoría padre; null si es de primer nivel. */
  parent_id?: string | null
  /** Sólo en la lista completa (Configuración): ya tiene operaciones, su cuenta no se cambia. */
  in_use?: boolean | null
  /** La usa un módulo (comisiones, cortes): no se renombra ni se desactiva. */
  module?: boolean | null
}

/** Cuenta contable donde puede registrarse una categoría. */
export interface CategoryAccount {
  code: string
  name: string
  default: boolean
}

export interface Contact {
  id: string
  name: string
  legal_name: string | null
  tax_id: string | null
  email: string | null
  phone: string | null
  notes: string | null
  status: string
  created_at: string
  /** Sólo clientes: datos del receptor de CFDI. */
  fiscal_regime?: string | null
  fiscal_postal_code?: string | null
  default_cfdi_use?: string | null
  fiscal_readiness?: FiscalReadiness
  /** Sólo clientes (R2·HU-18.a): Particular o Empresa; null = sin definir. */
  person_type?: PersonType | null
  /** Sólo proveedores (R2·HU-08.b): grupo, p. ej. "Laboratorios de referencia". */
  group_name?: string | null
}

export type PersonType = 'INDIVIDUAL' | 'COMPANY'

export interface VendorGroup {
  name: string
  vendor_count: number
}

export interface VendorGroupLine {
  vendor_id: string
  name: string
  active: boolean
  expenses_total: string
  expenses_count: number
  payables_total: string
  payables_count: number
  payables_balance: string
  total: string
}

export interface VendorGroupSummary {
  group: string
  start: string
  end: string
  business_unit_id: string | null
  business_unit_name: string | null
  items: VendorGroupLine[]
  totals: Omit<VendorGroupLine, 'vendor_id' | 'name' | 'active'>
}

export type OperationStatus = 'PENDING' | 'PAID' | 'CANCELLED'

/** R2·HU-05: por qué lleva o no IVA. */
export type TaxTreatment = 'TAXED' | 'ZERO_RATED' | 'EXEMPT' | 'NOT_OBJECT' | 'UNCLASSIFIED'

export interface TaxFields {
  subtotal: string
  tax_rate: string
  tax_amount: string
  tax_treatment: TaxTreatment
}

export interface Income extends Dimensioned, CfdiOperationFields, TaxFields {
  id: string
  date: string
  customer_id: string | null
  description: string
  amount: string
  category_id: string
  financial_account_id: string | null
  status: OperationStatus
  notes: string | null
  paid_at: string | null
  created_at: string
  /** L4-12: fuera de ventas e ingresos operativos (no toca el libro). */
  exclude_from_revenue?: boolean
  exclude_reason?: string | null
}

export interface Expense extends Dimensioned, TaxFields {
  id: string
  date: string
  vendor_id: string | null
  description: string
  amount: string
  category_id: string
  financial_account_id: string | null
  payment_method: string | null
  reference: string | null
  retention_isr: string
  retention_iva: string
  retention_isr_rate: string | null
  retention_iva_rate: string | null
  /** Aviso fiscal calculado en el backend (LISR 27-III). */
  deductibility_warning: string | null
  status: OperationStatus
  notes: string | null
  paid_at: string | null
  created_at: string
  /** Adjuntos vivos (ticket, PDF/XML de la factura). */
  attachments_count: number
  /** Punto 4: la factura recibida. */
  cfdi_uuid?: string | null
  cfdi_issuer_rfc?: string | null
  cfdi_series?: string | null
  cfdi_folio?: string | null
  cfdi_date?: string | null
  cfdi_total?: string | null
  /** Punto 3: el reparto; vacío si no está repartido. */
  lines?: ExpenseLine[]
}

/** Renglón de un gasto repartido (punto 3 de La Fe). */
export interface ExpenseLine {
  id: string
  description: string | null
  amount: string
  subtotal: string
  tax_amount: string
  category_id: string
  business_unit_id: string | null
  project_id: string | null
  sort_order: number
}

/** Lo que el XML de una factura recibida propone para el gasto. */
export interface ExpenseCfdiProposal {
  uuid: string | null
  issuer_rfc: string
  issuer_name: string | null
  series: string | null
  folio: string | null
  date: string
  amount: string
  tax_rate: string
  tax_amount: string
  retention_isr: string
  retention_iva: string
  description: string
  vendor_id: string | null
  vendor_name: string
  vendor_is_new: boolean
  lines: { description: string | null; amount: string }[]
  warnings: string[]
}

/** Evidencia de una operación. Los bytes sólo se piden al ver o descargar. */
export interface Attachment {
  id: string
  owner_type: string
  owner_id: string
  filename: string
  content_type: string
  size_bytes: number
  uploaded_by: string | null
  uploaded_by_name: string | null
  created_at: string
}

export interface AgentKey {
  id: string
  name: string
  key_prefix: string
  scopes: string
  active: boolean
  last_used_at: string | null
  created_at: string
  token?: string // solo presente al crear
}

export type ProposalKind =
  | 'INCOME'
  | 'EXPENSE'
  | 'RECEIVABLE'
  | 'PAYABLE'
  | 'EXPENSE_PAYMENT'
  | 'PAYABLE_PAYMENT'
  | 'TRANSFER'

/** De dónde salió una propuesta: lo capturó alguien y espera autorización,
 *  lo propuso un agente, el asistente o Atlas Financials (recurrentes). */
export type ProposalSource = 'approval' | 'agent' | 'assistant' | 'system'

export interface Proposal {
  id: string
  kind: ProposalKind
  payload: Record<string, unknown>
  summary: string
  evidence: string | null
  status: 'PROPOSED' | 'APPROVED' | 'REJECTED'
  rejection_reason: string | null
  result_id: string | null
  created_at: string
  agent_name: string | null
  source: ProposalSource | null
  requested_by_name: string | null
}

/** Cuerpo del 202: la operación no se registró, espera a quien autoriza. */
export interface PendingApproval {
  pending_approval: true
  proposal_id: string
  detail: string
  authorizers: string[]
}

/** Autorización por monto de la empresa. Vacío = sin autorización / sin límite. */
export interface ApprovalSettings {
  approval_threshold: string | null
  member_capture_limit: string | null
}

/** R2·HU-09.d: días de anticipación de "por vencer"; null = la semana en curso. */
export interface ReminderSettings {
  due_soon_days: number | null
}

export type DebtDisplayStatus = 'OPEN' | 'PARTIAL' | 'PAID' | 'CANCELLED' | 'OVERDUE'

export interface Debt extends Dimensioned, CfdiOperationFields, TaxFields {
  id: string
  customer_id?: string
  vendor_id?: string
  description: string
  amount: string
  amount_paid: string
  balance: string
  date: string
  due_date: string
  category_id: string
  status: string
  display_status: DebtDisplayStatus
  is_overdue: boolean
  notes: string | null
  created_at: string
}

/** Un pago (cuenta por pagar) o cobro (por cobrar) y si ya se revirtió (R2·HU-02.a). */
export interface Settlement {
  id: string
  date: string
  amount: string
  financial_account_id: string
  created_at: string
  reversed: boolean
  reversal_date: string | null
  reversed_at: string | null
}

export interface Transaction extends Dimensioned {
  id: string
  financial_account_id: string
  transaction_type: string
  amount: string
  currency: string
  date: string
  description: string
  reference: string | null
  status: string
  payment_method: string | null
  source_type: string | null
  running_balance: string | null
  created_at: string
}

/** HU-10.a · Periodo de las cifras de periodo del resumen. */
export type DashboardPeriodPreset = 'this_month' | 'last_month' | 'quarter' | 'year' | 'custom'

export interface DashboardPeriod {
  preset: DashboardPeriodPreset
  start: string
  end: string
  days: number
  /** Periodo contra el que se compara (misma duración, ver backend). */
  previous_start: string
  previous_end: string
}

/** ¿Se vale comparar contra el pasado? No si la base es de antes de que la
 *  empresa empezara en Atlas: la diferencia sólo diría que antes no se registraba. */
export interface ComparisonStatus {
  available: boolean
  reason: 'before_start' | null
  /** Fecha de corte o, sin ella, la primera operación registrada. */
  tracking_start: string | null
}

export interface DashboardSummary {
  /** Las cifras `monthly_*`, `previous_*` y `expense_categories` son de este periodo. */
  period: DashboardPeriod
  cash: number
  /** Por recibir de procesadores de pago: cobrado con tarjeta, aún no depositado. */
  in_transit_total: number
  /** L3-4 · Saldo de las cuentas de control, que no suma a `cash`. */
  control_total?: number
  card_debt: number
  monthly_revenue: number
  monthly_expenses: number
  monthly_profit: number
  previous_revenue: number
  previous_expenses: number
  previous_profit: number
  previous_period_end?: string
  /** Si el periodo anterior es de antes de que la empresa empezara en Atlas,
   *  no se compara: la diferencia sólo diría que antes no se registraba. */
  comparison?: ComparisonStatus
  receivables: number
  overdue_receivables: number
  payables: number
  cash_flow: { month: string; inflows: number; outflows: number }[]
  revenue_vs_expenses: { month: string; revenue: number; expenses: number }[]
  expense_categories: { category: string; amount: number }[]
}

export interface FlowPoint {
  bucket: string
  start: string
  inflows: number
  outflows: number
  net: number
  top_expense_categories: { category: string; amount: number }[]
}

export interface CashFlowSeries {
  granularity: 'month' | 'week'
  points: FlowPoint[]
}

export interface ReportLine {
  code: string
  name: string
  type: string
  amount: number
}

export interface ProfitLoss {
  start: string
  end: string
  revenue: ReportLine[]
  expenses: ReportLine[]
  total_revenue: number
  total_expenses: number
  net_profit: number
  /** Desde cuándo la empresa lleva sus números en Atlas (corte o primera operación). */
  tracking_start?: string | null
}

export interface BalanceSheet {
  as_of: string
  assets: ReportLine[]
  liabilities: ReportLine[]
  equity: ReportLine[]
  total_assets: number
  total_liabilities: number
  total_equity: number
  balanced: boolean
}

export interface CashFlow {
  start: string
  end: string
  opening_cash: number
  inflows: number
  outflows: number
  /** L4-5: regularizaciones contra patrimonio del periodo (neto, con signo); no son entradas ni salidas. */
  equity_adjustments: number
  closing_cash: number
}

export interface ProjectRow {
  id: string
  name: string
  code: string | null
  customer_id: string | null
  description: string | null
  budget: string | null
  start_date: string | null
  end_date: string | null
  status: string
  created_at: string
  revenue: string
  cost: string
  margin: string
  margin_pct: number
  pending_revenue: string
  budget_used_pct: number | null
}

export interface ProjectUsage {
  expenses: number
  income: number
  payables: number
  receivables: number
  recurring: number
  total: number
}

export interface ProjectsResponse {
  items: ProjectRow[]
  total: number
  limit: number
  offset: number
  unassigned: { revenue: string; cost: string; margin: string; margin_pct: number }
}

export interface FixedAsset {
  id: string
  name: string
  category: string
  acquisition_date: string
  cost: string
  tax_amount: string
  salvage_value: string
  useful_life_months: number
  accumulated_depreciation: string
  financial_account_id: string | null
  vendor_id: string | null
  status: string
  disposed_at: string | null
  notes: string | null
  created_at: string
  book_value: string
  monthly_depreciation: string
  months_remaining: number
  /** Por qué ya no se pueden corregir costo, fecha, vida útil o cuenta (null: sí se puede). */
  financial_lock: string | null
}

export interface Loan {
  id: string
  lender: string
  description: string
  principal: string
  outstanding: string
  annual_rate: string
  term_months: number
  start_date: string
  payment_day: number
  financial_account_id: string | null
  status: string
  notes: string | null
  created_at: string
  monthly_payment: string
  paid_principal: string
  /** Por qué ya no se pueden corregir monto, tasa, plazo, fecha o cuenta (null: sí se puede). */
  financial_lock: string | null
  /** L4-7: tratamiento configurable por préstamo. */
  contract_folio: string | null
  interest_vat_mode: 'NONE' | 'ON_INTEREST'
  interest_vat_rate: string
  insurance_mode: 'NONE' | 'EXPENSE' | 'PREPAID'
  insurance_amount: string
  cancel_reason: string | null
  /** Seguro pagado por anticipado que falta devengar. */
  prepaid_insurance: string
}

export interface LoanPayment {
  id: string
  loan_id: string
  date: string
  amount: string
  principal_part: string
  interest_part: string
  interest_vat: string
  insurance: string
  insurance_mode: string
  installment_number: number | null
  financial_account_id: string
  status: 'ACTIVE' | 'REVERSED'
  reversal_reason: string | null
  created_at: string
}

export interface LoanPaymentSuggestion {
  installment_number: number
  principal: string
  interest: string
  interest_vat: string
  insurance: string
  insurance_mode: string
  total: string
}

/** Cuota de préstamo por vencer: sólo lectura, no es una cuenta por pagar. */
export interface LoanInstallment {
  loan_id: string
  lender: string
  description: string
  contract_folio: string | null
  number: number
  term_months: number
  due_date: string
  total: string
  principal: string
  interest: string
  interest_vat: string
  insurance: string
  overdue: boolean
}

export interface LoanScheduleRow {
  number: number
  due_date: string
  payment: string
  principal: string
  interest: string
  interest_vat: string
  insurance: string
  total: string
  balance: string
}

export interface LoanSchedule {
  loan_id: string
  monthly_payment: string
  rows: LoanScheduleRow[]
}

export interface AgingContact {
  contact_id: string
  name: string
  total: number
  oldest_days: number
  /** Un campo por tramo ("0-30", "31-60", "61-90", "+90"). */
  [bucket: string]: number | string
}

export interface AgingReport {
  as_of: string
  kind: 'receivable' | 'payable'
  buckets: string[]
  contacts: AgingContact[]
  totals: Record<string, number>
  total: number
  overdue: number
  average_days: number
  previous_average_days: number | null
  /** «vs hace un mes» sólo si hace un mes la empresa ya estaba en Atlas. */
  comparison?: ComparisonStatus
}

export interface NetWorthPoint {
  month: string
  assets: number
  liabilities: number
  net_worth: number
}

export interface NetWorth {
  as_of: string
  assets: ReportLine[]
  liabilities: ReportLine[]
  total_assets: number
  total_liabilities: number
  net_worth: number
  change_vs_previous_month: number
  series: NetWorthPoint[]
  /** El cambio del mes sólo si el cierre anterior ya es de después del arranque. */
  comparison?: ComparisonStatus
}

export interface JournalLine {
  id: string
  account_id: string
  debit: string
  credit: string
  description: string | null
}

export interface JournalEntry extends Dimensioned {
  id: string
  folio: string
  kind: 'INGRESO' | 'EGRESO' | 'DIARIO'
  date: string
  description: string
  reference: string | null
  source_type: string | null
  source_id: string | null
  status: string
  /** Ya tiene póliza espejo. */
  reversed: boolean
  /** Id de la póliza que este reverso deshace, o null. */
  reversal_of: string | null
  /** La póliza espejo que la deshizo, o null. */
  reversed_by: { id: string; folio: string; date: string } | null
  /** Folio de la póliza que este reverso deshace, o null. */
  reversal_of_folio: string | null
  /** R3-02: la póliza original que esta reemisión corrige, o null. */
  correction_of_id?: string | null
  lines: JournalLine[]
}

export interface LedgerAccount {
  id: string
  code: string
  name: string
  type: string
  parent_id: string | null
  active: boolean
  /** Número de la misma cuenta en el CONTPAQi del contador, o null. */
  contpaqi_code: string | null
  /** Código agrupador del SAT (Anexo 24), o null. */
  sat_code: string | null
  /** La sembró Atlas Financials al crear la empresa; las reglas la usan y no se desactiva. */
  system: boolean
  /** Tiene al menos una línea en el ledger; una cuenta así no se desactiva. */
  has_movements: boolean
  /** Acepta pólizas manuales (de detalle, activa y sin saldo espejo de un módulo); lo decide el backend. */
  manual_allowed: boolean
}

/** GET /accounting/opening-balance: la apertura viva y contra qué puede cuadrar. */
export interface OpeningBalance {
  /** La póliza de apertura vigente (sin reverso), o null si no hay. */
  entry: JournalEntry | null
  /** Cuentas de cuadre permitidas, en orden: ["3200", "3100"]. */
  balancing_codes: string[]
}

/** Un renglón de GET /periods/years. Montos como texto. */
export interface FiscalYear {
  year: number
  entries: number
  revenue: string
  expenses: string
  result: string
  closed: boolean
  /** Terminó, sigue abierto y es el siguiente en orden. */
  can_close: boolean
  /** Año anterior con resultados que sigue abierto y debe cerrarse primero, o null. */
  blocked_by: number | null
  /** Póliza de cierre vigente (sólo si está cerrado y tuvo resultados), o null. */
  closing_entry_id: string | null
  closing_folio: string | null
  /** Última reapertura, si el año está abierto después de haberse cerrado. */
  reopened_at: string | null
}

export interface TrialBalanceRow {
  code: string
  name: string
  type: string
  debit: number
  credit: number
  balance: number
}

export interface VatReport {
  start: string
  end: string
  vat_charged: number
  vat_creditable: number
  difference: number
  to_pay: number
  in_favor: number
  vat_pending_collection: number
  vat_pending_payment: number
  isr_withheld: number
  vat_withheld: number
  by_treatment: { expenses: VatTreatmentRow[]; income: VatTreatmentRow[] }
  unclassified_count: number
}

export interface VatTreatmentRow {
  treatment: TaxTreatment
  rate: number
  operations: number
  base: number
  tax: number
}

export interface CashProjection {
  start: string
  end: string
  opening_cash: number
  expected_inflows: number
  expected_outflows: number
  projected_cash: number
  shortfall_date: string | null
  /** Sólo lo registrado: saldos, cuentas por cobrar y por pagar. */
  points: CashProjectionPoint[]
  registered: {
    opening_cash: number
    inflows: number
    outflows: number
    projected_cash: number
    shortfall_date: string | null
  }
  /** R1·HU-22.a · Lo que aún no está registrado; nunca se suma a lo disponible. */
  assumptions: {
    items: CashProjectionAssumption[]
    inflows: number
    outflows: number
    net: number
    projected_cash_with_assumptions: number
    shortfall_date_with_assumptions: string | null
    points: { date: string; balance: number }[]
    explanation: string
  }
}

export type ProjectionBasis = 'registered' | 'assumption'

export interface CashProjectionPoint {
  date: string
  balance: number
  change: number
  description?: string
  basis: ProjectionBasis
  source: 'opening' | 'receivable' | 'payable'
  source_id?: string
}

export interface CashProjectionAssumption {
  date: string
  change: number
  cumulative: number
  description: string
  basis: 'assumption'
  source: 'recurring'
  source_id: string
  assumption: string
}

export interface Membership {
  organization_id: string
  role: string
  /** Facultad efectiva de autorizar (el dueño siempre la tiene). */
  can_authorize: boolean
  /** Facultad efectiva de reabrir periodos (punto 8 de La Fe). */
  can_reopen_periods: boolean
}

export interface MeResponse {
  user: User
  memberships: Membership[]
  organizations: Organization[]
}

export type PortfolioStatus = 'red' | 'amber' | 'green'

/** Una fila de la cartera: una empresa del usuario y lo que tiene pendiente. */
export interface PortfolioItem {
  organization_id: string
  name: string
  tax_id: string | null
  business_type: string | null
  role: string
  cash: string
  receivable: string
  payable_overdue: string
  /** "AAAA-MM" del último mes cerrado, o null si nunca ha cerrado uno. */
  last_closed_period: string | null
  previous_month_closed: boolean
  pending_proposals: number
  status: PortfolioStatus
  reasons: string[]
}

export interface SatCode {
  code: string
  name: string
}

// --- Asistente Atlas Financials sobre Claude (spec 2026-11-02) ---

export interface AssistantStatus {
  available: boolean
  reason: 'sin_llave' | 'deshabilitado' | 'sin_presupuesto' | null
  model: string
  model_name: string
  budget_usd: string
  spent_usd: string
  remaining_usd: string
}

export interface AssistantConversationLite {
  id: string
  title: string | null
  created_at: string
  updated_at: string
}

export interface AssistantStep {
  name: string
  ok: boolean
  summary: string | null
}

export interface AssistantAction {
  id: string
  tool_name: string
  summary: string
  args: Record<string, unknown>
  proposal_id: string | null
  proposal_kind: 'INCOME' | 'EXPENSE' | 'RECEIVABLE' | 'PAYABLE' | null
  status: 'PENDING' | 'APPROVED' | 'REJECTED'
  resolved_at: string | null
  created_at: string
}

export interface AssistantMessage {
  id: string
  role: 'user' | 'assistant'
  text: string | null
  steps: AssistantStep[]
  actions: AssistantAction[]
  stop_reason: string | null
  input_tokens: number
  output_tokens: number
  cost_usd: string
  created_at: string
}

export interface AssistantConversation {
  id: string
  title: string | null
  busy: boolean
  messages: AssistantMessage[]
  created_at: string
  updated_at: string
}

export interface AssistantUsageRow {
  key: string
  label: string
  calls: number
  cost_usd: string
}

export interface AssistantUsage {
  month: string
  budget_usd: string
  total_usd: string
  calls: number
  by_user: AssistantUsageRow[]
  by_day: AssistantUsageRow[]
}

// --- Importación -------------------------------------------------------------

export type ImportKind = 'TORONJA' | 'INCOMES' | 'EXPENSES' | 'CASH' | 'PAYABLES' | 'LOANS' | 'CASH_CUTS'
export type ImportBatchStatus = 'PREVIEW' | 'CONFIRMED' | 'DISCARDED'
export type ImportRowStatus = 'OK' | 'ERROR' | 'DUPLICATE' | 'SKIPPED' | 'CREATED'

export interface ImportSummary {
  rows: number
  ok: number
  errors: number
  duplicates: number
  skipped: number
  created: number
  /** Operaciones que se crearán (Toronja agrupa varios tickets en una). */
  operations: number
  /** Rango de fechas de lo que entra (AAAA-MM-DD), para enlazar las listas filtradas. */
  from: string | null
  to: string | null
}

export interface ImportRow {
  id: string
  row_number: number
  external_id: string | null
  payload: Record<string, unknown>
  status: ImportRowStatus
  message: string | null
  result_type: string | null
  result_id: string | null
}

export interface ImportBatch {
  id: string
  kind: ImportKind
  filename: string
  status: ImportBatchStatus
  mapping: Record<string, string>
  options: {
    columns?: string[]
    sheets?: string[]
    sheet?: string | null
    defaults?: Record<string, string>
  }
  summary: Partial<ImportSummary>
  confirmed_at: string | null
  created_at: string
}

export interface ImportBatchDetail extends ImportBatch {
  rows: Page<ImportRow>
}

export interface ImportSettings {
  toronja: {
    bank_account_id: string | null
    processor_account_id: string | null
    receivable_customer_id: string | null
    income_category_id: string | null
    /** Tratamiento de IVA de las ventas importadas (tasa 0); lo decide contabilidad. */
    income_tax_treatment: ToronjaTaxTreatment
  }
}

export type ToronjaTaxTreatment = Exclude<TaxTreatment, 'TAXED'>

export type HistoryAction =
  | 'CREATE'
  | 'UPDATE'
  | 'CANCEL'
  | 'PAY'
  | 'APPROVE'
  | 'REJECT'
  | 'DELETE'
  | 'CLOSE'
  | 'REOPEN'
  | 'REVERSE'
export type HistoryEntityType =
  | 'expense'
  | 'income'
  | 'payable'
  | 'receivable'
  | 'financial_account'
  | 'category'
  | 'proposal'
  | 'opening_balance'
  | 'transfer'
  | 'customer'
  | 'vendor'
  | 'period'
  | 'fiscal_year'
  | 'member'
  | 'organization'
  | 'import_settings'
  | 'reminder_settings'
  | 'project'
  | 'fixed_asset'
  | 'loan'

export interface HistoryFieldChange {
  field: string
  /** Nombre amigable en español ("Monto", "Categoría"). */
  label: string
  kind: 'money' | 'date' | 'text' | 'status' | 'bool' | 'rate' | 'ref' | 'role' | 'treatment'
  old: string | number | boolean | null
  new: string | number | boolean | null
  /** Referencias (categoría, cuenta…) ya resueltas a su nombre por el backend. */
  old_display: string | null
  new_display: string | null
}

export interface HistoryEvent {
  id: string
  entity_type: HistoryEntityType
  entity_id: string
  entity_label: string | null
  action: HistoryAction
  source: 'web' | 'assistant' | 'agent' | 'import' | 'approval' | 'system'
  reason: string | null
  user_id: string | null
  user_name: string | null
  created_at: string
  changes: HistoryFieldChange[]
}

// --- Inicio «Tablero del día» ------------------------------------------------

export type MoneyRowKey = 'central' | 'branches' | 'banks' | 'processor'
export type MoneyRowStatus = 'CONFIRMED' | 'PROVISIONAL' | 'TO_COLLECT' | 'TO_DEPOSIT' | null

export interface DashboardMoneyRow {
  key: MoneyRowKey
  label: string
  amount: string
  status: MoneyRowStatus
}

export interface DashboardMoney {
  total: string
  available: string
  in_transit: string
  previous_close: string
  delta: string
  rows: DashboardMoneyRow[]
  next_settlement: { account: string; amount: string; expected_on: string } | null
  needs_opening: boolean
  /** L3-4 · Cuentas de control, fuera del total y del Disponible. */
  control?: { total: string; accounts: { id: string; name: string; amount: string }[] } | null
}

export interface DashboardWeekDay {
  date: string
  amount: string
  pending_approval_amount: string
}

export interface DashboardWeekItem {
  payable_id: string
  due_date: string
  overdue: boolean
  vendor: string
  description: string
  amount: string
  running_balance: string
  approval: 'PENDING' | 'REQUIRED' | null
}

export interface DashboardWeek {
  start: string
  end: string
  /** null = la semana (lunes a domingo); un número = de hoy a N días (anticipación de la empresa). */
  lead_days?: number | null
  days: DashboardWeekDay[]
  items: DashboardWeekItem[]
  total: string
}

export interface DashboardPendingApproval {
  proposal_id: string
  summary: string
  amount: string | null
  requested_by_name: string | null
}

export interface DashboardApprovals {
  pending: DashboardPendingApproval[]
  can_authorize: boolean
}

export type BranchCutStatus = 'DELIVERED' | 'LATE' | 'MISSING' | 'NA'

export interface DashboardBranchRow {
  business_unit_id: string
  name: string
  sales: string
  share: string
  delta_pct: string | null
  delta_basis: 'previous_year' | 'avg_3m' | 'previous_period' | null
  sparkline: { date: string; value: string }[]
  cut: BranchCutStatus
}

export interface DashboardBranches {
  month: string | null
  origin: 'live' | 'historical'
  rows: DashboardBranchRow[]
  /** Con un periodo elegido, las ventas son de `start` a `end` (y `month` es null). */
  start?: string | null
  end?: string | null
}

export interface DashboardToday {
  period: DashboardPeriod
  money: DashboardMoney
  week: DashboardWeek
  approvals: DashboardApprovals
  branches: DashboardBranches
}

/** `GET /dashboard/attention`: lo que pide atención hoy (sólo conteos). */
export interface DashboardAttention {
  /** «Hoy» en la zona de la empresa. */
  today: string
  payables: {
    overdue_count: number
    overdue_amount: string
    upcoming_count: number
    upcoming_amount: string
    upcoming_days: number
  }
  unclassified: { income_count: number; expense_count: number }
  future_dated: { income_count: number; expense_count: number }
  open_months: { count: number; oldest: string | null }
  can_close_months: boolean
}

export interface AnalyticsSeriesPoint {
  period: string
  value: string
  origin: 'historical' | 'live'
  partial: boolean
}

export interface AnalyticsSeries {
  points: AnalyticsSeriesPoint[]
  previous: { period: string; value: string; origin: 'historical' | 'live' }[] | null
  /** Sin base completa en el año anterior: no hay «vs año pasado». */
  comparison?: ComparisonStatus | null
  target: { period: string; value: string }[] | null
  opening_date: string | null
  historical_available: boolean
  historical_note: string | null
}

/** Conciliación bancaria. Los importes llevan signo: entrada positiva, salida negativa. */
export interface BankTransactionBrief {
  id: string
  date: string
  description: string
  reference: string | null
  transaction_type: string
  amount: string
  status: string
}

export interface BankLine {
  id: string
  row_number: number
  date: string
  description: string
  reference: string | null
  amount: string
  status: 'PENDING' | 'MATCHED' | 'IGNORED'
  difference: string | null
  note: string | null
  resolution?: BankLineResolution | null
  source_type?: string | null
  source_id?: string | null
  matches: BankTransactionBrief[]
  suggestions: { kind: 'EXACT' | 'GROUP'; transactions: BankTransactionBrief[] }[]
}

export interface BankStatement {
  id: string
  financial_account_id: string
  account_name: string | null
  filename: string
  period_start: string
  period_end: string
  status: 'OPEN' | 'CLOSED' | 'CANCELLED'
  closing_balance: string | null
  closed_at: string | null
  created_at: string
  lines_count: number
  pending_count: number
  differences_count: number
}

export interface BankStatementDetail {
  statement: BankStatement
  /** Sólo al importar: renglones omitidos porque ya estaban cargados. */
  duplicates_skipped?: number
  summary: {
    lines_count: number
    deposits: string
    withdrawals: string
    pending_count: number
    matched_count: number
    ignored_count: number
    differences_count: number
    differences_total: string
    ignored_total: string
    book_balance: string | null
    closing_balance: string | null
    in_transit_in: string
    in_transit_out: string
    unexplained: string | null
    alerts: { kind: string; count: number; amount: string | null; message: string }[]
  }
  lines: BankLine[]
  in_transit: BankTransactionBrief[]
}

export interface BankStatementPreview {
  columns: string[]
  sheets: string[]
  sheet: string | null
  mapping: Record<string, string>
  problem: string | null
  total_rows: number
  skipped_count: number
  period_start: string | null
  period_end: string | null
  deposits: string
  withdrawals: string
  rows: BankPreviewRow[]
  /** Con la cuenta elegida: renglones que ya entraron con otro estado de cuenta. */
  new_count?: number
  duplicates_count?: number
  duplicates?: BankPreviewRow[]
  overlaps?: BankStatementOverlap[]
}

export interface BankStatementRef {
  statement_id: string
  filename: string
  created_at: string
  period_start: string
  period_end: string
}

export interface BankPreviewRow {
  row_number: number
  date: string
  description: string
  reference: string | null
  amount: string
  duplicate_of?: BankStatementRef | null
}

export interface BankStatementOverlap extends BankStatementRef {
  overlap_start: string
  overlap_end: string
  duplicates: number
}

// «Cuadrar con el saldo de hoy»: la apertura al corte que deja la cuenta en su saldo real.
export interface OpeningSuspectMovement {
  id: string
  date: string
  description: string
  transaction_type: string
  amount: string
  // Efecto en el saldo, en la naturaleza de la cuenta.
  signed_amount: string
}

export interface OpeningFromBalancePreview {
  account_id: string
  account_name: string
  is_liability: boolean
  opening_date: string
  as_of: string
  balance: string
  current_opening: string
  required_opening: string
  difference: string
  net_movements: string
  movement_count: number
  pre_cutoff_count: number
  pre_cutoff_amount: string
  warning: string | null
  is_negative: boolean
  message: string | null
  suspects: OpeningSuspectMovement[]
}

/* Novedades (R3-16): notas de versión de novedades/*.json, agrupadas por fecha. */
export interface ReleaseNote {
  id: string
  titulo: string
  modulo: string
  cambios: string[]
  unseen: boolean
}

export interface ReleaseGroup {
  fecha: string
  unseen: boolean
  notas: ReleaseNote[]
}

/** Lista 4 · 12: aviso previo (mantenimiento) vigente. */
export interface Notice {
  id: string
  titulo: string
  mensaje: string
  desde: string
  hasta: string
}

export interface NoticesResponse {
  items: Notice[]
}

export interface ReleasesResponse {
  items: ReleaseGroup[]
  total: number
  unseen_count: number
  latest: string | null
  last_seen: string | null
}

/** R3-04: corrección de una cuenta por pagar. Monto y fecha piden motivo y
 *  reemiten el registro con reverso; lo demás sólo cambia el dato. */
export interface PayableUpdate {
  amount?: string
  date?: string
  due_date?: string
  vendor_id?: string
  description?: string
  reference?: string | null
  notes?: string | null
  reason?: string
}

/** G6a (L3-1): corrección de una cuenta por cobrar. Monto, fecha e IVA piden
 *  motivo y reemiten el registro con reverso; lo demás sólo cambia el dato. */
export interface ReceivableUpdate {
  amount?: string
  tax_rate?: string
  date?: string
  due_date?: string
  customer_id?: string
  description?: string
  notes?: string | null
  reason?: string
}

/** Cancelar una cuenta por pagar: el reverso en la fecha de cada póliza o hoy. */
export type ReversalDateChoice = 'original' | 'today'

export interface PayableDebt extends Debt {
  reference?: string | null
}

/** R3-02 (G5): lo que registraría corregir algo pagado o cobrado, sin guardar. */
export interface CorrectionPreview {
  operation: {
    date: string
    description: string
    amount: string
    subtotal: string
    tax_rate: string
    tax_amount: string
    tax_treatment: TaxTreatment | null
    financial_account_id: string | null
  }
  entries: {
    /** Provisional: se asigna de verdad al guardar. */
    folio: string
    kind: 'INGRESO' | 'EGRESO' | 'DIARIO'
    date: string
    description: string
    role: 'REVERSAL' | 'REISSUE' | 'RECLASSIFICATION'
    lines: { account_code: string | null; account_name: string | null; debit: string; credit: string }[]
  }[]
  movements: {
    financial_account_id: string
    account_name: string | null
    transaction_type: string
    amount: string
    date: string
  }[]
  /** Corregir el monto llega al umbral y quien corrige no tiene facultad. */
  needs_authorization: boolean
  /** Lo fiscal antes → después (base, IVA, retenciones); null si no cambia. */
  taxes?: CorrectionTaxes | null
  /** Lo que hay que confirmar antes de guardar; null si nada. */
  tax_review?: CorrectionTaxReview | null
}

export interface TaxPair {
  before: string
  after: string
}

export interface RetentionState {
  base: string
  rate: string | null
  amount: string
}

export interface CorrectionTaxes {
  base: TaxPair
  tax_rate: TaxPair
  tax_amount: TaxPair
  retentions: { kind: string; before: RetentionState; after: RetentionState }[]
}

export interface CorrectionTaxReview {
  retention_review_required: boolean
  /** «noviembre de 2026», o null si no toca un mes anterior. */
  prior_month: string | null
  message: string | null
}

/** Cómo se resolvió un renglón conciliado (R3-14): ligado a lo que ya existía
 *  o creado desde el renglón (traspaso o liquidación de procesador). */
export type BankLineResolution = 'MATCH' | 'TRANSFER' | 'SETTLEMENT'

export interface BankSettlementPreview {
  processor_account_id: string
  processor_name: string
  bank_account_id: string
  bank_name: string
  date: string
  reference: string | null
  net_amount: string
  fee_rate: string | null
  /** NP3b · IVA de la comisión por omisión del procesador. */
  fee_tax_rate: string
  suggested_fee: string
  gross_amount: string
  available: string
  enough: boolean
  /** NP4 · Movimientos del banco del mismo monto que ya podrían ser este depósito. */
  existing_candidates: SettlementCandidate[]
}

// --- Ronda 3 · R2+R3: reportes ------------------------------------------------

/** R3-12: lo que el estado de resultados quitó por proyectos fuera de ingresos.
 *  `total_revenue + total_excluded` = ingresos de la balanza. */
export interface ProfitLossExclusion {
  excluded_project_ids: string[]
  excluded_revenue: ReportLine[]
  total_excluded: number
  /** L4-12: ingresos sueltos marcados «Excluido de ventas» (ya van en `total_excluded`). */
  excluded_incomes_count?: number
  excluded_incomes_total?: number
}

/** Los saldos iniciales existen desde la fecha de corte: un periodo que empieza
 *  antes no los trae al inicio, y si el corte cae dentro entran ese día. */
export interface CashFlowOpening {
  opening_in_period: number
  opening_date: string | null
}

/** R3-12: el proyecto no cuenta como ingreso en los reportes. */
export interface ProjectRevenueFlag {
  exclude_from_revenue: boolean
}

/** R3-12: Inicio sin los proyectos fuera de ingresos. */
export interface DashboardSummaryExclusion {
  excluded_revenue: number
  excluded_project_ids: string[]
}

// --- Importación: tipos de archivo (R3-07, R3-08) ----------------------------------

export interface ImportKindField {
  key: string
  label: string
  hint: string | null
  required: boolean
}

export interface ImportKindDefault {
  key: string
  label: string
  hint: string | null
}

/** Un tipo de archivo que se puede importar (`GET /api/imports/kinds`). */
export interface ImportKindInfo {
  code: ImportKind
  label: string
  description: string
  /** false: formato fijo, sin mapeo de columnas (Toronja). */
  mappable: boolean
  fields: ImportKindField[]
  required: string[]
  defaults: ImportKindDefault[]
}

/** L4-9: ventas cobradas por unidad y forma de cobro (`/reports/sales-by-method`). */
export interface SalesByMethod {
  start: string
  end: string
  columns: { key: string; label: string }[]
  units: ({ business_unit_id: string | null; name: string; total: string } & Record<string, string | null>)[]
  totals: Record<string, string>
}

/** L4-5 · Regularizar una cuenta de dinero contra patrimonio: vista previa de la póliza. */
export interface EquityRegularizationPreview {
  account_id: string
  account_name: string
  equity_account_id: string
  equity_account_code: string
  equity_account_name: string
  date: string
  balance_before: string
  /** Cambio del saldo de la cuenta de dinero: positivo sube, negativo baja. */
  delta: string
  balance_after: string
  lines: { code: string; name: string; debit: string; credit: string }[]
  explanation: string
}

export interface EquityRegularization {
  id: string
  date: string
  delta: string
  equity_code: string | null
  description: string
  folio: string
  journal_entry_id: string
  reversed: boolean
  reversal_folio: string | null
}
