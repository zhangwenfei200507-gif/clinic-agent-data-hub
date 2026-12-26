import { useEffect, useMemo, useRef, useState } from 'react'
import { AlertTriangle, Bot, CheckCircle2, Search, Sparkles, Stethoscope, UserPlus, Users, X } from 'lucide-react'
import { useI18n } from '../../../../shared/i18n'
import { localizeAge, localizeClinicalText, localizeGender, localizePersonName } from '../../../../shared/i18nData'
import { getClinicRoleLabel } from '../../../../shared/clinicalDict'
import { LanguageSwitch } from '../../../../shared/LanguageSwitch'
import { api, isSmsPhone, normalizeSmsPhone, type Channels } from '../../lib/api'
import { ToothMark } from '../../components/StaffHeader'

interface DemoPatientItem {
  patient_uuid: string
  full_name?: string
  display_label: string
  stable_code: string
  gender: string
  age_group: string
  age_months?: number | null
  age_years?: number | null
  age_display?: string
  branch_id: string
  lifecycle_stage: string
  last_visit_date: string | null
  has_alerts: boolean
  alert_count: number
}

export function ClinicLoginPage() {
  const { locale, isEn, bi } = useI18n()
  const staffEntry = location.pathname === '/staff/login' || new URLSearchParams(location.search).get('role') === 'staff'
  const [mode, setMode] = useState<'patient' | 'staff'>(staffEntry ? 'staff' : 'patient')
  const [channels, setChannels] = useState<Channels>()
  const [message, setMessage] = useState('')
  const [failed, setFailed] = useState(false)
  const [busy, setBusy] = useState(false)

  // 有档案患者：来自数据中台的全部已有档案下拉直选
  const [demoPatients, setDemoPatients] = useState<DemoPatientItem[]>([])
  const [loadingPatients, setLoadingPatients] = useState(false)
  const [patientFilter, setPatientFilter] = useState('')
  const [selectedPatientUuid, setSelectedPatientUuid] = useState('')

  // 无档案新患者建档弹窗状态
  const newPatientDialog = useRef<HTMLDialogElement>(null)
  const [dialogOpen, setDialogOpen] = useState(false)
  useEffect(() => { if (dialogOpen) newPatientDialog.current?.showModal() }, [dialogOpen])
  const [newName, setNewName] = useState('')
  const [newPhone, setNewPhone] = useState('')
  const [newGender, setNewGender] = useState<'FEMALE' | 'MALE' | 'UNKNOWN'>('FEMALE')
  const [newAge, setNewAge] = useState('32')
  const [newAllergies, setNewAllergies] = useState('')
  const [newMedications, setNewMedications] = useState('')
  const [newComplaint, setNewComplaint] = useState('')
  const [modalError, setModalError] = useState('')

  useEffect(() => {
    api<Channels>('clinic/auth/start')
      .then((c) => {
        setChannels(c)
        if (mode === 'patient' && c.patient_demo_login) {
          setLoadingPatients(true)
          api<{ total: number; items: DemoPatientItem[] }>('clinic/auth/demo-patients')
            .then((res) => {
              setDemoPatients(res.items || [])
              if (res.items?.length) {
                setSelectedPatientUuid(res.items[0].patient_uuid)
              }
            })
            .catch(() => {
              setDemoPatients([])
            })
            .finally(() => setLoadingPatients(false))
        }
      })
      .catch((e) => {
        setFailed(true)
        setMessage(e.message)
      })
  }, [mode])

  const filteredPatients = useMemo(() => {
    const kw = patientFilter.trim().toLowerCase()
    if (!kw) return demoPatients
    return demoPatients.filter((p) => {
      const locName = localizePersonName(p.display_label, locale).toLowerCase()
      const locAge = localizeAge(p.age_display || p.age_group, locale).toLowerCase()
      return (
        p.display_label.toLowerCase().includes(kw) ||
        locName.includes(kw) ||
        (p.full_name || '').toLowerCase().includes(kw) ||
        p.stable_code.toLowerCase().includes(kw) ||
        (p.age_display || '').toLowerCase().includes(kw) ||
        (p.age_group || '').toLowerCase().includes(kw) ||
        locAge.includes(kw)
      )
    })
  }, [demoPatients, patientFilter, locale])

  const selectedPatient = useMemo(
    () =>
      filteredPatients.find((p) => p.patient_uuid === selectedPatientUuid) ||
      filteredPatients[0] ||
      null,
    [filteredPatients, selectedPatientUuid],
  )

  async function enterAsSelectedPatient() {
    if (!selectedPatient) {
      setFailed(true)
      setMessage(bi('请先在下拉框中选择一位数据中台患者', 'Please select a patient record from the list first.'))
      return
    }
    setBusy(true)
    setFailed(false)
    setMessage('')
    try {
      await api('clinic/auth/demo', 'POST', {
        profile: 'linked',
        patient_uuid: selectedPatient.patient_uuid,
      })
      location.assign('/clinic/records')
    } catch (e) {
      setFailed(true)
      setMessage((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  function openNewPatientModal() {
    setModalError('')
    setDialogOpen(true)
  }

  const sampleIndex = useRef(0)

  function fillSampleNewPatient() {
    const samples = isEn
      ? [
          {
            name: 'Qingyu Lin',
            gender: 'FEMALE' as const,
            age: '34',
            allergies: 'Penicillin',
            medications: 'Aspirin',
            complaint: 'Missing lower-left tooth #36 after prior extraction; inquiring about Swiss implant pricing and consultation.',
          },
          {
            name: 'Zhiyuan Shen',
            gender: 'MALE' as const,
            age: '41',
            allergies: '',
            medications: 'Amlodipine',
            complaint: 'Lower-right tooth #46 sensitive to cold and heat for one week; requesting oral exam and X-ray.',
          },
          {
            name: 'Zhixia Xu',
            gender: 'FEMALE' as const,
            age: '27',
            allergies: 'Sulfonamides',
            medications: '',
            complaint: 'Recurrent swelling around lower-right wisdom tooth #48; inquiring about diagnostic imaging.',
          },
        ]
      : [
          {
            name: '林清羽',
            gender: 'FEMALE' as const,
            age: '34',
            allergies: '青霉素',
            medications: '阿司匹林',
            complaint: '左下36号牙已拔除缺牙，想咨询瑞士种植体价格与面诊流程',
          },
          {
            name: '沈知远',
            gender: 'MALE' as const,
            age: '41',
            allergies: '',
            medications: '氨氯地平',
            complaint: '右下46号牙冷热敏感隐痛一周，希望进行口腔检查与影像评估',
          },
          {
            name: '许知夏',
            gender: 'FEMALE' as const,
            age: '27',
            allergies: '磺胺类药物',
            medications: '',
            complaint: '右下48号智齿反复肿痛，咨询智齿相关检查项目',
          },
        ]
    const pick = samples[sampleIndex.current % samples.length]
    sampleIndex.current += 1
    const suffix = String(Math.floor(1000 + Math.random() * 9000))
    setNewName(pick.name)
    setNewPhone(`1391000${suffix}`)
    setNewGender(pick.gender)
    setNewAge(pick.age)
    setNewAllergies(pick.allergies)
    setNewMedications(pick.medications)
    setNewComplaint(pick.complaint)
    setModalError('')
  }

  async function submitNewPatientRegister(e: React.FormEvent) {
    e.preventDefault()
    if (!newName.trim()) {
      setModalError(bi('请填写患者姓名', 'Please enter patient full name.'))
      return
    }
    if (!isSmsPhone(newPhone)) {
      setModalError(bi('请填写 11 位大陆手机号（例如 13910008899）', 'Please enter a valid 11-digit mobile number (e.g. 13910008899).'))
      return
    }
    if (!newComplaint.trim()) {
      setModalError(bi('请填写本次就诊诉求或牙齿问题', 'Please enter your chief complaint or dental concern.'))
      return
    }
    setBusy(true)
    setModalError('')
    try {
      await api('clinic/auth/demo-register', 'POST', {
        full_name: newName.trim(),
        contact_phone: newPhone,
        gender: newGender,
        age_years: newAge ? Number(newAge) : undefined,
        allergies: newAllergies.trim(),
        medications: newMedications.trim(),
        chief_complaint: newComplaint.trim(),
      })
      newPatientDialog.current?.close()
      location.assign('/clinic/chat')
    } catch (err) {
      setModalError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  function change(next: 'patient' | 'staff') {
    setMode(next)
    setMessage('')
    setFailed(false)
    history.replaceState(null, '', next === 'staff' ? '/staff/login' : '/clinic/login')
  }

  const clinicTitle = channels?.clinic_name
    ? (isEn ? localizeClinicalText(channels.clinic_name, 'en') : channels.clinic_name)
    : bi('口腔诊所服务平台', 'Dental Clinic Platform')

  const selectedDisplayName = selectedPatient ? localizePersonName(selectedPatient.display_label, locale) : ''

  return (
    <main className="login relative">
      <div className="fixed top-4 right-4 z-30">
        <LanguageSwitch variant="clinic-login" />
      </div>

      <header className="brand">
        <ToothMark size={44} />
        <div className="flex flex-col leading-tight">
          <span>{clinicTitle}</span>
          <span className="text-[12px] font-medium text-teal-700 tracking-wide">
            {bi('智慧口腔门诊', 'Smart Dental Clinic')}
          </span>
        </div>
      </header>

      <section className="panel login-card">
        <h1>{mode === 'patient' ? bi('患者就诊入口', 'Patient Portal') : bi('员工登录', 'Staff Sign-In')}</h1>
        <p className="text-center text-[13px] text-slate-500 m-0 text-balance">
          {mode === 'patient'
            ? bi('选择已有档案，或为首次就诊的患者快速建档。', 'Select an existing record or register a new patient profile.')
            : bi('主治医生接诊开单，管理员查看收费与库存。', 'Dentists manage encounters & orders; admins oversee billing & stock.')}
        </p>

        <div role="group" aria-label={bi('登录身份', 'Sign-in Role')} className="segments">
          {(
            [
              ['patient', bi('患者入口', 'Patient')],
              ['staff', bi('员工入口', 'Staff')],
            ] as const
          ).map(([id, title]) => (
            <button key={id} type="button" aria-pressed={mode === id} disabled={busy} onClick={() => change(id)}>
              {title}
            </button>
          ))}
        </div>

        {mode === 'staff' ? (
          <div className="space-y-3">
            <div className="rounded-xl border border-teal-200 bg-teal-50/70 px-3.5 py-2.5 text-[12px] text-teal-900 flex items-center gap-2">
              <Bot className="h-4 w-4 text-teal-700 shrink-0" />
              <span>
                {bi(
                  '主治医师接诊、AI 影像分析与收费记录均实时同步归档。',
                  'Dentist encounters, AI imaging, and billing records sync to the Data Hub in real time.',
                )}
              </span>
            </div>
            <StaffSignIn />
          </div>
        ) : (
          <div className="space-y-4">
            {/* 模块 1：有档案患者姓名下拉直选 */}
            <div className="rounded-2xl border border-teal-200/90 bg-gradient-to-br from-[#f2fbf9] to-white p-4 space-y-3">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-teal-600 text-white">
                    <Users className="h-4 w-4" />
                  </span>
                  <div>
                    <h2 className="m-0 text-[15px] font-bold text-slate-900">{bi('已有就诊档案', 'Existing Patient Records')}</h2>
                    <p className="m-0 text-[12px] text-slate-500">
                      {bi(
                        `实时同步数据中台全部患者（共 ${demoPatients.length} 人）`,
                        `Synced live with Data Hub (${demoPatients.length} patient records)`,
                      )}
                    </p>
                  </div>
                </div>
              </div>

              {loadingPatients ? (
                <p className="text-[13px] text-slate-500 m-0" role="status">
                  {bi('正在从数据中台读取患者档案目录…', 'Loading patient directory from Data Hub…')}
                </p>
              ) : demoPatients.length > 0 ? (
                <div className="space-y-2.5">
                  <div className="relative">
                    <Search className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
                    <input
                      type="text"
                      value={patientFilter}
                      onChange={(e) => setPatientFilter(e.target.value)}
                      placeholder={bi('按姓名、编号或年龄搜索', 'Search by name, code, or age')}
                      className="w-full !pl-9 !min-h-[38px] !py-1.5 text-[13px]"
                    />
                  </div>

                  <label className="!m-0">
                    <span className="text-[12px] text-slate-600 block mb-1">
                      {bi('选择数据中台患者档案', 'Select Patient Profile')}
                    </span>
                    <select
                      aria-label={bi('选择数据中台患者档案', 'Select Patient Profile')}
                      value={selectedPatient?.patient_uuid || ''}
                      onChange={(e) => setSelectedPatientUuid(e.target.value)}
                      className="w-full text-[13px] font-medium"
                    >
                      {!filteredPatients.length && (
                        <option value="">{bi('查无匹配档案，请重新搜索', 'No matching records found')}</option>
                      )}
                      {filteredPatients.map((p) => {
                        const displayName = localizePersonName(p.display_label, locale)
                        const shortCode =
                          p.stable_code.length > 14
                            ? bi(`档案 ${p.stable_code.slice(-4)}`, `ID ${p.stable_code.slice(-4)}`)
                            : p.stable_code
                        const codeSuffix =
                          p.display_label !== p.stable_code
                            ? (isEn ? ` (${shortCode})` : `（${shortCode}）`)
                            : ''
                        return (
                          <option key={p.patient_uuid} value={p.patient_uuid}>
                            {displayName}
                            {codeSuffix}
                          </option>
                        )
                      })}
                    </select>
                  </label>

                  {selectedPatient && (
                    <div className="rounded-xl border border-slate-200 bg-white px-3 py-2 text-[12px] flex flex-wrap items-center justify-between gap-2">
                      <span className="font-semibold text-slate-800 inline-flex items-center gap-1.5">
                        <CheckCircle2 className="h-3.5 w-3.5 text-teal-600" />
                        <span>{selectedDisplayName}</span>
                        {selectedPatient.display_label !== selectedPatient.stable_code && !selectedPatient.stable_code.startsWith('GUEST') && (
                          <span className="text-slate-600 font-normal">{selectedPatient.stable_code}</span>
                        )}
                      </span>
                      <span className="text-slate-500">
                        {localizeGender(selectedPatient.gender, locale)} ·{' '}
                        {selectedPatient.age_display || selectedPatient.age_group
                          ? localizeAge(selectedPatient.age_display || selectedPatient.age_group, locale)
                          : bi('常规档案', 'Standard Profile')}
                        {selectedPatient.has_alerts && (
                          <span className="ml-1.5 inline-flex items-center gap-0.5 text-amber-700 font-semibold">
                            <AlertTriangle className="h-3 w-3" />
                            {bi('含临床警示', 'Clinical Alerts')}
                          </span>
                        )}
                      </span>
                    </div>
                  )}

                  <button
                    className="primary !mt-1"
                    type="button"
                    disabled={busy || !selectedPatient}
                    onClick={() => void enterAsSelectedPatient()}
                  >
                    <Sparkles className="h-4 w-4" />
                    <span>
                      {busy
                        ? bi('正在载入该患者档案…', 'Loading patient record…')
                        : selectedPatient
                          ? bi(`以 ${selectedPatient.display_label} 身份进入诊所`, `Enter Clinic as ${selectedDisplayName}`)
                          : bi('进入诊所', 'Enter Clinic')}
                    </span>
                  </button>
                </div>
              ) : (
                <p className="text-[13px] text-amber-800 bg-amber-50 rounded-xl p-3 m-0">
                  {bi(
                    '暂未读取到数据中台患者列表，请确认中台网关已启动，或先使用下方「无档案新患者建档」。',
                    'Unable to load the Data Hub patient directory. Ensure the gateway is running or register a new patient below.',
                  )}
                </p>
              )}
            </div>

            {/* 模块 2：无档案新患者弹窗建档 */}
            <div className="rounded-2xl border border-slate-200 bg-slate-50/70 p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <div className="flex items-start gap-2.5">
                <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-slate-800 text-white">
                  <UserPlus className="h-4 w-4" />
                </span>
                <div>
                  <h2 className="m-0 text-[14px] font-bold text-slate-900">{bi('首次就诊', 'First-Time Visit')}</h2>
                  <p className="m-0 text-[12px] text-slate-500">
                    {bi(
                      '先弹窗填写个人档案与牙齿诉求 → 自动存入用户档案并实时同步 AI 客服与数据中台清洗',
                      'Complete a quick intake form to sync your profile with the AI Concierge and Data Hub.',
                    )}
                  </p>
                </div>
              </div>
              <button
                type="button"
                disabled={busy}
                onClick={openNewPatientModal}
                className="shrink-0 !border-teal-600 !text-teal-700 hover:!bg-teal-50"
              >
                {bi('填写新客建档', 'New Patient Intake')}
              </button>
            </div>

            {message && (
              <p role={failed ? 'alert' : 'status'} className={failed ? 'login-alert' : 'clinic-sms-mode'}>
                {localizeClinicalText(message, locale)}
              </p>
            )}
          </div>
        )}
      </section>

      {/* 无档案新患者建档毛玻璃弹窗 */}
      {dialogOpen && (
        <dialog onClose={() => setDialogOpen(false)} ref={newPatientDialog} aria-labelledby="new-patient-modal-title">
          <form onSubmit={(e) => void submitNewPatientRegister(e)} className="register-form">
            <div className="flex items-start justify-between gap-2 pb-2 border-b border-slate-200">
              <div>
                <h2 id="new-patient-modal-title" className="m-0 text-[18px] font-bold text-slate-900">
                  {bi('首次就诊 · 新患者信息建档', 'First Visit · New Patient Registration')}
                </h2>
                <p className="m-0 mt-1 text-[12px] text-slate-500">
                  {bi(
                    '提交后将直接保存至患者档案与数据中台，并第一时间同步给 AI 客服及自动清洗引擎。',
                    'Your profile will be saved to the Data Hub and synced immediately with the AI Concierge.',
                  )}
                </p>
              </div>
              <button
                type="button"
                onClick={() => newPatientDialog.current?.close()}
                aria-label={bi('关闭弹窗', 'Close dialog')}
                className="!min-h-[34px] !p-1.5 !border-slate-200"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="register-fields space-y-3">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <label className="!m-0">
                  {bi('患者姓名 *', 'Full Name *')}
                  <input
                    required
                    maxLength={64}
                    value={newName}
                    onChange={(e) => setNewName(e.target.value)}
                    placeholder={bi('例如：林清羽', 'e.g., Qingyu Lin')}
                  />
                </label>
                <label className="!m-0">
                  {bi('联系手机号 *', 'Mobile Phone *')}
                  <input
                    required
                    type="tel"
                    value={newPhone}
                    onChange={(e) => setNewPhone(normalizeSmsPhone(e.target.value))}
                    placeholder={bi('11 位手机号', '11-digit mobile number')}
                  />
                </label>
                <label className="!m-0">
                  {bi('性别', 'Sex')}
                  <select
                    className="w-full"
                    value={newGender}
                    onChange={(e) => setNewGender(e.target.value as 'FEMALE' | 'MALE' | 'UNKNOWN')}
                  >
                    <option value="FEMALE">{bi('女', 'Female')}</option>
                    <option value="MALE">{bi('男', 'Male')}</option>
                    <option value="UNKNOWN">{bi('暂不透露', 'Prefer not to say')}</option>
                  </select>
                </label>
                <label className="!m-0">
                  {bi('年龄（岁）', 'Age (yrs)')}
                  <input
                    type="number"
                    min={1}
                    max={120}
                    value={newAge}
                    onChange={(e) => setNewAge(e.target.value)}
                    placeholder={bi('如 32', 'e.g., 32')}
                  />
                </label>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <label className="!m-0">
                  {bi('药物 / 材料过敏史（选填）', 'Drug / Material Allergies (Optional)')}
                  <input
                    maxLength={200}
                    value={newAllergies}
                    onChange={(e) => setNewAllergies(e.target.value)}
                    placeholder={bi('如：青霉素过敏（无则留空）', 'e.g., Penicillin (leave blank if none)')}
                  />
                </label>
                <label className="!m-0">
                  {bi('正在服用的药物（选填）', 'Current Medications (Optional)')}
                  <input
                    maxLength={200}
                    value={newMedications}
                    onChange={(e) => setNewMedications(e.target.value)}
                    placeholder={bi('如：华法林 / 阿司匹林', 'e.g., Warfarin / Aspirin')}
                  />
                </label>
              </div>

              <label className="!m-0">
                {bi('本次牙齿问题 / 就诊主诉 *', 'Dental Concern / Chief Complaint *')}
                <textarea
                  required
                  maxLength={500}
                  value={newComplaint}
                  onChange={(e) => setNewComplaint(e.target.value)}
                  placeholder={bi(
                    '例如：左下36号牙已拔除缺牙，想咨询种植体价格与面诊流程',
                    'e.g., Missing lower-left tooth #36; inquiring about implant pricing and exam workflow.',
                  )}
                />
              </label>

              {modalError && (
                <p role="alert" className="login-alert !m-0">
                  {localizeClinicalText(modalError, locale)}
                </p>
              )}
            </div>
            <div className="register-actions">
              <button type="button" onClick={fillSampleNewPatient} disabled={busy}>
                {bi('填充样本', 'Fill Sample')}
              </button>
              <button type="button" onClick={() => newPatientDialog.current?.close()} disabled={busy}>
                {bi('取消', 'Cancel')}
              </button>
              <button type="submit" className="primary" disabled={busy}>
                {busy ? bi('正在建档…', 'Registering…') : bi('建档并进入咨询', 'Register & Consult')}
              </button>
            </div>
          </form>
        </dialog>
      )}
    </main>
  )
}

const WORKSPACES: Record<string, string> = {
  ADMIN: '/settlement',
  DOCTOR: '/doctor/encounters',
}

interface DemoClinicStaff {
  employee_no: string
  display_name: string
  role: string
  branches: string[]
}

export function StaffSignIn() {
  const { locale, bi } = useI18n()
  const [accounts, setAccounts] = useState<DemoClinicStaff[]>([])
  const [loading, setLoading] = useState(true)
  const [selectedEmp, setSelectedEmp] = useState('')
  const [hint, setHint] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    api<{ items: DemoClinicStaff[] }>('doctor/auth/demo-accounts')
      .then((res) => {
        const available = (res.items || []).filter((item) => ['DOCTOR', 'ADMIN'].includes(item.role))
        setAccounts(available)
        setSelectedEmp(available[0]?.employee_no || '')
        if (!available.length) setHint('EMPTY_STAFF')
      })
      .catch(() => setHint('LOAD_STAFF_FAILED'))
      .finally(() => setLoading(false))
  }, [])

  const selected = useMemo(
    () => accounts.find((a) => a.employee_no === selectedEmp) || accounts[0] || null,
    [accounts, selectedEmp],
  )

  function enter(role: string) {
    const workspace = WORKSPACES[role]
    if (!workspace) throw new Error(bi('该入口仅开放给本门店主治医生和管理员', 'This portal is restricted to attending dentists and admins.'))
    location.replace(workspace)
  }

  async function submit() {
    if (!selected) return
    setHint('')
    setBusy(true)
    try {
      const x = await api<{ role: string }>('doctor/auth/login', 'POST', {
        employee_no: selected.employee_no,
      })
      enter(x.role)
    } catch (e) {
      setHint((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  if (loading) {
    return (
      <p className="text-[13px] text-slate-500 text-center py-3 m-0" role="status">
        {bi('正在读取本门店员工名单…', 'Loading clinic staff directory…')}
      </p>
    )
  }

  const displayHint =
    hint === 'EMPTY_STAFF'
      ? bi('当前门店暂无可登录的员工', 'No staff accounts available for this clinic.')
      : hint === 'LOAD_STAFF_FAILED'
        ? bi('读取员工名单失败，请刷新页面重试', 'Failed to load staff directory. Please refresh and try again.')
        : hint
          ? localizeClinicalText(hint, locale)
          : ''

  return (
    <div className="space-y-3">
      <label className="!m-0">
        <span className="inline-flex items-center gap-1.5 text-[12px] text-slate-600 mb-1">
          <Users className="h-3.5 w-3.5 text-teal-600" />
          {bi('选择员工', 'Select Staff Account')}
        </span>
        <select
          aria-label={bi('选择员工身份', 'Select staff account')}
          className="w-full text-[13px] font-medium"
          disabled={busy}
          value={selected?.employee_no || ''}
          onChange={(e) => {
            setSelectedEmp(e.target.value)
            setHint('')
          }}
        >
          {accounts.map((acc) => (
            <option key={acc.employee_no} value={acc.employee_no}>
              {acc.role === 'ADMIN' ? bi('管理员', 'Admin') : bi('主治医生', 'Attending Dentist')} ·{' '}
              {localizePersonName(acc.display_name, locale)} · {acc.employee_no}
            </option>
          ))}
        </select>
      </label>

      {selected && (
        <div className="rounded-xl border border-slate-200 bg-white px-3 py-2.5 text-[12px] flex flex-wrap items-center justify-between gap-2">
          <span className="font-semibold text-slate-800 inline-flex items-center gap-1.5">
            <Stethoscope className="h-3.5 w-3.5 text-teal-600" />
            <span>{localizePersonName(selected.display_name, locale)}</span>
          </span>
          <span className="inline-flex items-center gap-1 text-teal-700 font-medium">
            <CheckCircle2 className="h-3.5 w-3.5" />
            {getClinicRoleLabel(selected.role, locale)}
          </span>
        </div>
      )}

      <button type="button" className="primary w-full" disabled={busy || !selected} onClick={() => void submit()}>
        <Sparkles className="h-4 w-4" />
        <span>
          {busy
            ? bi('正在进入工作台…', 'Entering workspace…')
            : selected?.role === 'ADMIN'
              ? bi('进入收费与库存', 'Open Billing & Stock')
              : bi('进入接诊工作台', 'Open Dentist Workspace')}
        </span>
      </button>

      {displayHint && (
        <p className="login-alert" role="alert">
          {displayHint}
        </p>
      )}
    </div>
  )
}
