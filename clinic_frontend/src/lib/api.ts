import { bi, getLocale } from '../../../shared/i18n'
import { localizeClinicalText } from '../../../shared/i18nData'

export interface Profile { link_id: string; patient_uuid: string; patient_name?: string; relation_type: 'SELF' | 'FAMILY_DELEGATE'; expires_at: string | null }
export interface Account { account_id: string; display_name?: string; phone_masked: string | null; providers: string[]; profiles: Profile[]; demo_new: boolean }
export interface Channels { sms_enabled: boolean; sms_test_mode: boolean; patient_demo_login: boolean; linked_demo_available: boolean; wechat_enabled: boolean; alipay_enabled: boolean; clinic_name: string; default_branch_id: string }

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) { super(message); this.status = status }
}

export function headers(doctor=false) {
  const name = doctor ? 'clinic_staff_csrf' : 'clinic_patient_csrf'
  const csrf = document.cookie.split('; ').find(v => v.startsWith(name+'='))?.substring(name.length+1) || ''
  return {'Content-Type':'application/json','X-CSRF-Token':csrf}
}

export async function api<T>(path: string, method='GET', body?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await fetch('/api/'+path, {method, credentials:'same-origin', signal,
    headers:headers(!path.startsWith('clinic/')), body:body===undefined?undefined:JSON.stringify(body)})
  if(!response.ok) {
    const data=await response.json().catch(()=>({}))
    if(response.status===401 && !path.includes('/auth/') && !path.endsWith('/me')) {
      location.assign(path.startsWith('clinic/')?'/clinic/login':'/staff/login')
    }
    const locale = getLocale()
    const detail = typeof data.detail === 'string' ? data.detail : ''
    const message = detail
      ? (locale === 'en' ? localizeClinicalText(detail, 'en') : detail)
      : bi('服务暂不可用，请稍后再试', 'Service temporarily unavailable. Please try again later.', locale)
    throw new ApiError(response.status, message)
  }
  return response.json()
}


export const isSmsPhone = (value: string) => /^1[3-9][0-9]{9}$/.test(value)
export function normalizeSmsPhone(value: string) {
  return value.normalize('NFKC').replace(/[\s-]+/g, '').replace(/^\+86/, '')
}

