import { useEffect, useRef, useState } from 'react'
import { Download, FileImage, ImagePlus, ShieldCheck, Send } from 'lucide-react'
import { StaffHeader, WorkEmpty, WorkTime } from '../../components/StaffHeader'
import { ApiError, api, headers } from '../../lib/api'

interface Encounter {
  thread_id: string
  patient_ref: string
  status: string
  updated_at: string
}

interface ImageAsset {
  simulated?: boolean
  asset_id: string
  thread_id: string
  patient_ref: string
  modality: string
  width: number
  height: number
  byte_size: number
  description: string
  draft_description?: string
  original_for_asset_id?: string | null
  description_mode?: 'TECHNICAL' | 'SYNTHETIC_VISION'
  quality_status?: 'CLEAR' | 'INSUFFICIENT' | 'UNDETERMINED' | null
  status: 'PENDING_REVIEW' | 'REVIEWED' | 'REJECTED' | 'RELEASED' | 'REVOKED' | 'ORIGINAL_UPLOADED' | 'RETAKE_REQUIRED'
  review_note?: string | null
  uploader_role: 'PATIENT' | 'IMAGING' | 'DOCTOR'
  created_at: string
}

interface ImagingStaff { display_name: string; role: 'IMAGING' | 'DOCTOR'; vision_enabled?: boolean }

const imageLabels = { PENDING_REVIEW: '待医生复核', REVIEWED: '已复核，待发送', REJECTED: '已驳回', RELEASED: '已发送给患者',
  REVOKED: '已撤回', ORIGINAL_UPLOADED: '已补传原片', RETAKE_REQUIRED: '医生判定需重拍' }
const modes: Record<string,string> = { PHOTO: '口腔照片', PANORAMIC: '全景片', PERIAPICAL: '根尖片', OTHER: '其他图像' }
type ImageAction = 'review' | 'reject' | 'release' | 'revoke' | 'retake'
type ReviewBody = { note: string; description?: string; confirmed_original?: boolean }
const encounterTime = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit',
})

async function upload(prefix: string, threadId: string, file: File, modality: string, vision: boolean, originalFor?: string) {
  const query = new URLSearchParams(originalFor ? {} : { thread_id: threadId, modality })
  if (vision) query.set('use_vision', 'true')
  const uploadPath = originalFor ? `${prefix}/${originalFor}/original` : prefix
  const response = await fetch(`/api/${uploadPath}?${query}`, {
    method: 'POST', credentials: 'same-origin', body: file,
    headers: { ...headers(!prefix.startsWith('clinic/')), 'Content-Type': file.type },
  })
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    throw new ApiError(response.status, typeof body.detail === 'string' ? body.detail : '图片上传失败，请重试。')
  }
  return response.json() as Promise<ImageAsset>
}

