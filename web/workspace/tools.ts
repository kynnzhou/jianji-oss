import { h, render } from 'vue'
import JjState from '../ui/JjState.vue'
import DailyReview from './DailyReview.vue'
import YearReview from './YearReview.vue'
import TemplateList from './TemplateList.vue'
import TrashList from './TrashList.vue'
import RevisionList from './RevisionList.vue'
import SmartWorkspace from './SmartWorkspace.vue'

// Loading, failure and content all use Vue's renderer, so switching states disposes the old view.
export function toolState(host: HTMLElement, error = '', onRetry?: () => void) {
  render(h(JjState, { busy: !error, error, empty: '', onRetry }), host)
}

export function daily(host: HTMLElement, props: InstanceType<typeof DailyReview>['$props']) {
  render(h(DailyReview, props), host)
}

export function year(host: HTMLElement, props: InstanceType<typeof YearReview>['$props']) {
  render(h(YearReview, props), host)
}

export function templates(host: HTMLElement, props: InstanceType<typeof TemplateList>['$props']) {
  render(h(TemplateList, props), host)
}

export function trash(host: HTMLElement, props: InstanceType<typeof TrashList>['$props']) {
  render(h(TrashList, props), host)
}

export function revisions(host: HTMLElement, props: InstanceType<typeof RevisionList>['$props']) {
  render(h(RevisionList, props), host)
}

export function smart(host: HTMLElement, props: InstanceType<typeof SmartWorkspace>['$props']) {
  render(h(SmartWorkspace, props), host)
}
