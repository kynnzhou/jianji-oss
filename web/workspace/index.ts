import { render, h } from 'vue'
import AuthCard from './AuthCard.vue'
import SecurityForm from './SecurityForm.vue'
import SettingsCenter from './SettingsCenter.vue'
import Sessions from './Sessions.vue'
export { dialog } from '../ui/dialog'
export { closeOverlays } from '../ui/overlay'

type View = 'login' | 'register' | 'forgot' | 'pending'
let current: View = 'login'
export function auth(view: View, error = '') {
  current = view
  const root = document.getElementById('authScreen')
  if (root) render(h(AuthCard, { view, error }), root)
}
export function authError(error: string) { auth(current, error) }
export function settings(active: string) {
  const host = document.getElementById('userManageModal')
  if (host) render(h(SettingsCenter, {active}), host)
}
export function sessions(props: InstanceType<typeof Sessions>['$props']) {
  const root = document.getElementById('mySessionList')
  if (root) render(h(Sessions, props), root)
}
// Classic entry scripts bind to these permanent controls synchronously, before DOMContentLoaded.
auth('login')
settings('security')
const security = document.getElementById('securityModal')
if (security) render(h(SecurityForm), security)
export * from './notes'
export * from './chat'
export * from './tools'
