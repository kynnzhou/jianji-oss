export interface User {
  id: string
  name: string
  displayName?: string | null
  role: 'admin' | 'user'
  status?: 'disabled' | 'active'
  aiDailyLimit?: number | null
  aiEnabled?: boolean
  noteCount?: number
  lastLoginAt?: number | null
  createdAt?: number
}
export interface Invite {
  id: string
  state: 'active' | 'used' | 'expired'
  name: string
  token?: string
  expiresAt: number
}
export interface Audit {
  id: number
  ts: number
  actor?: string
  action: string
  detail?: string
  ip?: string
}
export interface Bridge {
  me: User
  get<T>(path: string): Promise<T>
  displayNameOf(user: User): string
  fmtDate(ts?: number | null): string
  fmtWhen(ts?: number | null): string
  fmtAuditTime(ts: number): string
  auditActions: string[]
  statusTitle: { enable: string; disable: string }
  userAction(user: User, action: string): Promise<void>
  newUser(): Promise<void>
  newInvite(): Promise<void>
  copyInvite(token: string): Promise<void>
  revokeInvite(id: string): Promise<void>
}
