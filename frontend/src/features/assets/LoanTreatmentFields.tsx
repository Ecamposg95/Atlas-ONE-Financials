/** Tratamiento de un préstamo (L4-7): folio del contrato, IVA de los intereses
 *  y seguro. Lo decide la contadora para cada crédito; Atlas no supone uno. */

import { SelectInput, TextInput } from '@/components/ui/Field'

export interface LoanTreatment {
  contract_folio: string
  interest_vat_mode: string
  interest_vat_rate: string
  insurance_mode: string
  insurance_amount: string
}

export const EMPTY_TREATMENT: LoanTreatment = {
  contract_folio: '',
  interest_vat_mode: 'NONE',
  interest_vat_rate: '0.16',
  insurance_mode: 'NONE',
  insurance_amount: '0',
}

export const INSURANCE_LABELS: Record<string, string> = {
  NONE: 'No lleva seguro',
  EXPENSE: 'Gasto del mes',
  PREPAID: 'Pago anticipado (se devenga cada mes)',
}

export function LoanTreatmentFields({
  value,
  onChange,
}: {
  value: LoanTreatment
  onChange: (next: LoanTreatment) => void
}) {
  return (
    <div className="space-y-3 rounded border border-border p-3">
      <TextInput
        label="Folio del contrato (opcional)"
        placeholder="CS-2026-001"
        value={value.contract_folio}
        onChange={(event) => onChange({ ...value, contract_folio: event.target.value })}
      />
      <div className="grid gap-3 sm:grid-cols-2">
        <SelectInput
          label="¿Los intereses llevan IVA?"
          value={value.interest_vat_mode}
          onChange={(event) => onChange({ ...value, interest_vat_mode: event.target.value })}
          options={[
            { value: 'NONE', label: 'No llevan IVA' },
            { value: 'ON_INTEREST', label: 'Sí, IVA sobre el interés' },
          ]}
        />
        {value.interest_vat_mode === 'ON_INTEREST' ? (
          <TextInput
            label="Tasa de IVA (0.16 = 16%)"
            type="number"
            step="0.0001"
            min={0}
            max={1}
            value={value.interest_vat_rate}
            onChange={(event) => onChange({ ...value, interest_vat_rate: event.target.value })}
            required
          />
        ) : null}
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <SelectInput
          label="¿El seguro es gasto del mes o pago anticipado?"
          value={value.insurance_mode}
          onChange={(event) => onChange({ ...value, insurance_mode: event.target.value })}
          options={Object.entries(INSURANCE_LABELS).map(([key, label]) => ({ value: key, label }))}
        />
        {value.insurance_mode !== 'NONE' ? (
          <TextInput
            label="Seguro por cuota"
            type="number"
            step="0.01"
            min={0}
            value={value.insurance_amount}
            onChange={(event) => onChange({ ...value, insurance_amount: event.target.value })}
            required
          />
        ) : null}
      </div>
      <p className="text-xs text-muted">
        Pregúntale a tu contadora. Al registrar cada pago puedes cambiar los montos si el banco
        cobra otra cosa.
      </p>
    </div>
  )
}

export function treatmentPayload(value: LoanTreatment): Record<string, unknown> {
  return {
    contract_folio: value.contract_folio.trim() || null,
    interest_vat_mode: value.interest_vat_mode,
    interest_vat_rate: value.interest_vat_rate || '0',
    insurance_mode: value.insurance_mode,
    insurance_amount: value.insurance_mode === 'NONE' ? '0' : value.insurance_amount || '0',
  }
}
