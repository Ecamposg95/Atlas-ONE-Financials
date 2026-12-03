import { create } from 'zustand'

/** Confirmación o motivo que se le pide al usuario con el modal de la app, no
 *  con `window.confirm`/`window.prompt`: esos cuadros del navegador no llevan
 *  la marca, no se pueden estilizar y en un teléfono parecen un error. */
export interface DialogRequest {
  kind: 'confirm' | 'prompt'
  title: string
  message?: string
  /** Texto del botón que acepta: «Cancelar cuenta», «Revocar», «Borrar»… */
  confirmLabel?: string
  /** Botón que regresa sin hacer nada. */
  cancelLabel?: string
  /** La acción deshace o borra algo: el botón va en rojo. */
  danger?: boolean
  /** Sólo `prompt`: etiqueta del campo y mínimo de caracteres (el backend pide motivo). */
  inputLabel?: string
  placeholder?: string
  minLength?: number
  maxLength?: number
}

interface PendingDialog extends DialogRequest {
  id: number
  resolve: (value: string | boolean | null) => void
}

interface DialogState {
  current: PendingDialog | null
  queue: PendingDialog[]
  open: (request: DialogRequest) => Promise<string | boolean | null>
  settle: (value: string | boolean | null) => void
}

let nextId = 1

export const useDialogStore = create<DialogState>()((set, get) => ({
  current: null,
  queue: [],
  open: (request) =>
    new Promise((resolve) => {
      const dialog = { ...request, id: nextId++, resolve }
      if (get().current) set((state) => ({ queue: [...state.queue, dialog] }))
      else set({ current: dialog })
    }),
  settle: (value) => {
    const { current, queue } = get()
    current?.resolve(value)
    set({ current: queue[0] ?? null, queue: queue.slice(1) })
  },
}))

/** `await confirmDialog({...})` → true si el usuario aceptó. */
export async function confirmDialog(request: Omit<DialogRequest, 'kind'>): Promise<boolean> {
  return (await useDialogStore.getState().open({ ...request, kind: 'confirm' })) === true
}

/** `await promptDialog({...})` → el texto escrito (ya sin espacios a los lados) o null si canceló. */
export async function promptDialog(request: Omit<DialogRequest, 'kind'>): Promise<string | null> {
  const value = await useDialogStore.getState().open({ ...request, kind: 'prompt' })
  return typeof value === 'string' ? value : null
}
