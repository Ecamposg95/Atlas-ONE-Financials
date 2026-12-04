import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { TextInput } from '@/components/ui/Field'
import { Modal } from '@/components/ui/Modal'
import { PageHeader } from '@/components/ui/PageHeader'
import { Table, TableSkeleton } from '@/components/ui/Table'
import { TableFooter } from '@/components/ui/Pagination'
import { FiscalFields, ReadinessBadge, ReadinessPanel, type FiscalForm } from '@/features/fiscal/FiscalFields'
import { useVendorGroups } from '@/components/ui/VendorFilter'
import type { Contact, Page, PersonType } from '@/types/api'
import { usePermissions } from '@/lib/permissions'
import { toast } from '@/stores/toastStore'

interface Config {
  resource: 'customers' | 'vendors'
  title: string
  description: string
  singular: string
  emptyTitle: string
  emptyMessage: string
}

export const CUSTOMERS_CONFIG: Config = {
  resource: 'customers',
  title: 'Clientes',
  description: 'A quién le vendes.',
  singular: 'Cliente',
  emptyTitle: 'Aún no tienes clientes',
  emptyMessage: 'Da de alta a tus clientes para saber quién te compra y quién te debe.',
}

export const VENDORS_CONFIG: Config = {
  resource: 'vendors',
  title: 'Proveedores',
  description: 'A quién le compras.',
  singular: 'Proveedor',
  emptyTitle: 'Aún no tienes proveedores',
  emptyMessage: 'Da de alta a tus proveedores para saber a quién le compras y a quién le debes.',
}

const EMPTY_FORM = {
  name: '',
  legal_name: '',
  tax_id: '',
  email: '',
  phone: '',
  notes: '',
  fiscal_regime: '',
  fiscal_postal_code: '',
  default_cfdi_use: '',
  person_type: '' as PersonType | '',
  group_name: '',
  aliases: '',
}

type ContactForm = typeof EMPTY_FORM

/** Sólo de clientes: receptor de CFDI y tipo (R2·HU-18.a). */
const CUSTOMER_KEYS = ['fiscal_regime', 'fiscal_postal_code', 'default_cfdi_use', 'person_type'] as const
/** Sólo de proveedores: grupo (R2·HU-08.b) y otros nombres (R3-06). */
const VENDOR_KEYS = ['group_name', 'aliases'] as const

/** Otros nombres con que el proveedor aparece en los archivos que se importan. */
type VendorContact = Contact & { aliases?: string[] }

/** "VNSA, Vnsa Móvil" → ["VNSA", "Vnsa Móvil"]. */
function splitAliases(text: string): string[] {
  return text
    .split(',')
    .map((alias) => alias.trim())
    .filter(Boolean)
}

export const PERSON_TYPE_LABELS: Record<PersonType, string> = {
  INDIVIDUAL: 'Particular',
  COMPANY: 'Empresa',
}

const PERSON_TYPE_OPTIONS: { value: PersonType; title: string; detail: string }[] = [
  { value: 'INDIVIDUAL', title: 'Particular', detail: 'Una persona (persona física)' },
  { value: 'COMPANY', title: 'Empresa', detail: 'Una sociedad (persona moral)' },
]

/** "¿Particular o empresa?": se elige antes del nombre porque cambia qué datos fiscales se piden. */
function PersonTypeChoice({
  value,
  onChange,
}: {
  value: PersonType | ''
  onChange: (value: PersonType) => void
}) {
  return (
    <fieldset className="space-y-1">
      <legend className="mb-1 block text-[11px] font-semibold tracking-wide text-muted">
        ¿Es un particular o una empresa?
      </legend>
      <div className="grid grid-cols-2 gap-2" role="radiogroup">
        {PERSON_TYPE_OPTIONS.map((option) => {
          const checked = value === option.value
          return (
            <button
              key={option.value}
              type="button"
              role="radio"
              aria-checked={checked}
              onClick={() => onChange(option.value)}
              className={`rounded-panel border px-3 py-2.5 text-left transition-colors ${
                checked ? 'border-accent bg-accent-soft' : 'border-border bg-surface hover:bg-surface-2'
              }`}
            >
              <span className="block text-sm font-semibold">{option.title}</span>
              <span className="block text-xs text-muted">{option.detail}</span>
            </button>
          )
        })}
      </div>
    </fieldset>
  )
}

function formFrom(contact: Contact): ContactForm {
  return {
    name: contact.name,
    legal_name: contact.legal_name ?? '',
    tax_id: contact.tax_id ?? '',
    email: contact.email ?? '',
    phone: contact.phone ?? '',
    notes: contact.notes ?? '',
    fiscal_regime: contact.fiscal_regime ?? '',
    fiscal_postal_code: contact.fiscal_postal_code ?? '',
    default_cfdi_use: contact.default_cfdi_use ?? '',
    person_type: contact.person_type ?? '',
    group_name: contact.group_name ?? '',
    aliases: ((contact as VendorContact).aliases ?? []).join(', '),
  }
}

