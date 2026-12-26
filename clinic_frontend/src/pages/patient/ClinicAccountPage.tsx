import { useEffect, useState } from 'react'
import { FileHeart, LogOut, MessageCircle, ShieldCheck, UserRound } from 'lucide-react'
import { useI18n } from '../../../../shared/i18n'
import { localizeClinicalText, localizePersonName } from '../../../../shared/i18nData'
import { api, type Account } from '../../lib/api'

export function ClinicAccountPage({ account }: { account: Account }) {
  const { locale, bi } = useI18n()
  const [hint, setHint] = useState('')
  const [devices, setDevices] = useState<{ current: boolean; issued: number }[]>([])
  const [deviceBusy, setDeviceBusy] = useState(false)

  useEffect(() => {
    api<typeof devices>('clinic/auth/devices')
      .then(setDevices)
      .catch((e) => setHint(e.message))
  }, [])

  async function revokeDevices() {
    setDeviceBusy(true)
    setHint('')
    try {
      const result = await api<{ message: string }>('clinic/auth/devices/revoke-others', 'POST')
      setDevices(await api<typeof devices>('clinic/auth/devices'))
      setHint(result.message)
    } catch (error) {
      setHint((error as Error).message)
    } finally {
      setDeviceBusy(false)
    }
  }

  const primaryProfile = account.profiles.find((p) => p.relation_type === 'SELF') || account.profiles[0]
  const rawName = account.display_name || primaryProfile?.patient_name || ''
  const displayName = rawName ? localizePersonName(rawName, locale) : bi('就诊患者', 'Patient')

  return (
    <section className="panel space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-200 pb-4">
        <div className="flex items-center gap-3.5">
          <span className="flex h-12 w-12 items-center justify-center rounded-2xl bg-gradient-to-br from-teal-600 to-teal-700 text-white shadow-md">
            <UserRound size={24} aria-hidden="true" />
          </span>
          <div>
            <h1 className="!m-0 text-[22px] font-extrabold text-slate-900">{displayName}</h1>
            <p className="!m-0 mt-1 text-[13px] text-slate-500 flex flex-wrap items-center gap-2">
              {account.phone_masked && (
                <span>
                  {bi('手机号：', 'Mobile: ')}
                  {account.phone_masked}
                </span>
              )}
              <span className="inline-flex items-center gap-1 rounded-full bg-teal-50 border border-teal-200 px-2.5 py-0.5 text-[12px] font-semibold text-teal-800">
                <ShieldCheck size={13} aria-hidden="true" />
                {primaryProfile
                  ? bi('已同步数据中台个人档案', 'Synced with Data Hub Profile')
                  : bi('暂未绑定中台档案', 'No Linked Data Hub Profile')}
              </span>
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <a className="button" href="/clinic/records">
            <FileHeart size={15} aria-hidden="true" />
            {bi('查看我的 3D 口腔档案', 'My 3D Dental Records')}
          </a>
          <a className="button" href="/clinic/chat">
            <MessageCircle size={15} aria-hidden="true" />
            {bi('AI 智能客服', 'AI Concierge')}
          </a>
          <button
            type="button"
            className="primary"
            onClick={() =>
              api('clinic/auth/logout', 'POST')
                .then(() => location.assign('/clinic/login'))
                .catch((e) => setHint(e.message))
            }
          >
            <LogOut size={15} aria-hidden="true" />
            {bi('切换患者 / 退出登录', 'Switch Patient / Sign Out')}
          </button>
        </div>
      </div>

      {devices.length > 0 && (
        <div className="rounded-2xl border border-slate-200 bg-slate-50/70 p-4 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="!m-0 text-[15px] font-bold text-slate-800">{bi('当前活跃登录', 'Active Sessions')}</h2>
            {devices.some((device) => !device.current) && (
              <button type="button" disabled={deviceBusy} onClick={() => void revokeDevices()}>
                {deviceBusy ? bi('正在下线…', 'Signing out…') : bi('下线其他设备', 'Sign Out Other Devices')}
              </button>
            )}
          </div>
          <div className="space-y-1 text-[13px] text-slate-600">
            {devices.map((d, i) => (
              <p key={i} className="!m-0">
                {d.current ? bi('当前设备', 'This Device') : bi('其他设备', 'Other Device')} ·{' '}
                {bi('登录于 ', 'Signed in ')}
                {new Date(d.issued * 1000).toLocaleString(locale === 'en' ? 'en-US' : 'zh-CN', { hour12: false })}
              </p>
            ))}
          </div>
        </div>
      )}

      {hint && (
        <p role="status" className="!m-0 text-[13px] text-teal-800 bg-teal-50 border border-teal-200 rounded-xl px-3.5 py-2">
          {localizeClinicalText(hint, locale)}
        </p>
      )}
    </section>
  )
}
