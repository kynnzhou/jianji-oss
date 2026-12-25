import type { Audit } from './types'
export interface Device {sid:string; ua?:string; ip?:string; lastUsedAt?:number}
export interface MemberActions {
  save(limit: number | null): Promise<string>
  sessions(): Promise<Device[]>
  audit(): Promise<Audit[]>
  revoke(device?: Device): Promise<string>
  when(timestamp?: number): string
}
