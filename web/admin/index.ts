import { createApp, h, render } from 'vue'
import Admin from './Admin.vue'
import Registration from './Registration.vue'
import DeleteUser from './DeleteUser.vue'
import type { MemberActions } from './member'
import MemberDrawer from './MemberDrawer.vue'
import { overlay, closeOverlays } from '../ui/overlay'
import type { Bridge, User } from './types'
export { dialog } from '../ui/dialog'

export function mount(bridge: Bridge) {
  const app = createApp(Admin, { bridge })
  const panels = app.mount('#adminUi') as InstanceType<typeof Admin>
  const host = document.getElementById('viewRegister')!
  return {
    loadUsers: panels.loadUsers,
    users: panels.users,
    loadInvites: panels.loadInvites,
    loadAudit: panels.loadAudit,
    registration: (props: InstanceType<typeof Registration>['$props']) => render(h(Registration, props), host),
    dispose() { closeOverlays(); render(null, host); app.unmount() },
  }
}
export function deleteUser(u: User, dests: User[], remove: (dest: string | null) => Promise<void>) {
  return overlay(`删除用户「${u.name}」`, true, finish => h(DeleteUser, { u, dests, remove, close: () => finish(null) }))
}
export function drawer(u: User, title: string, date: string, actions: MemberActions) {
  return overlay(title, true, finish => h(MemberDrawer, {u, title, date, actions, close: () => finish(null)}))
}
