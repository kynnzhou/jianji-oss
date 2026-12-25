import { h, render } from 'vue'
import Books from './Books.vue'
import Tags from './Tags.vue'
import NoteList from './NoteList.vue'
import EditorBody from './EditorBody.vue'
import TagChips from './TagChips.vue'
import Outline from './Outline.vue'
import type { List, NoteRow } from './types'

export function books(host: HTMLElement, props: InstanceType<typeof Books>['$props']) {
  render(h(Books, props), host)
}
export function tags(host: HTMLElement, props: InstanceType<typeof Tags>['$props']) {
  render(h(Tags, props), host)
}
const lists = new WeakMap<HTMLElement, List>()
export function notes(host: HTMLElement, props: List) {
  lists.set(host, props)
  render(h(NoteList, props), host)
}
// Retain row references: only the changed NoteContent is patched. Vue owns reorder too.
export function refresh(host: HTMLElement, row: NoteRow, before: string | null) {
  const list = lists.get(host)
  if (!list || !list.rows.some(r => r.id === row.id)) return false
  const rows = list.rows.filter(r => r.id !== row.id)
  const index = rows.findIndex(r => r.id === before)
  rows.splice(index < 0 ? rows.length : index, 0, row)
  notes(host, {...list, rows})
  return true
}
export function editor(host: HTMLElement, props: InstanceType<typeof EditorBody>['$props']) {
  // JJEd and the Markdown enhancement pipeline own their subtrees until a full note/mode switch.
  const chips = host.querySelector('#tagChips')
  if (chips) render(null, chips)
  render(null, host)
  host.replaceChildren()
  render(h(EditorBody, props), host)
}
export function chips(host: HTMLElement, props: InstanceType<typeof TagChips>['$props']) {
  render(h(TagChips, props), host)
}
export function outline(host: HTMLElement, props: InstanceType<typeof Outline>['$props']) {
  render(h(Outline, props), host)
}
