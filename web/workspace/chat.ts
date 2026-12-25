import { h, render } from 'vue'
import ChatFeed from './ChatFeed.vue'
import Proposal from './Proposal.vue'
import Reply from './Reply.vue'

// The live response is an independent sibling, so deltas never re-render message history.
export function chat(host: HTMLElement, props: InstanceType<typeof ChatFeed>['$props']) {
  for (const live of host.querySelectorAll('[data-live-reply]')) render(null, live)
  render(null, host)
  host.replaceChildren()
  render(h(ChatFeed, props), host)
}
export function stream(host: HTMLElement, html: string) {
  host.dataset.liveReply = ''
  render(h(Reply, {html, streaming:true}), host)
}
export function proposal(host: HTMLElement, props: InstanceType<typeof Proposal>['$props']) {
  host.dataset.liveReply = ''
  render(h(Proposal, props), host)
}
export function progress(host: HTMLElement, text = '', failed = false) {
  host.dataset.liveReply = ''
  render(h('div', {class:'msg-bubble'}, [h('span', {class:'agent-progress'}, text),
    failed ? null : h('span', {class:'msg-cursor'})]), host)
}
