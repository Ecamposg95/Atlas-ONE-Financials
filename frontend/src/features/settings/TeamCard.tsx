/** Equipo: el backend distingue cinco roles desde el día uno; hasta ahora no
 *  había forma de asignarlos, así que Atlas Financials era de un solo usuario en la práctica. */

import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, errorMessage } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { SelectInput, TextInput } from '@/components/ui/Field'
import { Card } from '@/components/ui/Table'
import { ASSIGNABLE_ROLES, NO_PERMISSION, ROLE_INFO, roleLabel, usePermissions } from '@/lib/permissions'
import { toast } from '@/stores/toastStore'
import { confirmDialog } from '@/stores/dialogStore'

interface Member {
  id: string
  user_id: string
  name: string
  email: string
  role: string
  is_you: boolean
  can_authorize: boolean
  /** Punto 8 de La Fe: reabre meses y ejercicios cerrados. */
  can_reopen_periods: boolean
}

/** Roles que pueden llevar la marca de reabrir periodos. */
const REOPEN_ROLES = new Set(['OWNER', 'ADMIN', 'ACCOUNTANT'])

/** Nombres y descripciones de los roles: los mismos que en Mis empresas. */
const ROLES = ASSIGNABLE_ROLES.map((value) => ({ value, ...ROLE_INFO[value] }))

