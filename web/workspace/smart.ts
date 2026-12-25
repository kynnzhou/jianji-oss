export type SmartRow = {
  id: string; title: string; updated: string; pinned: boolean; tags: string[]; notebook: string; snippet: string
}
export type SmartGroup = { tag: string; rows: SmartRow[]; folded: boolean }