function ImageItem({ image, staff, path, busy, act, startOriginal }: {
  image: ImageAsset; staff?: ImagingStaff; path: string; busy: boolean
  act: (image: ImageAsset, action: ImageAction, body?: ReviewBody) => Promise<void>
  startOriginal: (image: ImageAsset) => void
}) {
  const original = Boolean(image.original_for_asset_id)
  const needsSource = image.quality_status === 'INSUFFICIENT' || image.quality_status === 'UNDETERMINED'
  const awaitingOriginal = needsSource && !original && (image.status === 'PENDING_REVIEW' || image.status === 'REJECTED')
  const [note, setNote] = useState('')
  const [description, setDescription] = useState(needsSource && original ? '' : image.description)
  const [confirmedOriginal, setConfirmedOriginal] = useState(false)
  const canDecide = !busy && Boolean(note.trim()) && (!original || confirmedOriginal)
  const fileUrl = `/api/${path}/${image.asset_id}/file`
  return <article className="image-entry">
    <div className="image-media">
      {image.status !== 'REVOKED' && <img src={fileUrl} alt={`${modes[image.modality] ?? '已登记影像'}预览`} loading="lazy"/>}
      {image.status === 'REVOKED' && <FileImage size={32} aria-hidden="true"/>}
    </div>
    <div className="image-detail">
      <div className="image-line"><strong>{modes[image.modality] ?? image.modality}{original ? '原片' : ''}</strong><span className={`image-chip ${image.status}`}>{awaitingOriginal ? '待补传原片' : imageLabels[image.status]}</span></div>
      <p className="image-meta">{image.simulated ? '影像 AI Agent' : image.uploader_role === 'PATIENT' ? '患者上传' : '影像室上传'} · <WorkTime value={image.created_at}/> · {image.width}×{image.height}</p>
      <p className="image-description">{image.description}</p>
      {!image.simulated && image.description_mode === 'SYNTHETIC_VISION' && <small>验收样本视觉整理</small>}
      {staff && awaitingOriginal && <p className="image-quality-warning">请由影像人员补传设备导出的原片。</p>}
      {image.draft_description && image.draft_description !== image.description && <details className="image-original"><summary>查看复核前的描述</summary>{image.draft_description}</details>}
      {!image.simulated && image.review_note && <p className="image-review-note">{image.status === 'REJECTED' ? '驳回原因' : image.status === 'RETAKE_REQUIRED' ? '医生重拍决定' : '医生复核'} · {image.review_note}</p>}
      <div className="image-actions">
        {image.status !== 'REVOKED' && <a href={fileUrl} download className="button"><Download size={16} aria-hidden="true"/> 下载图片</a>}
        {staff?.role === 'IMAGING' && awaitingOriginal && <button className="primary" disabled={busy} onClick={() => startOriginal(image)}>补传原片</button>}
        {staff?.role === 'IMAGING' && image.status === 'REVIEWED' && <button className="primary" disabled={busy} onClick={() => void act(image, 'release')}><Send size={16} aria-hidden="true"/> 发送给患者</button>}
        {staff?.role === 'IMAGING' && image.status === 'RELEASED' && <button disabled={busy} onClick={() => void act(image, 'revoke')}>撤回发送</button>}
      </div>
      {staff?.role === 'DOCTOR' && image.status === 'PENDING_REVIEW' && !awaitingOriginal && <form className="image-review-form" onSubmit={event => {
        event.preventDefault()
        if (canDecide && description.trim()) void act(image, 'review', { note:note.trim(), description:description.trim(), confirmed_original:confirmedOriginal })
      }}>
        {original && <div className="image-actions">
          <a className="button" href={fileUrl} target="_blank" rel="noreferrer">打开原片</a>
          <label className="image-check"><input type="checkbox" checked={confirmedOriginal} onChange={event => setConfirmedOriginal(event.target.checked)}/>已查看原片</label>
        </div>}
        <label>发给患者的影像描述<textarea value={description} maxLength={1200} onChange={event => setDescription(event.target.value)} required/></label>
        <label>复核意见或处理原因<textarea value={note} maxLength={600} onChange={event => setNote(event.target.value)} required/></label>
        <div className="image-actions">
          <button className="primary" disabled={!canDecide || !description.trim()}><ShieldCheck size={16} aria-hidden="true"/> 通过复核</button>
          <button type="button" disabled={!canDecide} onClick={() => void act(image, 'reject', { note:note.trim(), confirmed_original:confirmedOriginal })}>驳回描述</button>
          {original && <button type="button" disabled={!canDecide} onClick={() => void act(image, 'retake', { note:note.trim(), confirmed_original:true })}>记录重拍决定</button>}
        </div>
      </form>}
    </div>
  </article>
}