export function TeamCard() {
  const { canAdmin } = usePermissions()
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [form, setForm] = useState({
    email: '',
    name: '',
    role: 'MEMBER',
    password: '',
  })

  const { data } = useQuery({
    queryKey: ['members'],
    queryFn: async () =>
      (await api.get<{ items: Member[] }>('/organizations/current/members')).data.items,
  })

  function invalidate() {
    void queryClient.invalidateQueries({ queryKey: ['members'] })
  }

  const invite = useMutation({
    mutationFn: async () => {
      await api.post('/organizations/current/members', form)
    },
    onSuccess: () => {
      invalidate()
      setOpen(false)
      setError(null)
      setForm({ email: '', name: '', role: 'MEMBER', password: '' })
      toast(`Listo: ${form.name || form.email} ya tiene acceso.`, 'pos')
    },
    onError: (err) => setError(errorMessage(err)),
  })

  const changeRole = useMutation({
    mutationFn: async ({ id, role }: { id: string; role: string }) => {
      await api.patch(`/organizations/current/members/${id}`, { role })
    },
    onSuccess: () => {
      invalidate()
      toast('Rol actualizado.', 'pos')
    },
    onError: (err) => toast(errorMessage(err), 'neg'),
  })

  const setAuthorize = useMutation({
    mutationFn: async ({ id, can_authorize }: { id: string; can_authorize: boolean }) => {
      await api.patch(`/organizations/current/members/${id}`, { can_authorize })
    },
    onSuccess: invalidate,
    onError: (err) => toast(errorMessage(err), 'neg'),
  })

  const setReopen = useMutation({
    mutationFn: async ({ id, can_reopen_periods }: { id: string; can_reopen_periods: boolean }) => {
      await api.patch(`/organizations/current/members/${id}`, { can_reopen_periods })
    },
    onSuccess: () => {
      invalidate()
      void queryClient.invalidateQueries({ queryKey: ['periods', 'reopeners'] })
      void queryClient.invalidateQueries({ queryKey: ['me'] })
    },
    onError: (err) => toast(errorMessage(err), 'neg'),
  })

  const remove = useMutation({
    mutationFn: async (id: string) => {
      await api.delete(`/organizations/current/members/${id}`)
    },
    onSuccess: invalidate,
    onError: (err) => toast(errorMessage(err), 'neg'),
  })

  const members = data ?? []
  const me = members.find((member) => member.is_you)
  // La marca de reabrir la da el dueño o quien ya la tiene (y puede editar el equipo).
  const canGrantReopen = canAdmin && !!me && (me.role === 'OWNER' || me.can_reopen_periods)
  const anyReopener = members.some((member) => member.can_reopen_periods && REOPEN_ROLES.has(member.role))

  function reopenToggle(member: Member) {
    if (!REOPEN_ROLES.has(member.role)) return null
    if (!canGrantReopen) {
      return member.can_reopen_periods ? <span className="text-xs text-muted">Reabre periodos</span> : null
    }
    return (
      <label className="flex items-center gap-1.5 text-xs text-muted">
        <input
          type="checkbox"
          className="accent-accent"
          checked={member.can_reopen_periods}
          disabled={setReopen.isPending}
          onChange={(event) =>
            setReopen.mutate({ id: member.id, can_reopen_periods: event.target.checked })
          }
        />
        Reabre periodos
      </label>
    )
  }

  return (
    <Card className="mt-6 max-w-lg">
      <h2 className="font-display text-lg font-semibold">Equipo</h2>
      <p className="mt-1 text-sm text-muted">
        Quién entra a tu empresa y qué puede hacer. Tú decides el permiso de cada quien. "Autoriza"
        marca a quien aprueba lo que alcanza el umbral de Autorizaciones; el dueño siempre.
        "Reabre periodos" marca a quien puede reabrir un mes o ejercicio cerrado;{' '}
        {anyReopener
          ? 'solo ellos lo hacen.'
          : 'mientras no marques a nadie, lo hace el dueño, un administrador o el contador.'}
      </p>

      <div className="mt-4 divide-y divide-border">
        {members.map((member) => (
          <div key={member.id} className="flex flex-wrap items-center justify-between gap-2 py-3">
            <div className="min-w-0">
              <p className="truncate text-sm font-medium">
                {member.name}
                {member.is_you ? <span className="ml-2 text-xs text-muted">(tú)</span> : null}
              </p>
              <p className="truncate text-xs text-muted">{member.email}</p>
            </div>
            {member.role === 'OWNER' ? (
              <div className="flex items-center gap-2">
                <span className="rounded-full bg-accent-soft px-2 py-0.5 text-xs font-medium text-accent">
                  {roleLabel('OWNER')}
                </span>
                <span className="text-xs text-muted">Autoriza siempre</span>
                {reopenToggle(member)}
              </div>
            ) : !canAdmin ? (
              // Cambiar roles o quitar gente es del dueño o un administrador.
              <span className="rounded-full bg-surface-2 px-2 py-0.5 text-xs font-medium text-muted">
                {roleLabel(member.role)}
                {member.can_authorize ? ' · autoriza' : ''}
                {member.can_reopen_periods && REOPEN_ROLES.has(member.role) ? ' · reabre periodos' : ''}
              </span>
            ) : (
              <div className="flex items-center gap-2">
                <label className="flex items-center gap-1.5 text-xs text-muted">
                  <input
                    type="checkbox"
                    className="accent-accent"
                    checked={member.can_authorize}
                    disabled={setAuthorize.isPending}
                    onChange={(event) =>
                      setAuthorize.mutate({ id: member.id, can_authorize: event.target.checked })
                    }
                  />
                  Autoriza
                </label>
                {reopenToggle(member)}
                <select
                  value={member.role}
                  onChange={(event) =>
                    changeRole.mutate({ id: member.id, role: event.target.value })
                  }
                  className="rounded-lg border border-border bg-surface px-2 py-1 text-xs"
                >
                  {ROLES.map((role) => (
                    <option key={role.value} value={role.value}>
                      {role.label}
                    </option>
                  ))}
                </select>
                <Button
                  variant="ghost"
                  className="!px-2 !py-1 text-xs"
                  onClick={async () => {
                    const ok = await confirmDialog({
                      title: 'Quitar del equipo',
                      message: `¿Sacar a ${member.name} de la empresa? Pierde el acceso; lo que registró se queda.`,
                      confirmLabel: 'Quitar',
                      danger: true,
                    })
                    if (ok) remove.mutate(member.id)
                  }}
                >
                  Quitar
                </Button>
              </div>
            )}
          </div>
        ))}
      </div>

      {open ? (
        <form
          onSubmit={(event) => {
            event.preventDefault()
            invite.mutate()
          }}
          className="mt-4 space-y-3 border-t border-border pt-4"
        >
          {error ? <p className="text-sm text-neg">{error}</p> : null}
          <TextInput
            label="Nombre"
            placeholder="María Contreras"
            value={form.name}
            onChange={(event) => setForm({ ...form, name: event.target.value })}
            required
          />
          <TextInput
            label="Correo"
            type="email"
            placeholder="maria@empresa.mx"
            value={form.email}
            onChange={(event) => setForm({ ...form, email: event.target.value })}
            required
          />
          <SelectInput
            label="¿Qué va a poder hacer?"
            value={form.role}
            onChange={(event) => setForm({ ...form, role: event.target.value })}
            options={ROLES.map((role) => ({ value: role.value, label: role.label }))}
          />
          <p className="text-xs text-muted">
            {ROLES.find((role) => role.value === form.role)?.hint}
          </p>
          <TextInput
            label="Contraseña inicial"
            type="password"
            value={form.password}
            onChange={(event) => setForm({ ...form, password: event.target.value })}
            required
          />
          <p className="text-xs text-muted">
            Atlas Financials todavía no manda correos: entrégale esta contraseña y pídele que la cambie.
          </p>
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setOpen(false)}>
              Cancelar
            </Button>
            <Button type="submit" disabled={invite.isPending}>
              Agregar al equipo
            </Button>
          </div>
        </form>
      ) : canAdmin ? (
        <Button variant="secondary" className="mt-4" onClick={() => setOpen(true)}>
          + Agregar a alguien
        </Button>
      ) : (
        <p className="mt-4 text-xs text-muted">{NO_PERMISSION.admin}</p>
      )}
    </Card>
  )
}
