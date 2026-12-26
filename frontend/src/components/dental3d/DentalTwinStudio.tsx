import { useLayoutEffect, useRef, useEffect, useMemo, useState } from 'react'
import { AlertTriangle, ArrowRight, Bot, Camera, CheckCircle2, Eye, FileClock, Image as ImageIcon, ScanLine, Send, ShieldAlert, Sparkles } from 'lucide-react'
import { useI18n, type Locale } from '../../../../shared/i18n'
import { localizeClinicalText, localizePersonName, localizeToothName } from '../../../../shared/i18nData'
import { DentalTwin3DCanvas } from './DentalTwin3DCanvas'
import { CONDITION_ORDER, getScanModalityOptions, getToothConditionMeta, type DentalTwinData, type PatientReleasedDentalTwin, type ToothCondition, type ToothRecord } from './types'

export interface ToothDraftOverride {
  fdi: string
  condition: ToothCondition
  note: string
  patient_note: string
}

interface DentalTwinStudioProps {
  mode: 'hub' | 'imaging_capture' | 'doctor_review' | 'patient_view'
  theme?: 'dark' | 'light'
  layout?: 'side' | 'stacked'
  twinData?: DentalTwinData | null
  patientViewData?: PatientReleasedDentalTwin | null
  canEditAnnotations?: boolean
  submitting?: boolean
  onGoToImagingOrder?: () => void
  onSaveToHub?: (payload: {
    scan_modality: 'INTRAORAL_3D' | 'CBCT_3D' | 'PANORAMIC_MAPPED' | 'CLINICAL_CHART'
    teeth_state: ToothDraftOverride[]
    summary_note: string
    auto_release_for_patient?: boolean
    doctor_review_note?: string
    patient_friendly_summary?: string
  }) => Promise<void> | void
  onReleaseToPatient?: (payload: {
    snapshot_id?: string
    scan_modality: 'INTRAORAL_3D' | 'CBCT_3D' | 'PANORAMIC_MAPPED' | 'CLINICAL_CHART'
    teeth_state: ToothDraftOverride[]
    doctor_review_note: string
    patient_friendly_summary: string
  }) => Promise<void> | void
}

function formatAlertText(item: unknown, locale: Locale): string {
  const raw = alertContent(item)
  if (locale === 'en') return localizeClinicalText(raw, 'en')
  const labels: Record<string, string> = {ALLERGY_PENDING_VERIFY:'过敏史待核实', HIGH:'高危', MEDIUM:'中危', LOW:'低危'}
  return raw.replace(/\b[A-Z][A-Z_]+\b/g, key=>labels[key] || key)
}

function alertContent(item: unknown): string {
  if (typeof item === 'string') return item
  if (item && typeof item === 'object') {
    const obj = item as Record<string, unknown>
    const primary =
      obj.substance ||
      obj.name ||
      obj.condition ||
      obj.title ||
      obj.label ||
      obj.alert ||
      obj.message ||
      obj.note ||
      obj.description ||
      obj.summary ||
      obj.code
    const detail = obj.severity || obj.detail || (primary !== obj.note ? obj.note : undefined) || obj.description
    if (primary && detail && String(detail) !== String(primary)) {
      return `${String(primary)}（${String(detail)}）`
    }
    if (primary) return String(primary)
    const fallback = Object.values(obj)
      .filter((v) => typeof v === 'string' && v.trim())
      .map((v) => String(v).trim())
      .join(' · ')
    if (fallback) return fallback
  }
  return String(item)
}