export function ImagingPage({ patientView = false }: { patientView?: boolean }) {
  const [staff, setStaff] = useState<ImagingStaff>()
  const [encounters, setEncounters] = useState<Encounter[]>([])
  const [selected, setSelected] = useState('')
  const [items, setItems] = useState<ImageAsset[]>([])
  const [file, setFile] = useState<File>()
  const [originalFor, setOriginalFor] = useState<ImageAsset>()
  const [modality, setModality] = useState('PHOTO')
  const [vision, setVision] = useState(false)
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const fileInput = useRef<HTMLInputElement>(null)
  const uploadForm = useRef<HTMLFormElement>(null)
  const path = patientView ? 'clinic/imaging' : 'imaging/items'

  useEffect(() => {
    let active = true
    const actor = patientView ? Promise.resolve(undefined) : api<ImagingStaff>('imaging/session')
    const encounterPath = patientView ? 'clinic/imaging/encounters' : 'imaging/encounters'
    Promise.all([actor, api<Encounter[]>(encounterPath)]).then(([principal, rows]) => {
      if (!active) return
      setStaff(principal)
      setEncounters(rows)
      const requested = new URLSearchParams(location.search).get('thread_id')
      setSelected(rows.find(row => row.thread_id === requested)?.thread_id ?? rows[0]?.thread_id ?? '')
    }).catch((reason: Error) => {
      if (!active) return
      if (reason instanceof ApiError && reason.status === 401) {
        location.replace(patientView ? '/clinic/login' : '/staff/login')
        return
      }
      setError(reason.message)
    })
    return () => { active = false }
  }, [patientView])

  useEffect(() => {
    if (!patientView && !selected) return
    let active = true
    const url = patientView ? path : `${path}?${new URLSearchParams({ thread_id: selected })}`
    api<ImageAsset[]>(url).then(data => { if (active) setItems(data) }).catch((reason: Error) => {
      if (active) setError(reason.message)
    }).finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [patientView, path, selected])

  function changeEncounter(id: string) {
    setSelected(id)
    setFile(undefined)
    setOriginalFor(undefined)
    setVision(false)
    setNotice('')
    setError('')
    if (!patientView) { setItems([]); setLoading(true) }
  }

  function startOriginal(image: ImageAsset) {
    setOriginalFor(image)
    setFile(undefined)
    setVision(false)
    setError('')
    setNotice('')
    uploadForm.current?.scrollIntoView({ block:'nearest' })
  }

  async function act(image: ImageAsset, action: ImageAction, body?: ReviewBody) {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const result = await api<ImageAsset>(`${path}/${image.asset_id}/${action}`, 'POST', body)
      setItems(rows => rows.map(row => row.asset_id === image.asset_id ? result : row))
      const messages = { release:'影像已发送，患者可在档案中查看。', review:'复核已保存，可发送给患者。',
        reject:'已驳回，原因已保存。', revoke:'影像已撤回。', retake:'医生决定已记录，请在诊所内部跟进。' }
      setNotice(messages[action])
    } catch (reason) { setError((reason as Error).message) }
    finally { setBusy(false) }
  }

  const panel = <>
    <section className="work-panel image-controls">
      <div>{patientView ? <h1>我的影像</h1> : <h2>影像交接</h2>}<p>{patientView ? '查看诊所发送的影像，或向接诊医生上传照片。' : '按就诊接收图片、整理说明，经医生复核后可发送给患者。'}</p></div>
      {patientView && !selected && <a className="button" href="/clinic/encounters?upload=1">前往就诊上传外院影像</a>}
      {!!encounters.length && <label>关联就诊<select disabled={busy} value={selected} onChange={event => changeEncounter(event.target.value)}>
        {encounters.map(row => <option key={row.thread_id} value={row.thread_id}>{row.patient_ref} · {encounterTime.format(new Date(row.updated_at))}</option>)}
      </select></label>}
      {(patientView || staff?.role === 'IMAGING' || staff?.role === 'DOCTOR') && !!selected && <form className="image-upload" ref={uploadForm} onSubmit={async event => {
        event.preventDefault()
        if (!file || !selected) return
        const form = event.currentTarget
        setError(''); setNotice(''); setBusy(true)
        try {
          const item = await upload(path, selected, file, modality, vision, originalFor?.asset_id)
          setItems(rows => [item, ...rows.filter(row => row.asset_id !== item.asset_id).map(row =>
            row.asset_id === originalFor?.asset_id ? { ...row, status:'ORIGINAL_UPLOADED' as const } : row)])
          setFile(undefined)
          setOriginalFor(undefined)
          form.reset()
          setVision(false)
          setNotice(originalFor ? '原片已补传，等待接诊医生查看。' : '图片已接收，文字说明已保存。')
        } catch (reason) { setError((reason as Error).message) }
        finally { setBusy(false) }
      }}>
        {originalFor ? <div><strong>补传{modes[originalFor.modality]}原片</strong><p>请选择设备导出的 PNG 或 JPEG 原片。</p>
          <button type="button" disabled={busy} onClick={() => { setOriginalFor(undefined); setFile(undefined) }}>取消补传</button></div> :
          <label>图片类型<select value={modality} onChange={event => setModality(event.target.value)}>{Object.entries(modes).map(([value,label]) => <option key={value} value={value}>{label}</option>)}</select></label>}
        <div className="image-file">
          <span>图片文件</span>
          <div><button type="button" disabled={busy} aria-describedby="image-file-name" onClick={() => fileInput.current?.click()}>选择图片</button>
            <span id="image-file-name" title={file?.name}>{file?.name ?? '未选择'}</span></div>
          <input ref={fileInput} key={originalFor?.asset_id ?? selected} type="file" accept="image/jpeg,image/png" onChange={event => setFile(event.target.files?.[0])} hidden/>
        </div>
        {staff?.role === "IMAGING" && !!staff.vision_enabled && <label className="image-check"><input type="checkbox" checked={vision} onChange={event => setVision(event.target.checked)}/>验收样本视觉整理</label>}
        <button className="primary" disabled={busy || !file}><ImagePlus size={17} aria-hidden="true"/> {busy ? '正在处理' : originalFor ? '提交原片' : '上传并整理'}</button>
      </form>}
    </section>
    {error && <p className="work-feedback error" role="alert">{error}</p>}
    {notice && <p className="work-feedback" role="status">{notice}</p>}
    {loading && !error && (patientView || !!selected) && <p role="status">正在读取影像</p>}
    {!items.length && !error && (!loading || (!patientView && !!staff && !selected)) && <WorkEmpty icon={<FileImage size={24}/>} title="暂无影像">
      {!selected ? (patientView ? '暂无关联影像。您可在进行中的就诊中补充外院片。' : '请先选择接诊记录。') : '收到影像后会显示在此处。'}
    </WorkEmpty>}
    <div className="image-list">{items.map(image => <ImageItem key={image.asset_id} image={image} path={path} staff={staff} busy={busy} act={act} startOriginal={startOriginal}/>)}</div>
  </>

  if (patientView) return <section className="image-workspace image-patient">{panel}</section>
  return <main className="staff-workspace image-workspace">
    <StaffHeader name={staff?.display_name ?? ''} title="会话影像资料" links={[{ href: '/imaging', title: '影像检查队列' }]}/>
    {panel}
  </main>
}


