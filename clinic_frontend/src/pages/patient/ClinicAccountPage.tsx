import { useEffect, useState } from 'react'
import { FileHeart, LogOut, MessageCircle, ShieldCheck, UserRound } from 'lucide-react'
import { api, type Account } from '../../lib/api'

export function ClinicAccountPage({ account }: { account: Account }) {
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
  const displayName = account.display_name || primaryProfile?.patient_name || '就诊患者'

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
              {account.phone_masked && <span>手机号：{account.phone_masked}</span>}
              <span className="inline-flex items-center gap-1 rounded-full bg-teal-50 border border-teal-200 px-2.5 py-0.5 text-[12px] font-semibold text-teal-800">
                <ShieldCheck size={13} aria-hidden="true" />
                {primaryProfile ? '已同步数据中台个人档案' : '暂未绑定中台档案'}
              </span>
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <a className="button" href="/clinic/records">
            <FileHeart size={15} aria-hidden="true" />
            查看我的 3D 口腔档案
          </a>
          <a className="button" href="/clinic/chat">
            <MessageCircle size={15} aria-hidden="true" />
            AI 智能客服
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
            切换患者 / 退出登录
          </button>
        </div>
      </div>

      {devices.length > 0 && (
        <div className="rounded-2xl border border-slate-200 bg-slate-50/70 p-4 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="!m-0 text-[15px] font-bold text-slate-800">当前活跃登录</h2>
            {devices.some((device) => !device.current) && (
              <button type="button" disabled={deviceBusy} onClick={() => void revokeDevices()}>
                {deviceBusy ? '正在下线…' : '下线其他设备'}
              </button>
            )}
          </div>
          <div className="space-y-1 text-[13px] text-slate-600">
            {devices.map((d, i) => (
              <p key={i} className="!m-0">
                {d.current ? '当前设备' : '其他设备'} · 登录于 {new Date(d.issued * 1000).toLocaleString('zh-CN')}
              </p>
            ))}
          </div>
        </div>
      )}

      {hint && (
        <p role="status" className="!m-0 text-[13px] text-teal-800 bg-teal-50 border border-teal-200 rounded-xl px-3.5 py-2">
          {hint}
        </p>
      )}
    </section>
  )
}
