import { render, type VNode } from 'vue'

const stack: Array<() => void> = []
let seq = 0
export function closeOverlays() {
  for (const cancel of [...stack].reverse()) cancel()
}

// The host is the mask itself: no extra layout wrapper and no global app state.
export function overlay<T>(title: string, admin: boolean,
  view: (finish: (value: T | null) => void, id: string) => VNode) {
  return new Promise<T | null>(resolve => {
    const trigger = document.activeElement
    const mask = document.createElement('div')
    const root = admin ? document.getElementById('acDialogs') : document.body
    if (!root) return resolve(null)
    mask.id = 'uiDlg' + ++seq
    mask.className = admin ? 'ac-mask' : 'modal-mask ui-dlg-mask'
    const cancel = () => finish(null)
    const top = () => stack[stack.length - 1] === cancel
    function finish(value: T | null) {
      const index = stack.indexOf(cancel)
      if (index < 0) return
      const restore = top()
      stack.splice(index, 1)
      window.removeEventListener('keydown', key, true)
      render(null, mask)
      mask.remove()
      if (restore && trigger instanceof HTMLElement && trigger.isConnected) trigger.focus({ preventScroll: true })
      resolve(value)
    }
    function key(e: KeyboardEvent) {
      if (!top() || e.isComposing) return
      if (e.key === 'Escape') {
        e.preventDefault(); e.stopImmediatePropagation(); cancel()
      } else if (e.key === 'Tab') {
        const items = [...mask.querySelectorAll<HTMLElement>('input, textarea, select, button, [tabindex="0"]')]
          .filter(el => !el.matches(':disabled') && el.getClientRects().length)
        const first = items[0], last = items[items.length - 1]
        if (!mask.contains(document.activeElement) || document.activeElement === (e.shiftKey ? first : last)) {
          e.preventDefault(); e.stopPropagation(); (e.shiftKey ? last : first)?.focus()
        }
      }
    }
    root.append(mask)
    stack.push(cancel)
    mask.onclick = e => { if (top() && e.target === mask) cancel() }
    window.addEventListener('keydown', key, true)
    render(view(finish, mask.id), mask)
    const panel = admin ? mask.firstElementChild! : mask
    panel.setAttribute('role', 'dialog')
    panel.setAttribute('aria-modal', 'true')
    panel.setAttribute('aria-label', title)
    const initial = mask.querySelector<HTMLElement>('[data-initial]') || mask.querySelector<HTMLElement>('button')
    initial?.focus({ preventScroll: true })
    if (admin && initial instanceof HTMLInputElement) initial.select()
  })
}