import { ScanLine, Sparkles } from 'lucide-react'
import { DentalTwinStudio } from '@dental/DentalTwinStudio'
import type { DentalTwinData } from '@dental/types'
import { Feedback, form, modalities, stateLabel, uploadStudy, useChange, useLoad, type Study, type Task } from '../outpatient/workflow'

type Staff = { role: 'DOCTOR' | 'IMAGING'; display_name: string; vision_enabled: boolean; manual_upload_enabled: boolean }
const needsOriginal = (image: Study) => image.status === 'REJECTED' ||
  (!image.original_for_asset_id && ['INSUFFICIENT','UNDETERMINED','RETAKE'].includes(image.quality_status || '') && image.status==='PENDING_REVIEW')

export function ImagingQueuePage() {
  const session = useLoad<Staff>('imaging/session')
  const queue = useLoad<Task[]>('imaging/tasks', 6000)
  const [selected, setSelected] = useState(new URLSearchParams(location.search).get('task') || '')
  const task = queue.data?.find(item => item.task_id === selected)
  const links = [{href:'/imaging/attachments',title:'外院及历史资料'}]
  if (session.data?.role === 'DOCTOR') links.unshift({href:'/doctor/encounters',title:'门诊接诊'})
  return <main className="workspace outpatient-staff"><StaffHeader name={session.data?.display_name || ''} title="影像检查队列" links={links}/>
    <Feedback value={session.error || queue.error}/><div className="op-workspace"><section className="surface outpatient-panel">
      <h2>影像检查</h2>{!queue.data?.length && <p>{queue.data ? '暂无医生签发的检查' : '正在读取检查任务'}</p>}
      {queue.data?.map(row => <button key={row.task_id} className="op-queue-item" aria-pressed={row.task_id===selected} onClick={()=>setSelected(row.task_id)}>
        <strong>{modalities[row.modality]} · {row.region}</strong><small>{row.patient_ref} · {stateLabel[row.order_status==='ISSUED'?row.status:row.order_status]}</small>
        <span><WorkTime value={row.created_at}/>{row.priority==='URGENT' && ' · 优先'}</span>
      </button>)}
    </section>{task && session.data ? <ImagingTask key={task.task_id} task={task} staff={session.data} refresh={queue.refresh}/> :
      <section className="surface outpatient-panel"><h2><ScanLine size={20} aria-hidden="true"/> 检查详情</h2><p>选中任务核对患者、检查项目与影像进度。</p></section>}</div>
  </main>
}