export function ContactsPage({ config }: { config: Config }) {
  const { canWrite } = usePermissions()
  const queryClient = useQueryClient()
  const [searchParams, setSearchParams] = useSearchParams()
  const [modalOpen, setModalOpen] = useState(searchParams.has('nuevo'))
  // `?q=` llega del buscador general (Ctrl K).
  const [search, setSearch] = useState(searchParams.get('q') ?? '')
  const [offset, setOffset] = useState(0)
  const [form, setForm] = useState<ContactForm>(EMPTY_FORM)
  const [editing, setEditing] = useState<Contact | null>(null)
  const [error, setError] = useState<string | null>(null)
  const isCustomer = config.resource === 'customers'
  const { data: groups } = useVendorGroups()
  const vendorGroups = isCustomer ? [] : (groups ?? [])
  // Alta de cliente: primero el tipo; el resto del formulario aparece al elegirlo.
  const choosingType = isCustomer && !editing && !form.person_type

  const { data, isLoading } = useQuery({
    queryKey: [config.resource, search, offset],
    queryFn: async () =>
      (
        await api.get<Page<Contact>>(`/${config.resource}`, {
          params: { ...(search ? { q: search } : {}), offset },
        })
      ).data,
  })

  const saveMutation = useMutation({
    mutationFn: async () => {
      const foreign: readonly string[] = isCustomer ? VENDOR_KEYS : CUSTOMER_KEYS
      const entries = Object.entries(form).filter(([key]) => !foreign.includes(key))
      if (editing) {
        // Sólo lo que cambió (un RFC viejo mal capturado no bloquea editar el teléfono);
        // lo vacío viaja como null para poder borrar un dato.
        const before = formFrom(editing)
        const payload = Object.fromEntries(
          entries
            .filter(([key, value]) => before[key as keyof ContactForm] !== value)
            .map(([key, value]) =>
              key === 'aliases' ? [key, splitAliases(value)] : [key, value === '' && key !== 'name' ? null : value],
            ),
        )
        await api.patch(`/${config.resource}/${editing.id}`, payload)
      } else {
        await api.post(
          `/${config.resource}`,
          Object.fromEntries(
            entries
              .filter(([, value]) => value !== '')
              .map(([key, value]) => [key, key === 'aliases' ? splitAliases(value) : value]),
          ),
        )
      }
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: [config.resource] })
      toast(editing ? `«${form.name}» actualizado.` : `«${form.name}» agregado a ${isCustomer ? 'tus clientes' : 'tus proveedores'}.`, 'pos')
      closeModal()
    },
    onError: (err) => setError(errorMessage(err)),
  })

  function openEdit(contact: Contact) {
    setEditing(contact)
    setForm(formFrom(contact))
    setError(null)
    setModalOpen(true)
  }

  function closeModal() {
    setModalOpen(false)
    setEditing(null)
    setForm(EMPTY_FORM)
    setError(null)
    if (searchParams.has('nuevo')) {
      searchParams.delete('nuevo')
      setSearchParams(searchParams, { replace: true })
    }
  }

  const items = data?.items ?? []

  return (
    <div>
      <PageHeader
        title={config.title}
        description={config.description}
        actions={
          <>
            {/* R2·HU-08.b: lo gastado con cada proveedor de un grupo ("Laboratorios de referencia"). */}
            {vendorGroups.length > 0 ? (
              <Link
                to="/proveedores/grupos"
                className="rounded-lg border border-border bg-surface px-3 py-2 text-sm font-medium hover:bg-surface-2"
              >
                Gastos por grupo
              </Link>
            ) : null}
            {canWrite ? <Button onClick={() => setModalOpen(true)}>+ {config.singular}</Button> : null}
          </>
        }
      >
        <input
          type="search"
          placeholder={`Buscar ${config.title.toLowerCase()}…`}
          value={search}
          onChange={(event) => {
            setSearch(event.target.value)
            setOffset(0)
          }}
          className="w-full max-w-xs rounded border border-border bg-surface px-3 py-2 text-sm"
        />
      </PageHeader>

      {isLoading ? (
        <TableSkeleton columns={5} />
      ) : items.length === 0 ? (
        <EmptyState
          title={config.emptyTitle}
          message={config.emptyMessage}
          action={
            canWrite ? (
              <Button onClick={() => setModalOpen(true)}>Agregar {config.singular.toLowerCase()}</Button>
            ) : undefined
          }
        />
      ) : (
        <Table
          headers={
            isCustomer
              ? ['Nombre', 'Tipo', 'RFC', 'Correo', 'Teléfono', 'Datos fiscales']
              : ['Nombre', 'Grupo', 'RFC', 'Correo', 'Teléfono']
          }
          footer={<TableFooter page={data!} onOffsetChange={setOffset} noun={config.title.toLowerCase()} />}
        >
          {items.map((contact) => (
            <tr
              key={contact.id}
              className={canWrite ? 'cursor-pointer hover:bg-surface-2/50' : undefined}
              onClick={canWrite ? () => openEdit(contact) : undefined}
              title={canWrite ? 'Ver y editar la ficha' : undefined}
            >
              <td className="px-4 py-2.5">
                <div className="font-medium">{contact.name}</div>
                {contact.legal_name ? <div className="text-xs text-muted">{contact.legal_name}</div> : null}
              </td>
              <td className="px-4 py-2.5 text-muted">
                {isCustomer
                  ? contact.person_type
                    ? PERSON_TYPE_LABELS[contact.person_type]
                    : 'Sin definir'
                  : (contact.group_name ?? '—')}
              </td>
              <td className="px-4 py-2.5 text-muted">{contact.tax_id ?? '—'}</td>
              <td className="px-4 py-2.5 text-muted">{contact.email ?? '—'}</td>
              <td className="px-4 py-2.5 text-muted">{contact.phone ?? '—'}</td>
              {isCustomer ? (
                <td className="px-4 py-2.5">
                  <ReadinessBadge readiness={contact.fiscal_readiness} />
                </td>
              ) : null}
            </tr>
          ))}
        </Table>
      )}

      <Modal
        title={editing ? editing.name : `Nuevo ${config.singular.toLowerCase()}`}
        open={modalOpen}
        onClose={closeModal}
      >
        <form
          onSubmit={(event) => {
            event.preventDefault()
            saveMutation.mutate()
          }}
          className="space-y-4"
        >
          {isCustomer ? (
            <PersonTypeChoice value={form.person_type} onChange={(person_type) => setForm({ ...form, person_type })} />
          ) : null}
          {choosingType ? null : (
            <>
              <TextInput
                label={form.person_type === 'COMPANY' ? 'Nombre comercial' : 'Nombre'}
                hint={
                  form.person_type === 'COMPANY'
                    ? 'Como le dices en el día a día; la razón social va en los datos fiscales.'
                    : undefined
                }
                required
                autoFocus
                value={form.name}
                onChange={(event) => setForm({ ...form, name: event.target.value })}
              />
              {isCustomer ? null : (
                <div className="grid grid-cols-2 gap-4">
                  <TextInput
                    label="Razón social (opcional)"
                    value={form.legal_name}
                    onChange={(event) => setForm({ ...form, legal_name: event.target.value })}
                  />
                  <TextInput
                    label="RFC (opcional)"
                    value={form.tax_id}
                    onChange={(event) => setForm({ ...form, tax_id: event.target.value })}
                  />
                </div>
              )}
              <div className="grid grid-cols-2 gap-4">
                <TextInput
                  label="Correo (opcional)"
                  type="email"
                  value={form.email}
                  onChange={(event) => setForm({ ...form, email: event.target.value })}
                />
                <TextInput
                  label="Teléfono (opcional)"
                  value={form.phone}
                  onChange={(event) => setForm({ ...form, phone: event.target.value })}
                />
              </div>
              {isCustomer ? null : (
                <>
                  <TextInput
                    label="Grupo (opcional)"
                    list="vendor-groups"
                    maxLength={80}
                    hint="Agrupa proveedores para ver sus gastos juntos; por ejemplo, Laboratorios de referencia."
                    value={form.group_name}
                    onChange={(event) => setForm({ ...form, group_name: event.target.value })}
                  />
                  <datalist id="vendor-groups">
                    {vendorGroups.map((group) => (
                      <option key={group.name} value={group.name} />
                    ))}
                  </datalist>
                  <TextInput
                    label="Otros nombres (separados por coma)"
                    hint="Como aparece en tus archivos, por ejemplo VNSA. Al importar se reconoce por cualquiera de ellos."
                    value={form.aliases}
                    onChange={(event) => setForm({ ...form, aliases: event.target.value })}
                  />
                </>
              )}
              <TextInput
                label="Notas (opcional)"
                value={form.notes}
                onChange={(event) => setForm({ ...form, notes: event.target.value })}
              />
              {isCustomer ? (
                <section className="space-y-3 border-t border-border pt-4">
                  <div>
                    <h3 className="text-sm font-semibold">Datos fiscales</h3>
                    <p className="text-xs text-muted">
                      {form.person_type === 'COMPANY'
                        ? 'Para facturarle a una empresa necesitas su RFC, razón social, régimen y código postal: vienen en su constancia de situación fiscal.'
                        : 'Si te pide factura, pídele su constancia de situación fiscal; si no, déjalos en blanco.'}
                    </p>
                  </div>
                  {editing ? <ReadinessPanel readiness={editing.fiscal_readiness} subject="Este cliente" /> : null}
                  <FiscalFields
                    receptor
                    personType={form.person_type}
                    form={form as FiscalForm}
                    onChange={(fiscal) => setForm({ ...form, ...fiscal, default_cfdi_use: fiscal.default_cfdi_use ?? '' })}
                  />
                </section>
              ) : null}
            </>
          )}
          {error ? <p className="text-sm text-neg">{error}</p> : null}
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="ghost" onClick={closeModal}>
              Cancelar
            </Button>
            <Button type="submit" disabled={saveMutation.isPending || choosingType}>
              Guardar
            </Button>
          </div>
        </form>
      </Modal>
    </div>
  )
}
