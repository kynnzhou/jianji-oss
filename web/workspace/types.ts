export interface NoteRow {
  id: string; label?: string; title: string; snippet: string; time: string; book?: string
  pinned?: boolean; mark?: {title:string; text:string}; hit?: string; tags: {name: string; hue: number}[]; extra?: number
  timeline?: boolean; heading?: string; count?: number
}
export interface Calendar {
  year: number; month: number; lead: number; today: string; selected: string
  days: {key: string; count: number}[]
}
export interface List {
  rows: NoteRow[]; current: string | null; selecting: boolean; selected: Set<string>
  empty?: string; timeline?: boolean; calendar?: Calendar
}