function ImagingTask({task,staff,refresh}: {task: Task;staff: Staff;refresh:()=>void}) {
  const base = `imaging/tasks/${task.task_id}`
  const studies = useLoad<Study[]>(base+'/studies',6000)
  const quarantine = useLoad<{quarantine_id:string;source_result_id:string}[]>(base+'/quarantine',6000)
  const twinResp = useLoad<{dental_twin: DentalTwinData}>(base+'/dental-twin')
  const action=useChange(()=>{ studies.refresh();twinResp.refresh();refresh() })
  const [checked,setChecked]=useState(false)
  const [original,setOriginal]=useState('')
  const [show3D,setShow3D]=useState(true)
  const [twinNotice,setTwinNotice]=useState('')
  const retake=studies.data?.some(image=>image.asset_id===original && image.status==='RETAKE_REQUIRED')
  const active = task.order_status==='ISSUED'
  const canUpload=staff.manual_upload_enabled && task.local_eligible
  return <section className="surface outpatient-panel"><div className="op-section-title"><h2>{modalities[task.modality]} · {task.region}</h2><span className="op-state">{stateLabel[task.order_status==='ISSUED'?task.status:task.order_status]}</span></div>
    <p>{task.patient_ref} · 检查号 {task.order_id.slice(-8)}</p><p>{task.clinical_question}</p><Feedback value={action.error || studies.error}/>
    {!!quarantine.data?.length && <div className="op-detail"><h3>待核对回传</h3>
      {quarantine.data.map(item=><p key={item.quarantine_id}>结果号 {item.source_result_id} · 检查单已结束，未进入患者档案</p>)}
    </div>}
    {active && staff.role==='IMAGING' && task.status==='QUEUED' && <div className="op-form">
      <label className="op-check"><input type="checkbox" checked={checked} onChange={event=>setChecked(event.target.checked)}/>已核对患者身份、检查项目和部位</label>
      <button className="primary" disabled={!checked || action.busy} onClick={()=>void action.post(base+'/claim',{identity_confirmed:true})}>接单</button>
    </div>}
    {active && staff.role==='IMAGING' && task.status==='CLAIMED' && <p>已接单，请在下方导入本次检查影像。</p>}
    {active && staff.role==='IMAGING' && canUpload && (['CLAIMED','RETURNED'].includes(task.status) || original) && <form className="op-form" onSubmit={event=>{
      const values=form(event), element=event.currentTarget
      const file=values.get('file')
      if (file instanceof File && file.size) void action.run(async()=>{await uploadStudy(task.task_id,String(values.get('source')),file,values.has('vision'),String(values.get('modality')),original||undefined);setOriginal('');element.reset()})
    }}><h3>{retake ? '回传重新采集影像' : original ? '补传关联原片' : '导入检查影像'}</h3>
      <label>设备结果号或本次采集编号<input name="source" required maxLength={120} defaultValue={crypto.randomUUID()}/></label>
      <label>检查文件<input name="file" type="file" accept="image/png,image/jpeg" required/></label>
      <label>核对实际片型<select name="modality" defaultValue="" required><option value="" disabled>请选择已核对的片型</option>
        {Object.entries(modalities).map(([value,title])=><option key={value} value={value}>{title}</option>)}</select></label>
      {staff.vision_enabled && <label className="op-check"><input type="checkbox" name="vision"/>验收样本视觉整理</label>}
      <div className="op-buttons"><button className="primary" disabled={action.busy}>{original?'提交原片':'保存并回传医生'}</button>
        {original && <button type="button" onClick={()=>setOriginal('')}>返回</button>}</div>
    </form>}

    {/* 影像部门核心能力：3D 32 颗 FDI 牙位数字孪生拍片建模 -> 直接上传存储至数据中台 */}
    <div className="op-detail space-y-3">
      <div className="op-section-title">
        <h3 className="inline-flex items-center gap-1.5 m-0">
          <Sparkles size={17} aria-hidden="true" />
          <span>3D 32 颗牙位扫描建模 &amp; 同步数据中台</span>
        </h3>
        <button type="button" onClick={() => setShow3D((v) => !v)}>
          {show3D ? '收起 3D 牙位' : '展开 3D 牙位'}
        </button>
      </div>
      {twinNotice && <p className="work-feedback" role="status">{twinNotice}</p>}
      {show3D && (twinResp.data?.dental_twin ? (
        <DentalTwinStudio
          mode={staff.role === 'IMAGING' ? 'imaging_capture' : 'hub'}
          theme="light"
          layout="stacked"
          twinData={twinResp.data.dental_twin}
          submitting={action.busy}
          onSaveToHub={async (payload) => {
            setTwinNotice('')
            await action.run(async () => {
              await api(base + '/dental-twin/capture', 'POST', {
                scan_modality: payload.scan_modality,
                teeth_state: payload.teeth_state,
                summary_note: payload.summary_note,
              })
              setTwinNotice('已成功将 3D 32 颗牙位扫描档案上传并存储至数据中台，接诊医生现可实时调取并发送给患者。')
            })
          }}
        />
      ) : (
        <p role="status">{twinResp.error || '正在从数据中台加载该患者的 3D 牙位初始基准…'}</p>
      ))}
    </div>

    {studies.data?.map(image=><div className="op-detail" key={image.asset_id}><div className="op-section-title"><strong>影像记录</strong><span className="op-state">{stateLabel[image.status]}</span></div>
      <p className="op-preserve">{image.description}</p><p className="op-id">{image.asset_id}</p>
      <div className="op-buttons"><a href={`/api/imaging/items/${image.asset_id}/source`} target="_blank" rel="noreferrer">打开原片</a>
        {staff.role==='IMAGING' && active && canUpload && needsOriginal(image) && <button onClick={()=>setOriginal(image.asset_id)}>补传原片</button>}
        {staff.role==='IMAGING' && active && canUpload && image.status==='RETAKE_REQUIRED' && <button onClick={()=>setOriginal(image.asset_id)}>回传重采影像</button>}
        {staff.role==='IMAGING' && task.order_status==='COMPLETED' && image.status==='REVIEWED' && <button className="primary" disabled={action.busy}
          onClick={()=>void action.post(`imaging/items/${image.asset_id}/release`)}>发送给患者</button>}
        {staff.role==='IMAGING' && image.status==='RELEASED' && <button disabled={action.busy}
          onClick={()=>void action.post(`imaging/items/${image.asset_id}/revoke`)}>撤回发送</button>}
      </div>
      {staff.role==='DOCTOR' && active && image.status==='PENDING_REVIEW' && !needsOriginal(image) && <form className="op-form" onSubmit={event=>{
        const button=(event.nativeEvent as SubmitEvent).submitter as HTMLButtonElement
        const values=form(event)
        void action.post(`imaging/items/${image.asset_id}/${button.value}`,{
          note:values.get('note'),confirmed_original:values.has('opened'),...(button.value==='review'?{description:values.get('description')}:{}),
        })
      }}><label>医生阅片说明<textarea name="description" maxLength={1200}/></label>
        <label>复核意见或退回原因<textarea required name="note" maxLength={600}/></label>
        {image.original_for_asset_id && <label className="op-check"><input type="checkbox" name="opened" required/>已查看补传原片</label>}
        <div className="op-buttons"><button className="primary" value="review" disabled={action.busy}>签署阅片并授权发送</button>
          <button value="reject" disabled={action.busy}>退回核对</button>
          {image.original_for_asset_id && <button value="retake" disabled={action.busy}>确认院内重新采集</button>}</div>
      </form>}
    </div>)}
  </section>
}
