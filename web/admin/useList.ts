import { onScopeDispose, ref, shallowRef } from 'vue'

// A newer filter/refresh supersedes the entire previous response, including errors and cursors.
export function useList<T>(fallback: string) {
  const rows = shallowRef<T[]>([])
  const busy = ref(false)
  const error = ref('')
  const before = ref(0)
  let revision = 0
  onScopeDispose(() => { revision++ })

  async function load(request: () => Promise<{ items: T[]; nextBefore?: number | null }>, more = false) {
    if (more && (busy.value || !before.value)) return
    const current = ++revision
    busy.value = true
    error.value = ''
    if (!more) {
      rows.value = []
      before.value = 0
    }
    try {
      const result = await request()
      if (current !== revision) return
      if (!Array.isArray(result.items)) throw new Error(fallback)
      rows.value = more ? rows.value.concat(result.items) : result.items
      before.value = result.nextBefore || 0
    } catch (e) {
      if (current === revision) error.value = (e instanceof Error && e.message) || fallback
    } finally {
      if (current === revision) busy.value = false
    }
  }
  return { rows, busy, error, before, load }
}