export function DentalTwinStudio({
  mode,
  theme = 'dark',
  layout,
  twinData,
  patientViewData,
  canEditAnnotations = false,
  submitting = false,
  onGoToImagingOrder,
  onSaveToHub,
  onReleaseToPatient,
}: DentalTwinStudioProps) {
  const { locale, bi } = useI18n()
  const isPatientMode = mode === 'patient_view'
  const editable = mode === 'imaging_capture' || mode === 'doctor_review' || canEditAnnotations
  const isDark = theme === 'dark'
  const effectiveLayout = layout ?? (mode === 'doctor_review' || mode === 'imaging_capture' ? 'stacked' : 'side')

  const baseTeeth: ToothRecord[] = useMemo(() => {
    if (isPatientMode) return patientViewData?.teeth || []
    return twinData?.teeth || []
  }, [isPatientMode, patientViewData, twinData])

  const hasRealScan = Boolean(twinData?.latest_snapshot)
  const hasVerifiedClinicalHistory = useMemo(
    () =>
      baseTeeth.some(
        (t) =>
          t.verified_source === 'CLINICAL_VERIFIED' ||
          (t.timeline || []).some((ev) => ev.is_verified && !ev.is_patient_reported),
      ),
    [baseTeeth],
  )
  const hasAnyReportedHint = useMemo(
    () => baseTeeth.some((t) => t.has_patient_reported || t.has_conflict || t.condition !== 'HEALTHY'),
    [baseTeeth],
  )

  // 未由影像室完成实拍扫描时，医生端与纯新患者中台档案默认展示清晰引导空态，仅在主动点击时展开推演草图
  const [showDraftPreview, setShowDraftPreview] = useState(false)
  useEffect(() => {
    setShowDraftPreview(false)
  }, [twinData?.patient_uuid, twinData?.latest_snapshot?.snapshot_id])

  // 本地可编辑标注覆盖（允许影像师/医生实时点击任意牙位切换缺牙/补牙/种植等，3D 画面毫秒同步！）
  const [draftMap, setDraftMap] = useState<Record<string, ToothDraftOverride>>({})
  const [scanModality, setScanModality] = useState<'INTRAORAL_3D' | 'CBCT_3D' | 'PANORAMIC_MAPPED' | 'CLINICAL_CHART'>(
    'INTRAORAL_3D',
  )
  const [summaryNote, setSummaryNote] = useState('')
  const [aiScanPrompt, setAiScanPrompt] = useState('')
  const [doctorReviewNote, setDoctorReviewNote] = useState('')
  const [patientFriendlySummary, setPatientFriendlySummary] = useState('')
  const [editDrawerOpen, setEditDrawerOpen] = useState(mode === 'imaging_capture')
  const [selectedFdi, setSelectedFdi] = useState<string | null>(null)

  const identity = JSON.stringify([mode,twinData?.tenant_id,twinData?.branch_id,twinData?.patient_uuid])
  const remote = JSON.stringify([twinData?.latest_snapshot,patientViewData?.snapshot_id,
    baseTeeth.map(t=>[t.fdi,t.condition,t.imaging_note,t.patient_note])])
  const baseline = useRef({identity:'',remote:''})
  const dirty = useRef(false)
  const [conflict,setConflict] = useState(false)
  const [reload,setReload] = useState(0)
  useLayoutEffect(() => {
    if (baseline.current.identity === identity) {
      if (baseline.current.remote === remote) { setConflict(false); return }
      if (dirty.current) { setConflict(true); return }
    } else {
      setAiScanPrompt('')
      setSelectedFdi(null)
    }
    dirty.current=false
    baseline.current = {identity,remote}
    setConflict(false)
    setScanModality('INTRAORAL_3D')
    setSummaryNote('')
    setDoctorReviewNote('')
    setPatientFriendlySummary('')
    const initial: Record<string, ToothDraftOverride> = {}
    for (const t of baseTeeth) {
      if (t.condition !== 'HEALTHY' || t.imaging_note || t.patient_note) {
        initial[t.fdi] = {
          fdi: t.fdi,
          condition: t.condition,
          note: t.imaging_note || '',
          patient_note: t.patient_note || '',
        }
      }
    }
    setDraftMap(initial)
    if (twinData?.latest_snapshot) {
      setScanModality(twinData.latest_snapshot.scan_modality || 'INTRAORAL_3D')
      setSummaryNote(twinData.latest_snapshot.summary_note || '')
      setDoctorReviewNote(twinData.latest_snapshot.doctor_review_note || '')
      setPatientFriendlySummary(twinData.latest_snapshot.patient_friendly_summary || '')
    }
    setSelectedFdi((prev) => {
      if (prev && baseTeeth.some((t) => t.fdi === prev)) return prev
      const priority =
        baseTeeth.find((t) => t.has_conflict) ||
        baseTeeth.find((t) => t.is_missing || t.condition === 'MISSING') ||
        baseTeeth.find((t) => t.condition !== 'HEALTHY' || t.has_patient_reported) ||
        baseTeeth.find((t) => t.fdi === '36') ||
        baseTeeth[0]
      return priority?.fdi ?? null
    })
  }, [identity, remote, reload])

  const liveTeeth: ToothRecord[] = useMemo(() => {
    return baseTeeth.map((t) => {
      const ov = draftMap[t.fdi]
      if (!ov) return t
      const meta = getToothConditionMeta(ov.condition, locale)
      return {
        ...t,
        condition: ov.condition,
        condition_label: meta.label,
        is_missing: ov.condition === 'MISSING',
        imaging_note: ov.note,
        patient_note: ov.patient_note,
      }
    })
  }, [baseTeeth, draftMap, locale])

  const liveStats = useMemo(() => {
    const s = { total: liveTeeth.length || 32, healthy: 0, missing: 0, restored: 0, attention: 0, conflict: 0, reported: 0 }
    for (const t of liveTeeth) {
      if (t.condition === 'MISSING') s.missing += 1
      else if (['IMPLANT', 'ROOT_CANAL', 'CROWN', 'FILLING'].includes(t.condition)) s.restored += 1
      else if (['CARIES', 'IMPACTED', 'PERIO'].includes(t.condition)) s.attention += 1
      else s.healthy += 1
      if (t.has_conflict) s.conflict += 1
      if (t.has_patient_reported) s.reported += 1
    }
    return s
  }, [liveTeeth])

  const selectedTooth = useMemo(
    () => liveTeeth.find((t) => t.fdi === selectedFdi) || liveTeeth[0] || null,
    [liveTeeth, selectedFdi],
  )

  function updateToothDraft(fdi: string, patch: Partial<ToothDraftOverride>) {
    dirty.current=true
    setDraftMap((prev) => {
      const baseTooth = baseTeeth.find((t) => t.fdi === fdi)
      const current: ToothDraftOverride = prev[fdi] || {
        fdi,
        condition: baseTooth?.condition || 'HEALTHY',
        note: baseTooth?.imaging_note || '',
        patient_note: baseTooth?.patient_note || '',
      }
      const next: ToothDraftOverride = { ...current, ...patch }
      return { ...prev, [fdi]: next }
    })
  }

  function collectOverrides(): ToothDraftOverride[] {
    return Object.values(draftMap).filter(
      (item) => item.condition !== 'HEALTHY' || item.note.trim() !== '' || item.patient_note.trim() !== '',
    )
  }

  /** 本地智能口扫解析：从影像描述/患者口述一键生成全口 32 颗 3D 牙位（支持缺牙/种植/根管/补牙/阻生等） */
  function applyAiScanFromText(rawText: string) {
    const text = rawText.trim()
    if (!text) return
    const segments = text.split(/[，,。；;\n]+/).map((s) => s.trim()).filter(Boolean)
    const nextDraft: Record<string, ToothDraftOverride> = { ...draftMap }
    let matchedCount = 0

    for (const seg of segments) {
      const fdiMatches = Array.from(seg.matchAll(/(?<![0-9])([1-4][1-8])(?![0-9])/g)).map((m) => m[1])
      if (!fdiMatches.length) continue
      let cond: ToothCondition = 'HEALTHY'
      if (/种植|植体|士卓曼|诺贝尔|奥齿泰|implant/i.test(seg)) cond = 'IMPLANT'
      else if (/拔除|已拔|缺牙|缺失|失牙|missing|extract/i.test(seg)) cond = 'MISSING'
      else if (/根管|抽神经|RCT|root canal/i.test(seg)) cond = 'ROOT_CANAL'
      else if (/全瓷冠|牙冠|烤瓷|贴面|crown|veneer/i.test(seg)) cond = 'CROWN'
      else if (/补牙|树脂|充填|嵌体|fill|resin/i.test(seg)) cond = 'FILLING'
      else if (/阻生|水平阻生|低位阻生|智齿冠周|impacted/i.test(seg)) cond = 'IMPACTED'
      else if (/龋|蛀牙|虫牙|敏感|疼痛|caries|decay/i.test(seg)) cond = 'CARIES'
      else if (/牙周|松动|刮治|perio/i.test(seg)) cond = 'PERIO'
      for (const fdi of fdiMatches) {
        nextDraft[fdi] = { fdi, condition: cond, note: seg, patient_note: seg }
        matchedCount += 1
      }
    }
    if (matchedCount > 0) {
      dirty.current=true
      setDraftMap(nextDraft)
      setSummaryNote((prev) => prev || bi(`AI 口扫重建：${text}`, `AI Scan Reconstruction: ${text}`))
      const firstHit = Object.keys(nextDraft).find((k) => nextDraft[k].condition === 'MISSING') || Object.keys(nextDraft)[0]
      if (firstHit) setSelectedFdi(firstHit)
    }
  }

  function applyDemoFullScanPreset() {
    const sample = bi(
      '36已拔除缺牙，16种植体修复，26根管治疗完成，46树脂补牙充填，14浅龋待治，48近中阻生智齿',
      '36 missing extracted, 16 implant crown, 26 root canal completed, 46 composite filling, 14 caries lesion, 48 mesially impacted wisdom tooth',
    )
    setAiScanPrompt(sample)
    applyAiScanFromText(sample)
  }

  const allRiskAlerts = useMemo(() => {
    if (isPatientMode || !twinData) return []
    return [
      ...twinData.risk_alerts.clinical_alerts.map((x) => formatAlertText(x, locale)),
      ...twinData.risk_alerts.allergies.map((a) => `${bi('过敏史：', 'Allergy: ')}${formatAlertText(a, locale)}`),
    ]
  }, [isPatientMode, twinData, locale])

  const panelCardClass = isDark
    ? 'rounded-2xl border border-slate-800/90 bg-slate-900/75 text-slate-100'
    : 'rounded-2xl border border-slate-200/90 bg-white text-slate-900 shadow-[0_1px_3px_rgba(15,37,55,0.04)]'

  const mutedText = isDark ? 'text-slate-400' : 'text-slate-500'

  const inputClass = isDark
    ? 'mt-1 w-full rounded-xl border border-slate-700 bg-slate-950 px-3 py-2 text-[12.5px] text-slate-100 !min-h-[38px]'
    : 'mt-1 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-[12.5px] text-slate-900 !min-h-[38px]'

  const alertBanner =
    !isPatientMode && allRiskAlerts.length > 0 ? (
      <div
        className={`rounded-xl border px-3.5 py-2.5 text-[12.5px] flex items-start gap-2 ${
          isDark
            ? 'border-amber-500/40 bg-amber-950/45 text-amber-200'
            : 'border-amber-300 bg-amber-50 text-amber-950'
        }`}
      >
        <ShieldAlert className="h-4 w-4 shrink-0 mt-0.5 text-amber-600" />
        <div className="min-w-0 leading-relaxed">
          <strong className="mr-1.5">{bi('全身高危风险联动警示：', 'Systemic Clinical Risk Alerts:')}</strong>
          <span>{allRiskAlerts.join(bi('；', '; '))}</span>
        </div>
      </div>
    ) : null

  // =========================================================================
  // 场景 A：新患者 / 尚未经影像室拍片建模时的真实医疗空态（绝不凭空生成三维 图）
  // =========================================================================
  const shouldShowPendingScanGate =
    !isPatientMode &&
    !showDraftPreview &&
    ((mode === 'doctor_review' && !hasRealScan) || (mode === 'hub' && !hasRealScan && !hasVerifiedClinicalHistory))

  if (shouldShowPendingScanGate) {
    return (
      <div className="space-y-4">
        {alertBanner}

        <div
          className={`rounded-2xl border p-5 sm:p-6 space-y-5 ${
            isDark
              ? 'border-slate-800 bg-slate-900/80 text-slate-100'
              : 'border-teal-200/80 bg-gradient-to-br from-[#f4fbf9] via-white to-slate-50/70 text-slate-900'
          }`}
        >
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex items-start gap-3">
              <span
                className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl border ${
                  isDark
                    ? 'bg-teal-950/70 border-teal-500/35 text-teal-300'
                    : 'bg-teal-50 border-teal-200 text-teal-700'
                }`}
              >
                <ScanLine className="h-5 w-5" />
              </span>
              <div className="space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="text-[16px] font-bold m-0">{bi('该患者尚未拍摄 X 光片与生成 3D 牙位档案', 'No Radiograph or 3D Dental Chart Captured Yet')}</h3>
                  <span
                    className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-semibold border ${
                      isDark
                        ? 'bg-slate-800 text-slate-300 border-slate-700'
                        : 'bg-amber-50 text-amber-800 border-amber-200'
                    }`}
                  >
                    {bi('待 AI 拍片清洗', 'Awaiting AI Imaging')}
                  </span>
                </div>
                <p className={`text-[13px] m-0 leading-relaxed ${mutedText}`}>
                  {bi('暂无三维牙位快照。可在「检查」页签签发影像检查单并同步生成 3D 牙位档案。', 'No 3D tooth snapshot exists yet. Issue an imaging order in the Exam tab to generate a synchronized 3D chart.')}
                </p>
              </div>
            </div>
          </div>

          {/* 3 步全自动 Agent 临床闭环指引 */}
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            {[
              {
                step: '01',
                title: bi('医生按描述开具详细检查单', 'Doctor Issues Detailed Imaging Order'),
                desc: bi('在「检查」页签基于患者真实主诉与门诊检查，一键生成并签发 X 光检查申请单。', 'Create and sign an X-ray imaging order in the Exam tab based on clinical notes.'),
                active: true,
              },
              {
                step: '02',
                title: bi('影像 Agent 生成二维示意图', 'Imaging Agent Generates 2D Radiograph'),
                desc: bi('全景图展示上下牙列，根尖局部图展示目标牙和邻牙。', 'Panoramic views capture both arches while periapical views focus on target teeth.'),
                active: false,
              },
              {
                step: '03',
                title: bi('中台自动清洗为 3D 32 牙位图', 'Hub Auto-Reconstructs 3D 32-Tooth Twin'),
                desc: bi('将已有牙位标记同步到中台，供二维和三维视图对照。', 'Synchronizes findings to the Data Hub for 2D-to-3D clinical verification.'),
                active: false,
              },
            ].map((item) => (
              <div
                key={item.step}
                className={`rounded-xl border p-3.5 space-y-1 ${
                  item.active
                    ? isDark
                      ? 'border-teal-500/45 bg-teal-950/30'
                      : 'border-teal-300 bg-teal-50/60'
                    : isDark
                      ? 'border-slate-800 bg-slate-950/50'
                      : 'border-slate-200 bg-white'
                }`}
              >
                <div className="flex items-center gap-2">
                  <span
                    className={`inline-flex h-5 px-1.5 items-center justify-center rounded-md font-mono text-[11px] font-bold ${
                      item.active
                        ? 'bg-teal-600 text-white'
                        : isDark
                          ? 'bg-slate-800 text-slate-400'
                          : 'bg-slate-100 text-slate-500'
                    }`}
                  >
                    {item.step}
                  </span>
                  <strong className="text-[13px]">{item.title}</strong>
                </div>
                <p className={`text-[12px] m-0 leading-relaxed ${mutedText}`}>{item.desc}</p>
              </div>
            ))}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
            <div className="flex flex-wrap items-center gap-2.5">
              {mode === 'doctor_review' && onGoToImagingOrder && (
                <button
                  type="button"
                  onClick={onGoToImagingOrder}
                  className="dental-3d-btn inline-flex items-center gap-1.5 rounded-xl bg-[#0D9488] px-4 py-2 text-[13px] font-bold text-white shadow-sm hover:bg-[#0F766E] transition-colors cursor-pointer"
                >
                  <ScanLine className="h-4 w-4" />
                  <span>{bi('前往「检查」页签签发影像检查单', 'Go to Exam Tab to Issue Imaging Order')}</span>
                  <ArrowRight className="h-4 w-4" />
                </button>
              )}

              <button
                type="button"
                onClick={() => setShowDraftPreview(true)}
                className={`dental-3d-btn inline-flex items-center gap-1.5 rounded-xl border px-3.5 py-2 text-[12.5px] font-semibold transition-colors cursor-pointer ${
                  isDark
                    ? 'border-slate-700 bg-slate-800/80 text-slate-200 hover:border-teal-500'
                    : 'border-slate-300 bg-white text-slate-700 hover:border-teal-500 hover:text-teal-800'
                }`}
              >
                <Eye className="h-3.5 w-3.5" />
                <span>
                  {hasAnyReportedHint
                    ? bi('仅医生参考：预览中台自述推演草图（非实拍）', 'Clinician Preview: Hub Inferred Draft (Non-Scan)')
                    : bi('展开空口 3D 牙位草图（医生口内直检建档）', 'Open Blank 3D Chart for Direct Chairside Exam')}
                </span>
              </button>
            </div>
            <span className={`text-[11.5px] ${mutedText}`}>{bi('数据中台严格区分「影像室实拍扫描」与「患者自述推演」', 'Data Hub strictly separates Verified Scans from Patient-Reported Drafts')}</span>
          </div>
        </div>
      </div>
    )
  }

  // =========================================================================
  // 场景 B：单牙详情面板 + 逐牙直标面板（抽离以便 stacked / side 两种协调排版复用）
  // =========================================================================
  const showEditor = (mode === 'imaging_capture' || mode === 'doctor_review' || editDrawerOpen) && editable

  const selectedCondMeta = selectedTooth ? getToothConditionMeta(selectedTooth.condition, locale) : null

  const toothDetailSection = selectedTooth && selectedCondMeta ? (
    <div className="space-y-3.5">
      {/* 单牙标题 */}
      <div className="flex items-start justify-between gap-2 pb-3 border-b border-slate-500/15">
        <div className="flex items-center gap-2.5 min-w-0">
          <span
            className={`inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-xl font-mono text-[14px] font-bold border ${
              isDark
                ? 'bg-[#0D9488]/20 border-[#0D9488]/40 text-[#2dd4bf]'
                : 'bg-teal-50 border-teal-200 text-teal-800'
            }`}
          >
            {selectedTooth.fdi}
          </span>
          <div className="min-w-0">
            <h3 className="text-[15px] font-bold leading-tight m-0">
              {bi(`${selectedTooth.fdi}号牙 · ${selectedTooth.name_zh}`, `Tooth #${selectedTooth.fdi} · ${localizeToothName(selectedTooth.fdi, selectedTooth.name_zh, locale)}`)}
            </h3>
            <p className={`text-[12px] m-0 mt-0.5 ${mutedText}`}>
              {selectedTooth.arch === 'UPPER' ? bi('上颌', 'Maxillary') : bi('下颌', 'Mandibular')} ·{' '}
              {selectedTooth.side === 'LEFT' ? bi('左侧', 'Left') : bi('右侧', 'Right')} ·{' '}
              {selectedTooth.is_missing
                ? bi('3D 模型已呈现缺牙空槽', 'Rendered as an open extraction socket in 3D')
                : selectedCondMeta.description}
            </p>
          </div>
        </div>
      </div>

      {/* 状态徽章行 */}
      <div className="flex flex-wrap items-center gap-1.5">
        <span
          className="inline-flex items-center rounded-full px-2.5 py-0.5 text-[11.5px] font-semibold border"
          style={{
            backgroundColor: selectedCondMeta.badgeBg,
            color: isDark ? selectedCondMeta.colorHex : selectedCondMeta.badgeText,
            borderColor: selectedCondMeta.badgeBorder,
          }}
        >
          {selectedCondMeta.label}
        </span>
        {!isPatientMode && selectedTooth.has_conflict && (
          <span
            className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11.5px] font-semibold border ${
              isDark
                ? 'bg-rose-500/15 text-rose-300 border-rose-500/40'
                : 'bg-rose-50 text-rose-700 border-rose-200'
            }`}
          >
            <AlertTriangle className="h-3 w-3" />
            {bi('冲突已自动隔离', 'Conflict Auto-Isolated')}
          </span>
        )}
        {!isPatientMode && selectedTooth.has_patient_reported && (
          <span
            className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11.5px] font-semibold border ${
              isDark
                ? 'bg-amber-500/15 text-amber-300 border-amber-500/40'
                : 'bg-amber-50 text-amber-800 border-amber-200'
            }`}
          >
            {bi('患者自述层 (≤0.60)', 'Patient-Reported (≤0.60)')}
          </span>
        )}
      </div>

      {/* 单牙临床说明摘要 */}
      <div
        className={`rounded-xl border p-3 text-[12.5px] leading-relaxed ${
          isDark ? 'border-slate-800 bg-slate-950/60 text-slate-200' : 'border-slate-200 bg-slate-50/80 text-slate-800'
        }`}
      >
        <div className={`text-[11px] font-bold mb-1 ${mutedText}`}>{isPatientMode ? bi('医生说明', 'Clinician Note') : bi('该牙位状态摘要', 'Tooth Status Summary')}</div>
        <p className="m-0">{localizeClinicalText(selectedTooth.patient_note || selectedTooth.clinical_summary, locale)}</p>
      </div>

      {/* 临床演进时间轴（中台 / 医生 / 影像可见） */}
      {!isPatientMode && (
        <div className="space-y-2">
          <h4 className="text-[12.5px] font-bold flex items-center gap-1.5 m-0">
            <FileClock className="h-3.5 w-3.5 text-[#0D9488]" />
            <span>{bi(`该牙位临床演进与清洗留痕 (${selectedTooth.timeline?.length || 0})`, `Tooth Clinical Timeline & Audit (${selectedTooth.timeline?.length || 0})`)}</span>
          </h4>
          {!selectedTooth.timeline?.length ? (
            <p className={`text-[12px] m-0 ${mutedText}`}>{bi('该牙位暂无历史临床事件记录。', 'No historical clinical events recorded for this tooth.')}</p>
          ) : (
            <ul className="space-y-2 max-h-[190px] overflow-y-auto pr-1 list-none p-0 m-0">
              {selectedTooth.timeline.map((ev) => (
                <li
                  key={ev.event_id}
                  className={`rounded-xl border p-2.5 text-[12px] space-y-1 ${
                    ev.is_conflict
                      ? isDark
                        ? 'border-rose-500/45 bg-rose-950/30'
                        : 'border-rose-200 bg-rose-50'
                      : ev.is_patient_reported
                        ? isDark
                          ? 'border-amber-500/40 bg-amber-950/25'
                          : 'border-amber-200 bg-amber-50/70'
                        : isDark
                          ? 'border-slate-800 bg-slate-950/50'
                          : 'border-slate-200 bg-slate-50/80'
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-1 font-mono text-[11px]">
                    <span className={mutedText}>{ev.encounter_date || bi('近期记录', 'Recent')}</span>
                    <span
                      className={
                        ev.is_conflict
                          ? isDark
                            ? 'text-rose-400 font-bold'
                            : 'text-rose-700 font-bold'
                          : ev.is_patient_reported
                            ? isDark
                              ? 'text-amber-400 font-semibold'
                              : 'text-amber-800 font-semibold'
                            : isDark
                              ? 'text-teal-400 font-semibold'
                              : 'text-teal-700 font-semibold'
                      }
                    >
                      {ev.is_conflict
                        ? bi('冲突隔离', 'Conflict Isolated')
                        : ev.is_patient_reported
                          ? bi(`患者自述 ${ev.confidence_score.toFixed(2)}`, `Reported ${ev.confidence_score.toFixed(2)}`)
                          : bi(`已核验 ${ev.confidence_score.toFixed(2)}`, `Verified ${ev.confidence_score.toFixed(2)}`)}
                    </span>
                  </div>
                  <p className="m-0 leading-snug">{localizeClinicalText(ev.description, locale)}</p>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {/* 关联影像展示 */}
      {((!isPatientMode && (selectedTooth.linked_images?.length || 0) > 0) ||
        (isPatientMode && (patientViewData?.released_images?.length || 0) > 0)) && (
        <div className="space-y-2">
          <h4 className="text-[12.5px] font-bold flex items-center gap-1.5 m-0">
            <ImageIcon className="h-3.5 w-3.5 text-[#0D9488]" />
            <span>{bi('关联口腔影像', 'Linked Dental Radiographs')}</span>
          </h4>
          <div className="grid grid-cols-1 gap-2">
            {(isPatientMode ? patientViewData?.released_images || [] : selectedTooth.linked_images || [])
              .slice(0, 3)
              .map((img) => {
                const modLabel =
                  locale === 'en'
                    ? ({ PANORAMIC: 'Panoramic X-Ray', PERIAPICAL: 'Periapical X-Ray', BITEWING: 'Bitewing X-Ray', CBCT: 'CBCT 3D' }[String(img.modality)] || 'Dental Image')
                    : ({ PANORAMIC: '全景片', PERIAPICAL: '根尖片', BITEWING: '咬翼片', CBCT: '锥形束 CT' }[String(img.modality)] || '口腔影像')
                return (
                  <div
                    key={img.asset_id}
                    className={`rounded-xl border p-2.5 flex items-center justify-between gap-2 text-[12px] ${
                      isDark ? 'border-slate-800 bg-slate-950/60' : 'border-slate-200 bg-slate-50'
                    }`}
                  >
                    <div className="min-w-0">
                      <div className="font-semibold truncate">
                        {modLabel} · {localizeClinicalText(img.description || bi('口腔影像记录', 'Dental Imaging Record'), locale)}
                      </div>
                    </div>
                    <a
                      href={img.file_url}
                      target="_blank"
                      rel="noreferrer"
                      className="shrink-0 text-[#0D9488] font-semibold hover:underline"
                    >
                      {bi('查看影像', 'View Image')}
                    </a>
                  </div>
                )
              })}
          </div>
        </div>
      )}
    </div>
  ) : (
    <p className={`text-[13px] m-0 ${mutedText}`}>{bi('请在 3D 牙位模型中点击任意一颗牙齿查看详情。', 'Click any tooth in the 3D model to inspect details.')}</p>
  )

  const toothEditorSection =
    showEditor && selectedTooth ? (
      <div
        className={`rounded-2xl border p-4 space-y-3 ${
          isDark ? 'border-teal-500/35 bg-teal-950/20 text-slate-100' : 'border-teal-200/80 bg-[#f4fbf9] text-slate-900'
        }`}
      >
        <div className="flex items-center justify-between gap-2">
          <span className="text-[12.5px] font-bold">
            {bi(`标注 #${selectedTooth.fdi} 牙位 3D 状态`, `Annotate Tooth #${selectedTooth.fdi} Status`)}
          </span>
          <span className={`text-[11px] ${mutedText}`}>{bi('点击立即同步至 3D 牙弓', 'Syncs live to 3D arch')}</span>
        </div>

        <div className="grid grid-cols-3 gap-2">
          {CONDITION_ORDER.map((cond) => {
            const active = selectedTooth.condition === cond
            const condMeta = getToothConditionMeta(cond, locale)
            return (
              <button
                key={cond}
                type="button"
                onClick={() => updateToothDraft(selectedTooth.fdi, { condition: cond })}
                className={`dental-3d-btn inline-flex items-center justify-center rounded-xl px-2.5 py-2 text-[12px] font-semibold  border transition-all cursor-pointer ${
                  active
                    ? 'bg-[#0D9488] text-white border-[#0D9488] shadow-sm'
                    : isDark
                      ? 'bg-slate-900/90 text-slate-200 border-slate-700 hover:border-teal-400'
                      : 'bg-white text-slate-700 border-slate-200 hover:border-teal-400 hover:text-teal-800'
                }`}
              >
                {cond === 'MISSING' ? bi('缺牙', 'Missing') : condMeta.shortLabel}
              </button>
            )
          })}
        </div>

        <label className="block text-[12px] font-semibold !m-0">
          <span className={isDark ? 'text-slate-200' : 'text-slate-700'}>
            {mode === 'imaging_capture' ? bi('影像所见标注（同步至中台）', 'Imaging Findings Note (Synced to Hub)') : bi('临床标注备注', 'Clinical Annotation Note')}
          </span>
          <input
            type="text"
            maxLength={300}
            value={draftMap[selectedTooth.fdi]?.note ?? selectedTooth.imaging_note ?? ''}
            onChange={(e) => updateToothDraft(selectedTooth.fdi, { note: e.target.value })}
            placeholder={bi('例：36号牙已拔除牙槽骨愈合良好 / 近中邻面深龋', 'e.g., Tooth #36 extracted with healed socket / mesial deep caries')}
            className={inputClass}
          />
        </label>

        {mode === 'doctor_review' && (
          <label className="block text-[12px] font-semibold !m-0">
            <span className={isDark ? 'text-slate-200' : 'text-slate-700'}>
              {bi('给患者看的通俗说明（发送后患者点击该牙可见）', 'Patient-Friendly Note (Visible to Patient After Release)')}
            </span>
            <input
              type="text"
              maxLength={300}
              value={draftMap[selectedTooth.fdi]?.patient_note ?? selectedTooth.patient_note ?? ''}
              onChange={(e) => updateToothDraft(selectedTooth.fdi, { patient_note: e.target.value })}
              placeholder={bi('例：这颗大牙已拔除，建议复诊评估种植修复方案', 'e.g., This molar has been extracted; follow-up recommended for implant planning')}
              className={inputClass}
            />
          </label>
        )}
      </div>
    ) : null

  return (
    <div className="dental-3d-root space-y-4" onChangeCapture={()=>{dirty.current=true}}>
      {conflict && <div role="alert">{bi('牙位档案已有更新。当前草稿已保留，请核对后重新编辑。', 'The dental chart was updated remotely. Your draft is preserved; please verify before editing.')}
        <button type="button" onClick={()=>{dirty.current=false;setReload(n=>n+1)}}>{bi('放弃草稿并加载新版', 'Discard Draft & Reload')}</button>
      </div>}
      {/* 顶部全局状态统计条 + 影像建档状态徽章 */}
      <div className="flex flex-wrap items-center justify-between gap-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <span
            className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-[12px] font-bold border ${
              isDark
                ? 'bg-teal-950/60 text-teal-300 border-teal-500/35'
                : 'bg-teal-50 text-teal-800 border-teal-200'
            }`}
          >
            <Sparkles className="h-3.5 w-3.5" />
            {bi('3D 全景 32 颗 FDI 牙位数字孪生', '3D 32-Tooth FDI Dental Digital Twin')}
          </span>

          {!isPatientMode && twinData?.latest_snapshot ? (
            <span
              className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11.5px] font-semibold border ${
                twinData.latest_snapshot.status === 'RELEASED_TO_PATIENT'
                  ? isDark
                    ? 'bg-emerald-950/60 text-emerald-300 border-emerald-500/35'
                    : 'bg-emerald-50 text-emerald-800 border-emerald-200'
                  : isDark
                    ? 'bg-sky-950/60 text-sky-300 border-sky-500/35'
                    : 'bg-sky-50 text-sky-800 border-sky-200'
              }`}
            >
              <Camera className="h-3 w-3" />
              {localizeClinicalText(twinData.latest_snapshot.scan_modality_label, locale)} · {localizeClinicalText(twinData.latest_snapshot.status_label, locale)}
            </span>
          ) : !isPatientMode ? (
            <span
              className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11.5px] font-medium border ${
                isDark
                  ? 'bg-amber-950/50 text-amber-300 border-amber-500/35'
                  : 'bg-amber-50 text-amber-900 border-amber-200'
              }`}
            >
              <Bot className="h-3 w-3 text-amber-600" />
              {mode === 'imaging_capture'
                ? bi('影像室 3D 扫描建模台（提交后永久存入数据中台）', 'Imaging 3D Modeling Console (Archived Permanently to Hub)')
                : bi('非实拍推演预览（尚未收到影像室 3D 扫描档案）', 'Inferred Draft Preview (Awaiting Verified 3D Scan)')}
            </span>
          ) : patientViewData?.released ? (
            <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 text-emerald-800 border border-emerald-200 px-2.5 py-1 text-[11.5px] font-semibold">
              <CheckCircle2 className="h-3 w-3" />
              {bi(
                `${patientViewData.reviewed_by_name}已核对发布 · ${patientViewData.scan_modality_label}`,
                `Verified & Released by ${localizePersonName(patientViewData.reviewed_by_name, locale)} · ${localizeClinicalText(patientViewData.scan_modality_label, locale)}`,
              )}
            </span>
          ) : null}
        </div>

        {/* 精简计数胶囊 */}
        <div className="flex flex-wrap items-center gap-1.5 text-[11.5px] font-semibold tabular-nums">
          <span
            className={`rounded-lg px-2.5 py-1 border ${
              isDark ? 'bg-slate-900 border-slate-700 text-slate-300' : 'bg-slate-50 border-slate-200 text-slate-700'
            }`}
          >
            {bi('缺牙', 'Missing')} <strong className={isDark ? 'text-sky-400' : 'text-sky-700'}>{liveStats.missing}</strong>
          </span>
          <span
            className={`rounded-lg px-2.5 py-1 border ${
              isDark ? 'bg-slate-900 border-slate-700 text-slate-300' : 'bg-slate-50 border-slate-200 text-slate-700'
            }`}
          >
            {bi('修复/已治', 'Restored')} <strong className={isDark ? 'text-teal-400' : 'text-teal-700'}>{liveStats.restored}</strong>
          </span>
          <span
            className={`rounded-lg px-2.5 py-1 border ${
              isDark ? 'bg-slate-900 border-slate-700 text-slate-300' : 'bg-slate-50 border-slate-200 text-slate-700'
            }`}
          >
            {bi('待关注', 'Attention')} <strong className={isDark ? 'text-amber-400' : 'text-amber-700'}>{liveStats.attention}</strong>
          </span>
          {!isPatientMode && liveStats.conflict > 0 && (
            <span
              className={`rounded-lg px-2.5 py-1 border ${
                isDark
                  ? 'border-rose-500/45 bg-rose-500/15 text-rose-300'
                  : 'border-rose-200 bg-rose-50 text-rose-700'
              }`}
            >
              {bi('冲突隔离', 'Conflicts')} <strong>{liveStats.conflict}</strong>
            </span>
          )}
          {showDraftPreview && !hasRealScan && (
            <button
              type="button"
              onClick={() => setShowDraftPreview(false)}
              className={`dental-3d-btn rounded-lg border px-2.5 py-1 text-[11.5px] font-semibold  cursor-pointer ${
                isDark
                  ? 'border-slate-700 bg-slate-800 text-slate-200 hover:border-teal-400'
                  : 'border-slate-300 bg-white text-slate-700 hover:border-teal-500'
              }`}
            >
              {bi('收起预览', 'Hide Preview')}
            </button>
          )}
          {editable && mode === 'hub' && (
            <button
              type="button"
              onClick={() => setEditDrawerOpen((v) => !v)}
              className="dental-3d-btn rounded-lg px-2.5 py-1  bg-[#0D9488] text-white font-semibold hover:bg-[#0F766E] cursor-pointer"
            >
              {editDrawerOpen ? bi('退出直标模式', 'Exit Edit Mode') : bi('标注牙位状态', 'Annotate Teeth')}
            </button>
          )}
        </div>
      </div>

      {/* 医生预览草图时的温和提醒条 */}
      {mode === 'doctor_review' && !hasRealScan && showDraftPreview && (
        <div
          className={`rounded-xl border px-3.5 py-2.5 text-[12.5px] flex flex-wrap items-center justify-between gap-2 ${
            isDark
              ? 'border-sky-500/40 bg-sky-950/35 text-sky-200'
              : 'border-sky-200 bg-sky-50 text-sky-900'
          }`}
        >
          <span>{bi('当前为医生参考草图（尚未收到影像室实拍扫描）。建议先在「检查」页签开具影像检查单，也可直接进行口内直检标注建档。', 'Clinician reference draft (no verified scan received yet). Issue an imaging order in Exam or chart directly chairside.')}</span>
          {onGoToImagingOrder && (
            <button
              type="button"
              onClick={onGoToImagingOrder}
              className="dental-3d-btn rounded-lg bg-sky-600 px-3 py-1 text-[12px] font-semibold text-white  hover:bg-sky-700 cursor-pointer"
            >
              {bi('去开具影像检查单 →', 'Issue Imaging Order →')}
            </button>
          )}
        </div>
      )}

      {/* 全局高危用药/过敏警示条（非患者视角） */}
      {alertBanner}

      {/* 患者端医生总说明 */}
      {isPatientMode && patientViewData?.doctor_summary && (
        <div className="rounded-xl border border-teal-200 bg-teal-50/70 px-4 py-3 text-[13px] text-teal-950">
          <strong className="block mb-1">{bi('接诊医师全口说明', 'Attending Dentist Summary')}</strong>
          <p className="m-0 leading-relaxed">{localizeClinicalText(patientViewData.doctor_summary, locale)}</p>
        </div>
      )}

      {/* 影像室专属：AI 一键模拟口扫 / 描述解析生成 3D 32 颗牙位 */}
      {mode === 'imaging_capture' && (
        <div
          className={`rounded-2xl border p-4 space-y-2.5 ${
            isDark ? 'border-teal-500/35 bg-teal-950/20 text-slate-100' : 'border-teal-200 bg-[#f4fbf9] text-slate-900'
          }`}
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-[13px] font-bold inline-flex items-center gap-1.5">
              <Sparkles className="h-4 w-4 text-[#0D9488]" />
              {bi('本地 AI 智能拍片建模（按影像描述一键生成 3D 32 颗牙位，生成后可逐牙微调）', 'Local AI 3D Dental Reconstruction (Parse findings into 32 teeth, then refine per tooth)')}
            </span>
            <button
              type="button"
              onClick={applyDemoFullScanPreset}
              className="dental-3d-btn rounded-lg border border-teal-500/50 bg-teal-50 px-3 py-1 text-[12px] font-semibold text-teal-800  hover:bg-[#0D9488] hover:text-white transition-colors cursor-pointer"
            >
              {bi('一键填充全口典型口扫模板', 'Load Typical Full-Arch Template')}
            </button>
          </div>
          <div className="flex flex-wrap gap-2">
            <input
              type="text"
              value={aiScanPrompt}
              onChange={(e) => setAiScanPrompt(e.target.value)}
              placeholder={bi('输入口扫或拍片所见，例如：36已拔除缺牙，16种植体，26根管治疗，46补牙，48阻生智齿', 'Enter imaging findings, e.g., 36 missing, 16 implant, 26 root canal, 46 filling, 48 impacted')}
              className={`flex-1 min-w-[240px] rounded-xl border px-3 py-2 text-[13px] !min-h-[40px] ${
                isDark ? 'border-slate-700 bg-slate-950 text-slate-100' : 'border-slate-300 bg-white text-slate-900'
              }`}
            />
            <button
              type="button"
              onClick={() => applyAiScanFromText(aiScanPrompt)}
              className="dental-3d-btn rounded-xl bg-[#0D9488] px-4 py-2 text-[12.5px] font-bold text-white !min-h-[40px] hover:bg-[#0F766E] cursor-pointer"
            >
              {bi('解析生成 3D 牙位', 'Generate 3D Chart')}
            </button>
          </div>
        </div>
      )}

      {/* 主体空间布局：stacked（诊所全宽舞台 + 下方双栏详情/直标）或 side（宽屏左右 7:5） */}
      {effectiveLayout === 'stacked' ? (
        <div className="space-y-4">
          <DentalTwin3DCanvas
            teeth={liveTeeth}
            selectedFdi={selectedTooth?.fdi ?? null}
            onSelectTooth={(fdi) => setSelectedFdi(fdi)}
            theme={theme}
            heightClass="h-[400px] sm:h-[440px]"
          />

          <div className="grid grid-cols-1 lg:grid-cols-12 gap-4 items-start">
            <aside className={`${showEditor ? 'lg:col-span-6' : 'lg:col-span-12'} min-w-0 p-4 ${panelCardClass}`} aria-label={bi('单颗牙位全景详情', 'Selected Tooth Details')}>
              {toothDetailSection}
            </aside>
            {showEditor && <div className="lg:col-span-6 min-w-0">{toothEditorSection}</div>}
          </div>
        </div>
      ) : (
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-4 items-start">
          <div className="xl:col-span-7 min-w-0">
            <DentalTwin3DCanvas
              teeth={liveTeeth}
              selectedFdi={selectedTooth?.fdi ?? null}
              onSelectTooth={(fdi) => setSelectedFdi(fdi)}
              theme={theme}
              heightClass={mode === 'hub' ? 'h-[430px] sm:h-[470px]' : 'h-[390px] sm:h-[440px]'}
            />
          </div>
          <aside className={`xl:col-span-5 min-w-0 p-4 space-y-4 ${panelCardClass}`} aria-label={bi('单颗牙位全景详情', 'Selected Tooth Details')}>
            {toothDetailSection}
            {toothEditorSection}
          </aside>
        </div>
      )}

      {/* 底部全链路操作提交栏（影像室传中台 / 医生核验发给患者 / 中台保存） */}
      {mode === 'imaging_capture' && onSaveToHub && (
        <div className={`p-4 space-y-3 ${panelCardClass}`}>
          <h4 className="text-[14px] font-bold m-0 flex items-center gap-2">
            <Camera className="h-4 w-4 text-[#0D9488]" />
            <span>{bi('同步存储 3D 牙位扫描档案至数据中台', 'Sync & Archive 3D Dental Scan to Data Hub')}</span>
          </h4>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <label className="block text-[12px] font-semibold !m-0">
              <span>{bi('采集方式', 'Scan Modality')}</span>
              <select
                value={scanModality}
                onChange={(e) => setScanModality(e.target.value as typeof scanModality)}
                className={inputClass}
              >
                {getScanModalityOptions(locale).map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="block text-[12px] font-semibold sm:col-span-2 !m-0">
              <span>{bi('全口影像采集小结（供数据中台存储与接诊医生查阅）', 'Full-Arch Capture Summary (For Data Hub & Attending Dentist)')}</span>
              <input
                type="text"
                maxLength={1000}
                value={summaryNote}
                onChange={(e) => setSummaryNote(e.target.value)}
                placeholder={bi('例：已完成全口 3D 扫描建档，标注 36 缺失、16 种植、48 近中阻生', 'e.g., Full-arch 3D scan complete: #36 missing, #16 implant, #48 impacted')}
                className={inputClass}
              />
            </label>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <span className={`text-[12px] ${mutedText}`}>
              {bi(
                `已标注 ${collectOverrides().length} 颗非健康牙位（缺牙将在 3D 牙弓中永久以真实空槽存储）`,
                `${collectOverrides().length} non-healthy tooth/teeth annotated (missing teeth archived as true open sockets)`,
              )}
            </span>
            <button
              type="button"
              disabled={submitting || conflict}
              onClick={() =>
                void onSaveToHub({
                  scan_modality: scanModality,
                  teeth_state: collectOverrides(),
                  summary_note: summaryNote,
                })
              }
              className="dental-3d-btn inline-flex items-center gap-2 rounded-xl bg-[#0D9488] px-4 py-2 text-[13px] font-bold text-white hover:bg-[#0F766E] disabled:opacity-50 cursor-pointer"
            >
              <Send className="h-4 w-4" />
              <span>{submitting ? bi('正在上传中台…', 'Uploading to Hub…') : bi('上传并存储至数据中台', 'Upload & Archive to Data Hub')}</span>
            </button>
          </div>
        </div>
      )}

      {mode === 'doctor_review' && onReleaseToPatient && (
        <div className={`p-4 space-y-3 ${panelCardClass}`}>
          <h4 className="text-[14px] font-bold m-0 flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 text-[#0D9488]" />
            <span>{bi('医生核验并发送 3D 口腔牙位图给患者', 'Verify & Release 3D Dental Chart to Patient')}</span>
          </h4>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <label className="block text-[12px] font-semibold !m-0">
              <span>{bi('医生内部复核意见（仅存中台，不向患者展示）', 'Internal Clinical Review Note (Hub Only, Hidden from Patient)')}</span>
              <input
                type="text"
                maxLength={1000}
                value={doctorReviewNote}
                onChange={(e) => setDoctorReviewNote(e.target.value)}
                placeholder={bi('例：已核对影像室 3D 扫描与口内实际缺牙/修复体一致', 'e.g., Confirmed 3D scan matches intraoral missing teeth and restorations')}
                className={inputClass}
              />
            </label>
            <label className="block text-[12px] font-semibold !m-0">
              <span>{bi('面向患者的全口通俗说明（发送后展示在患者 3D 档案页）', 'Patient-Facing Summary (Shown on Patient 3D Chart Page)')}</span>
              <input
                type="text"
                maxLength={1000}
                value={patientFriendlySummary}
                onChange={(e) => setPatientFriendlySummary(e.target.value)}
                placeholder={bi('例：您的全口 3D 牙位图已更新，可点击任意牙齿查看治疗与缺牙修复建议', 'e.g., Your 3D full-mouth chart is ready. Tap any tooth for care guidance.')}
                className={inputClass}
              />
            </label>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <span className={`text-[12px] ${mutedText}`}>
              {bi(
                '患者端仅收到脱敏后的 3D 牙位状态与您的通俗说明，绝不暴露中台内部置信度与风控冲突日志。',
                'Patients only receive the verified 3D tooth statuses and your plain-language summary—internal confidence and conflict logs stay private.',
              )}
            </span>
            <button
              type="button"
              disabled={submitting || conflict}
              onClick={() =>
                void onReleaseToPatient({
                  snapshot_id: twinData?.latest_snapshot?.snapshot_id,
                  scan_modality: hasRealScan ? scanModality : 'CLINICAL_CHART',
                  teeth_state: collectOverrides(),
                  doctor_review_note: doctorReviewNote,
                  patient_friendly_summary:
                    patientFriendlySummary.trim() ||
                    bi('医生已核对并为您发送了最新的全口 3D 口腔牙位档案。', 'Your dentist has verified and released your updated 3D full-mouth dental chart.'),
                })
              }
              className="dental-3d-btn inline-flex items-center gap-2 rounded-xl bg-[#0D9488] px-4 py-2 text-[13px] font-bold text-white hover:bg-[#0F766E] disabled:opacity-50 cursor-pointer"
            >
              <Send className="h-4 w-4" />
              <span>{submitting ? bi('正在核验发送…', 'Releasing…') : bi('核验并发送 3D 牙位给患者', 'Verify & Release 3D Chart')}</span>
            </button>
          </div>
        </div>
      )}

      {mode === 'hub' && editDrawerOpen && onSaveToHub && (
        <div className={`p-4 flex flex-wrap items-center justify-between gap-3 ${panelCardClass}`}>
          <div className="flex-1 min-w-[220px]">
            <input
              type="text"
              maxLength={1000}
              value={summaryNote}
              onChange={(e) => setSummaryNote(e.target.value)}
              placeholder={bi('填写本次中台 3D 牙位标注更新说明…', 'Enter note for this 3D dental chart update…')}
              className={inputClass}
            />
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={submitting || conflict}
              onClick={() =>
                void onSaveToHub({
                  scan_modality: scanModality,
                  teeth_state: collectOverrides(),
                  summary_note: summaryNote || bi('中台 3D 牙位档案更新', 'Data Hub 3D Dental Chart Update'),
                  auto_release_for_patient: false,
                })
              }
              className="dental-3d-btn rounded-xl bg-[#0D9488] px-4 py-2 text-[13px] font-bold text-white hover:bg-[#0F766E] disabled:opacity-50 cursor-pointer"
            >
              {submitting ? bi('保存中…', 'Saving…') : bi('保存 3D 牙位快照', 'Save 3D Snapshot')}
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
