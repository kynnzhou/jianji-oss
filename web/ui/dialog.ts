import { h } from 'vue'
import { overlay } from './overlay'
import Dialog from './Dialog.vue'

export interface DialogOptions {
  title?: string; message?: string; icon?: string; danger?: boolean
  inputs?: Array<{
    label?: string; type?: string; value?: string | number; placeholder?: string
    autocomplete?: string; options?: Array<{ label: string; value: string | number }>
  }>
  actions: Array<{ text: string; cancel?: boolean; primary?: boolean; danger?: boolean; icon?: string }>
  validate?: (values: string[]) => string | undefined
}
export function dialog(opts: DialogOptions, admin = false) {
  return overlay<true | string[]>(opts.title || '确认', admin, (finish, uid) =>
    h(Dialog, { opts, admin, uid, finish }))
}
