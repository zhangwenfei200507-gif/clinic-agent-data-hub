import * as THREE from 'three'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'
import { MeshoptDecoder } from 'three/examples/jsm/libs/meshopt_decoder.module.js'
import { useEffect, useMemo, useRef, useState } from 'react'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js'
import { Eye, Layers, Palette, RotateCcw, ScanLine, Sparkles } from 'lucide-react'
import { useI18n, type Locale } from '../../../../shared/i18n'
import { localizeToothName } from '../../../../shared/i18nData'
import { getToothConditionMeta, LOWER_ARCH_FDI_ORDER, TOOTH_CONDITION_META, UPPER_ARCH_FDI_ORDER, type ToothRecord } from './types'

// --- Merged from realAnatomyLoader.ts ---
/**
 * 开源真实人体解剖 32 颗恒牙 GLB 加载与高端医学美学预处理引擎（v3.1）：
 * - 基于 Dental Scope (MIT) + BodyParts3D/Anatomography (CC BY-SA 2.1 JP) 真实 3D 解剖网格；
 * - 完整反量化 KHR_mesh_quantization (Int16 normalized -> Float32Array)，保留亚毫米级解剖精度；
 * - 视觉美学核心精修：
 *   1. 将突出于牙龈外缘的极长根尖平滑柔和收拢至牙龈半透明包络内（保留真实分叉与弯曲根型，彻底杜绝尖刺戳出感）；
 *   2. 依据真实釉牙骨质界（CEJ）烘焙高级珍珠瓷釉质渐变与柔和窝沟立体阴影；
 *   3. 为真实扇贝牙龈边缘烘焙柔和边缘通透色彩过渡，消除原始切口生硬边界。
 */

export interface ToothLandmark {
  origin: [number, number, number]
  axis: [number, number, number]
  buccal: [number, number, number]
  cervical: [number, number, number]
  apex: [number, number, number]
}

export interface RealToothAsset {
  fdi: string
  isUpper: boolean
  geometry: THREE.BufferGeometry
  crownCenter: THREE.Vector3
  cervicalPoint: THREE.Vector3
  apexPoint: THREE.Vector3
  crownAxis: THREE.Vector3
  buccalAxis: THREE.Vector3
  occlusalTip: THREE.Vector3
  size: THREE.Vector3
  rootLength: number
}

export interface RealDentalAnatomyBundle {
  teeth: Map<string, RealToothAsset>
  gingivaUpper: THREE.BufferGeometry | null
  gingivaLower: THREE.BufferGeometry | null
  upperBones: THREE.BufferGeometry[]
  lowerBones: THREE.BufferGeometry[]
  centerOffset: THREE.Vector3
}

let cachedBundlePromise: Promise<RealDentalAnatomyBundle> | null = null

function prepareMeshGeometry(mesh: THREE.Mesh, centerOffset: THREE.Vector3): THREE.BufferGeometry {
  mesh.updateWorldMatrix(true, false)
  const srcGeo = mesh.geometry
  const srcPos = srcGeo.attributes.position
  const count = srcPos.count
  const floatArr = new Float32Array(count * 3)
  const v = new THREE.Vector3()
  const mat = mesh.matrixWorld

  for (let i = 0; i < count; i++) {
    v.set(srcPos.getX(i), srcPos.getY(i), srcPos.getZ(i))
    v.applyMatrix4(mat)
    floatArr[i * 3] = v.x - centerOffset.x
    floatArr[i * 3 + 1] = v.y - centerOffset.y
    floatArr[i * 3 + 2] = v.z - centerOffset.z
  }

  const geo = new THREE.BufferGeometry()
  geo.setAttribute('position', new THREE.BufferAttribute(floatArr, 3))
  if (srcGeo.index) {
    geo.setIndex(srcGeo.index.clone())
  }
  geo.computeVertexNormals()
  geo.computeBoundingBox()
  return geo
}

/**
 * 美学收拢牙根包络：在不破坏任何牙冠几何（proj >= 0 零改动！）的前提下，
 * 对牙根区域（proj < 0）按真实牙龈上下边界做平滑 S 曲线柔收，
 * 让所有真实单根/分叉多根优雅安放于半透明磨砂牙龈内部，绝不戳穿牙龈外缘！
 */
function tuckRootsInsideGingivaEnvelope(
  geo: THREE.BufferGeometry,
  cervical: THREE.Vector3,
  crownAxis: THREE.Vector3,
  isUpper: boolean,
  gumEdgeY: number | null,
): number {
  const pos = geo.attributes.position as THREE.BufferAttribute
  const v = new THREE.Vector3()
  const rel = new THREE.Vector3()
  const rootAxis = crownAxis.clone().negate()

  // 计算该牙在牙龈边界内允许的最大根向投影深度（留 0.18 柔和安全内边距，永不戳穿顶/底龈缘）
  let maxAllowedRootDepth = 1.05
  if (gumEdgeY !== null) {
    const dyAvailable = isUpper ? gumEdgeY - cervical.y - 0.16 : cervical.y - gumEdgeY - 0.16
    const axisY = Math.max(0.55, Math.abs(rootAxis.y))
    maxAllowedRootDepth = Math.max(0.58, Math.min(1.18, dyAvailable / axisY))
  }

  // 先测该牙当前原始最大牙根深度
  let rawMaxRootDepth = 0
  for (let i = 0; i < pos.count; i++) {
    v.fromBufferAttribute(pos, i)
    const d = rel.subVectors(v, cervical).dot(rootAxis)
    if (d > rawMaxRootDepth) rawMaxRootDepth = d
  }

  if (rawMaxRootDepth > maxAllowedRootDepth && rawMaxRootDepth > 0.05) {
    const ratio = maxAllowedRootDepth / rawMaxRootDepth
    const delta = new THREE.Vector3()
    for (let i = 0; i < pos.count; i++) {
      v.fromBufferAttribute(pos, i)
      const d = rel.subVectors(v, cervical).dot(rootAxis)
      if (d > 0) {
        // 平滑轴向缩放：牙颈处 100% 连续无折痕，越接近根尖越柔和收拢进牙龈包络内
        const nextD = d * ratio
        const shift = nextD - d
        delta.copy(rootAxis).multiplyScalar(shift)
        pos.setXYZ(i, v.x + delta.x, v.y + delta.y, v.z + delta.z)
      }
    }
    pos.needsUpdate = true
    geo.computeVertexNormals()
    geo.computeBoundingBox()
    return maxAllowedRootDepth
  }

  return Math.max(rawMaxRootDepth, 0.5)
}

/**
 * 为真实扇贝牙龈烘焙柔和视觉渐变：
 * 靠近牙颈扇贝缘饱满清透，远离牙冠的顶/底游离边柔和渐变淡雅，消除模型裁切线生硬感。
 */
function bakeGingivaAestheticColors(geo: THREE.BufferGeometry, isUpper: boolean): void {
  const pos = geo.attributes.position as THREE.BufferAttribute
  const box = geo.boundingBox ?? new THREE.Box3().setFromBufferAttribute(pos)
  const minY = box.min.y
  const maxY = box.max.y
  const spanY = Math.max(maxY - minY, 0.2)
  const colors = new Float32Array(pos.count * 3)

  for (let i = 0; i < pos.count; i++) {
    const y = pos.getY(i)
    // t = 0 靠近牙颈扇贝缘，t = 1 靠近远端牙槽嵴外缘
    const t = isUpper ? (y - minY) / spanY : (maxY - y) / spanY
    const edgeSoft = Math.pow(Math.max(0, t), 1.6)
    // 牙颈部明亮清透，远端缘略带沉静深邃微渐变，使整体更有玻璃雕琢层次
    const shade = 1.0 - edgeSoft * 0.22
    colors[i * 3] = shade
    colors[i * 3 + 1] = shade * (1.0 - edgeSoft * 0.03)
    colors[i * 3 + 2] = Math.min(1.0, shade * (1.0 + edgeSoft * 0.05))
  }

  geo.setAttribute('color', new THREE.BufferAttribute(colors, 3))
}

/**
 * 依据真实釉牙骨质界（cervical）与冠向轴（crownAxis）为真实解剖牙烘焙高端医学珍珠瓷釉质着色：
 * - 牙冠：丝绒象牙白微暖颈部 -> 明亮通透珍珠白中段 -> 冰透冷白切端高光 + 极柔和咬合窝沟立体层次；
 * - 牙根：清透雅致珍珠银灰象牙色，透过半透明磨砂/珊瑚粉牙龈若隐若现，呈现高级医学数字孪生美感！
 */
function bakeAnatomicalToothVertexColors(
  geo: THREE.BufferGeometry,
  cervical: THREE.Vector3,
  crownAxis: THREE.Vector3,
  rootLength: number,
  maxCrownHeight: number,
): void {
  const pos = geo.attributes.position
  const norm = geo.attributes.normal
  const colors = new Float32Array(pos.count * 3)
  const v = new THREE.Vector3()
  const n = new THREE.Vector3()
  const rel = new THREE.Vector3()

  const safeCrownH = Math.max(maxCrownHeight, 0.35)
  const safeRootL = Math.max(rootLength, 0.55)

  for (let i = 0; i < pos.count; i++) {
    v.fromBufferAttribute(pos, i)
    rel.subVectors(v, cervical)
    const proj = rel.dot(crownAxis)

    let r = 0.96
    let g = 0.965
    let b = 0.968

    if (proj >= 0) {
      const t = Math.min(1, proj / safeCrownH)
      // 牙颈部温润丝滑象牙微暖（模拟真牙牙本质透光感，高级且不发黄）
      const neckWarmth = Math.pow(Math.max(0, 1 - t * 2.5), 1.65)
      r = 0.965 - neckWarmth * 0.045
      g = 0.968 - neckWarmth * 0.062
      b = 0.972 - neckWarmth * 0.095

      // 切端/牙尖微透珍珠亮白高光
      if (t > 0.68) {
        const tip = (t - 0.68) / 0.32
        r = Math.min(1, r + tip * 0.035)
        g = Math.min(1, g + tip * 0.032)
        b = Math.min(1, b + tip * 0.028)
      }

      // 磨牙与前磨牙咬合面发育窝沟：柔和精致立体层次阴影
      if (norm && t > 0.52) {
        n.fromBufferAttribute(norm, i)
        const upDot = n.dot(crownAxis)
        if (upDot > 0.42 && t < 0.89) {
          const grooveAo = (0.89 - t) * 0.28 * upDot
          r -= grooveAo * 1.02
          g -= grooveAo * 0.96
          b -= grooveAo * 0.86
        }
      }
    } else {
      // 牙根区域：淡雅通透珍珠浅灰象牙色，透过半透明牙龈如玉石般温润协调（不再发暗发土）
      const rt = Math.min(1, Math.abs(proj) / safeRootL)
      const blend = Math.min(1, Math.abs(proj) / 0.16)
      const rootR = 0.89 - rt * 0.11
      const rootG = 0.90 - rt * 0.10
      const rootB = 0.91 - rt * 0.08
      r = 0.93 * (1 - blend) + rootR * blend
      g = 0.93 * (1 - blend) + rootG * blend
      b = 0.92 * (1 - blend) + rootB * blend
    }

    colors[i * 3] = Math.max(0.55, Math.min(1, r))
    colors[i * 3 + 1] = Math.max(0.56, Math.min(1, g))
    colors[i * 3 + 2] = Math.max(0.58, Math.min(1, b))
  }

  geo.setAttribute('color', new THREE.BufferAttribute(colors, 3))
}

export function loadRealDentalAnatomy(): Promise<RealDentalAnatomyBundle> {
  if (cachedBundlePromise) return cachedBundlePromise

  cachedBundlePromise = (async () => {
    const loader = new GLTFLoader()
    loader.setMeshoptDecoder(MeshoptDecoder)

    const [gltf, landmarksResp] = await Promise.all([
      loader.loadAsync('/models/dental_arch_core.glb'),
      fetch('/models/dental_landmarks.json').then((r) => (r.ok ? r.json() : {}) as Promise<Record<string, ToothLandmark>>),
    ])

    gltf.scene.updateMatrixWorld(true)

    const dentalBox = new THREE.Box3()
    const meshesByName = new Map<string, THREE.Mesh>()
    gltf.scene.traverse((obj) => {
      if ((obj as THREE.Mesh).isMesh) {
        const mesh = obj as THREE.Mesh
        const name = (mesh.name || mesh.parent?.name || '').trim()
        if (name) meshesByName.set(name, mesh)
        if (name.startsWith('tooth-')) {
          const b = new THREE.Box3().setFromObject(mesh)
          dentalBox.union(b)
        }
      }
    })

    const centerOffset = new THREE.Vector3()
    if (!dentalBox.isEmpty()) {
      dentalBox.getCenter(centerOffset)
    }

    const teeth = new Map<string, RealToothAsset>()
    const upperBones: THREE.BufferGeometry[] = []
    const lowerBones: THREE.BufferGeometry[] = []
    let gingivaUpper: THREE.BufferGeometry | null = null
    let gingivaLower: THREE.BufferGeometry | null = null

    // 先处理牙龈与颌骨，拿到精确牙龈外缘边界（用于优雅收拢根尖包络，绝不戳穿牙龈！）
    for (const [name, mesh] of meshesByName.entries()) {
      if (name === 'gingiva-upper') {
        gingivaUpper = prepareMeshGeometry(mesh, centerOffset)
        bakeGingivaAestheticColors(gingivaUpper, true)
      } else if (name === 'gingiva-lower') {
        gingivaLower = prepareMeshGeometry(mesh, centerOffset)
        bakeGingivaAestheticColors(gingivaLower, false)
      } else if (
        name === 'maxillary-alveolar-process-left' ||
        name === 'maxillary-alveolar-process-right' ||
        name === 'maxilla-left' ||
        name === 'maxilla-right'
      ) {
        upperBones.push(prepareMeshGeometry(mesh, centerOffset))
      } else if (name === 'mandibular-alveolar-process' || name === 'mandible-body') {
        lowerBones.push(prepareMeshGeometry(mesh, centerOffset))
      }
    }

    const upperGumMaxY = gingivaUpper?.boundingBox ? gingivaUpper.boundingBox.max.y : null
    const lowerGumMinY = gingivaLower?.boundingBox ? gingivaLower.boundingBox.min.y : null

    for (const [name, mesh] of meshesByName.entries()) {
      if (!name.startsWith('tooth-')) continue
      const fdi = name.replace('tooth-', '')
      const isUpper = Number(fdi[0]) <= 2
      const geo = prepareMeshGeometry(mesh, centerOffset)
      const box = geo.boundingBox ?? new THREE.Box3().setFromBufferAttribute(geo.attributes.position as THREE.BufferAttribute)
      const size = new THREE.Vector3()
      const boxCenter = new THREE.Vector3()
      box.getSize(size)
      box.getCenter(boxCenter)

      const lm = landmarksResp[fdi]
      const cervicalPoint = lm
        ? new THREE.Vector3(...lm.cervical).sub(centerOffset)
        : boxCenter.clone()
      const crownAxis = lm
        ? new THREE.Vector3(...lm.axis).normalize()
        : new THREE.Vector3(0, isUpper ? -1 : 1, 0)
      const buccalAxis = lm
        ? new THREE.Vector3(...lm.buccal).normalize()
        : new THREE.Vector3(0, 0, 1)

      // 关键美学精修：将超出牙龈顶/底外缘的根尖平滑收拢于半透明牙龈包络内，消除刺突感！
      const tuckedRootLen = tuckRootsInsideGingivaEnvelope(
        geo,
        cervicalPoint,
        crownAxis,
        isUpper,
        isUpper ? upperGumMaxY : lowerGumMinY,
      )
      const apexPoint = cervicalPoint.clone().addScaledVector(crownAxis, -tuckedRootLen)

      const posAttr = geo.attributes.position
      const tmp = new THREE.Vector3()
      let maxProj = 0.2
      const crownSum = new THREE.Vector3()
      let crownCount = 0
      const tipPoint = cervicalPoint.clone().addScaledVector(crownAxis, 0.5)
      let bestTipProj = -Infinity

      for (let i = 0; i < posAttr.count; i++) {
        tmp.fromBufferAttribute(posAttr, i)
        const p = tmp.clone().sub(cervicalPoint).dot(crownAxis)
        if (p > 0) {
          crownSum.add(tmp)
          crownCount += 1
          if (p > maxProj) maxProj = p
        }
        if (p > bestTipProj) {
          bestTipProj = p
          tipPoint.copy(tmp)
        }
      }

      const crownCenter =
        crownCount > 0
          ? crownSum.divideScalar(crownCount)
          : lm
            ? new THREE.Vector3(...lm.origin).sub(centerOffset)
            : boxCenter.clone()

      bakeAnatomicalToothVertexColors(geo, cervicalPoint, crownAxis, tuckedRootLen, maxProj)

      // 更新收拢后的精准包围盒尺寸
      const updatedBox = geo.boundingBox ?? box
      updatedBox.getSize(size)

      teeth.set(fdi, {
        fdi,
        isUpper,
        geometry: geo,
        crownCenter,
        cervicalPoint,
        apexPoint,
        crownAxis,
        buccalAxis,
        occlusalTip: tipPoint,
        size,
        rootLength: tuckedRootLen,
      })
    }

    return {
      teeth,
      gingivaUpper,
      gingivaLower,
      upperBones,
      lowerBones,
      centerOffset,
    }
  })().catch((err) => {
    cachedBundlePromise = null
    throw err
  })

  return cachedBundlePromise
}

// --- Merged from DentalTwin3DCanvas.tsx ---
export interface DentalTwin3DCanvasProps {
  teeth: ToothRecord[]
  selectedFdi: string | null
  onSelectTooth: (fdi: string) => void
  theme?: 'dark' | 'light'
  heightClass?: string
  showQuickMatrix?: boolean
}

type ViewPreset = 'FULL' | 'OPEN_JAW' | 'XRAY' | 'ANOMALIES'
type GumStyle = 'FROSTED' | 'CLINICAL'

interface CalloutSpec {
  fdi: string
  subtitle: string
  tone: 'selected' | 'danger' | 'teal' | 'amber' | 'missing' | 'neutral'
}

const CALLOUT_COLORS: Record<CalloutSpec['tone'], { line: string; title: string; sub: string }> = {
  selected: { line: '#f5b942', title: '#fbbf24', sub: '#fde68a' },
  danger: { line: '#f43f5e', title: '#fb7185', sub: '#fda4af' },
  teal: { line: '#2dd4bf', title: '#2dd4bf', sub: '#99f6e4' },
  amber: { line: '#f59e0b', title: '#fbbf24', sub: '#fde68a' },
  missing: { line: '#38bdf8', title: '#7dd3fc', sub: '#bae6fd' },
  neutral: { line: 'rgba(226, 232, 240, 0.72)', title: '#f1f5f9', sub: '#94a3b8' },
}

const CALLOUT_COLORS_LIGHT: Record<CalloutSpec['tone'], { line: string; title: string; sub: string }> = {
  selected: { line: '#d97706', title: '#b45309', sub: '#92400e' },
  danger: { line: '#e11d48', title: '#be123c', sub: '#9f1239' },
  teal: { line: '#0d9488', title: '#0f766e', sub: '#115e59' },
  amber: { line: '#d97706', title: '#b45309', sub: '#92400e' },
  missing: { line: '#0284c7', title: '#0369a1', sub: '#075985' },
  neutral: { line: 'rgba(51, 65, 85, 0.58)', title: '#1e293b', sub: '#475569' },
}

function hasSpecialState(t: ToothRecord): boolean {
  return t.condition !== 'HEALTHY' || t.has_conflict || t.has_patient_reported
}

function pickPriorityCallouts(teeth: ToothRecord[], selectedFdi: string | null, locale: Locale): CalloutSpec[] {
  const isEn = locale === 'en'
  const byFdi = new Map(teeth.map((t) => [t.fdi, t]))
  const picked: CalloutSpec[] = []
  const used = new Set<string>()

  const pushSpec = (fdi: string, subtitle: string, tone: CalloutSpec['tone']) => {
    if (used.has(fdi) || !byFdi.has(fdi) || picked.length >= 5) return
    used.add(fdi)
    picked.push({ fdi, subtitle, tone })
  }

  if (selectedFdi && byFdi.has(selectedFdi)) {
    const sel = byFdi.get(selectedFdi)!
    const selSub =
      sel.is_missing || sel.condition === 'MISSING'
        ? isEn
          ? 'Selected · Missing'
          : '当前选择 · 真实缺牙'
        : sel.has_conflict
          ? isEn
            ? 'Selected · Conflict'
            : '当前选择 · 冲突隔离'
          : isEn
            ? 'Selected'
            : '当前选择'
    pushSpec(sel.fdi, selSub, 'selected')
  }

  for (const t of teeth) {
    if (t.has_conflict) pushSpec(t.fdi, isEn ? 'Alert: Conflict Isolated' : '异常: 冲突自动隔离', 'danger')
    else if (t.condition === 'IMPACTED') pushSpec(t.fdi, isEn ? 'Alert: Impacted' : '异常: 阻生智齿', 'danger')
  }
  for (const t of teeth) {
    if (t.is_missing || t.condition === 'MISSING') pushSpec(t.fdi, isEn ? 'Missing Socket' : '真实缺牙空槽', 'missing')
  }
  for (const t of teeth) {
    if (t.condition === 'IMPLANT') pushSpec(t.fdi, isEn ? 'Implant' : '植体记录', 'teal')
    else if (t.condition === 'ROOT_CANAL') pushSpec(t.fdi, isEn ? 'Root Canal' : '根管已治', 'teal')
    else if (t.condition === 'CROWN') pushSpec(t.fdi, isEn ? 'Ceramic Crown' : '全瓷冠修复', 'teal')
    else if (t.condition === 'FILLING') pushSpec(t.fdi, isEn ? 'Composite Filling' : '树脂充填', 'teal')
  }
  for (const t of teeth) {
    if (t.condition === 'CARIES') pushSpec(t.fdi, isEn ? 'Caries' : '龋坏待治', 'amber')
    else if (t.condition === 'PERIO') pushSpec(t.fdi, isEn ? 'Perio Alert' : '牙周关注', 'amber')
    else if (t.has_patient_reported) pushSpec(t.fdi, isEn ? 'Reported 0.60' : '患者自述 0.60', 'amber')
  }

  if (picked.length < 3) pushSpec('21', '', 'neutral')
  if (picked.length < 4) pushSpec('46', '', 'neutral')
  return picked
}

/** 底部精致冷青全息同心雷达底盘（复刻原设计图 1 悬浮医疗视觉底盘） */
function createHolographicBase(isDark: boolean): THREE.Group {
  const group = new THREE.Group()
  const primaryColor = isDark ? 0x2dd4bf : 0x0d9488
  const subtleColor = isDark ? 0x38bdf8 : 0x64748b

  for (const [radius, width, opacity, color] of [
    [4.45, 0.014, isDark ? 0.28 : 0.18, primaryColor],
    [3.75, 0.009, isDark ? 0.16 : 0.12, subtleColor],
    [2.95, 0.011, isDark ? 0.22 : 0.14, subtleColor],
    [2.05, 0.009, isDark ? 0.14 : 0.1, subtleColor],
    [1.15, 0.011, isDark ? 0.16 : 0.11, primaryColor],
  ] as const) {
    const ringGeo = new THREE.RingGeometry(radius - width, radius + width, 128)
    ringGeo.rotateX(-Math.PI / 2)
    const mat = new THREE.MeshBasicMaterial({
      color,
      transparent: true,
      opacity,
      side: THREE.DoubleSide,
      depthWrite: false,
    })
    group.add(new THREE.Mesh(ringGeo, mat))
  }

  const positions: number[] = []
  for (let i = 0; i < 36; i++) {
    const angle = (i / 36) * Math.PI * 2
    const isCardinal = i % 9 === 0
    const isMajor = i % 3 === 0
    const inner = isCardinal ? 1.15 : isMajor ? 2.95 : 3.95
    const outer = isCardinal ? 4.8 : 4.45
    positions.push(Math.cos(angle) * inner, 0, Math.sin(angle) * inner)
    positions.push(Math.cos(angle) * outer, 0, Math.sin(angle) * outer)
  }
  const tickGeo = new THREE.BufferGeometry()
  tickGeo.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3))
  const tickMat = new THREE.LineBasicMaterial({
    color: subtleColor,
    transparent: true,
    opacity: isDark ? 0.28 : 0.2,
  })
  group.add(new THREE.LineSegments(tickGeo, tickMat))
  group.position.set(0, -2.55, 0.0)
  return group
}

/** 计算上下颌分组的世界平移与微倾（自然微笑正面微俯视，上下颌完整呈现且展开平滑） */
function getRealJawTransform(isUpper: boolean, jawOpenFactor: number): {
  posY: number
  posZ: number
  rotX: number
} {
  if (isUpper) {
    return {
      posY: 0.44 + 0.58 * jawOpenFactor,
      posZ: 0.04,
      rotX: -0.03 - 0.1 * jawOpenFactor,
    }
  }
  return {
    posY: -0.5 + -0.62 * jawOpenFactor,
    posZ: 0.04,
    rotX: 0.19 + 0.24 * jawOpenFactor,
  }
}

/** 构造基于真实解剖网格的单颗牙齿对象（支持真实缺牙隐藏、钛钉种植体、根管芯、补牙、龋齿、阻生倾斜与双层全息光环） */
function buildRealToothObject(
  tooth: ToothRecord,
  asset: RealToothAsset,
  opts: {
    isSelected: boolean
    isHovered: boolean
    xrayMode: boolean
    anomaliesOnly: boolean
    isDark: boolean
    gumStyle: GumStyle
  },
): {
  group: THREE.Group
  hitMesh: THREE.Mesh
  pulseRing?: THREE.Object3D
  localAnchor: THREE.Vector3
} {
  const { isSelected, isHovered, xrayMode, anomaliesOnly, isDark, gumStyle } = opts
  const group = new THREE.Group()

  const isAbnormal = hasSpecialState(tooth)
  const ghosted = anomaliesOnly && !isAbnormal && !isSelected
  const meta = TOOTH_CONDITION_META[tooth.condition]

  // 透明射线拾取代理盒（精准包覆该牙位，保证真实缺牙空槽也能精准悬停和点击！）
  const hitW = Math.max(asset.size.x * 0.92, 0.55)
  const hitH = Math.max(asset.size.y * 0.65, 0.85)
  const hitD = Math.max(asset.size.z * 0.92, 0.55)
  const hitMesh = new THREE.Mesh(
    new THREE.BoxGeometry(hitW, hitH, hitD),
    new THREE.MeshBasicMaterial({ visible: false }),
  )
  hitMesh.position.copy(asset.crownCenter)
  hitMesh.userData = { fdi: tooth.fdi }
  group.add(hitMesh)

  // 从局部 +Y 对齐到该牙真实冠向轴 crownAxis 的四元数（用于精准摆放光环、拔牙窝、种植体钛钉与根管芯）
  const upVec = new THREE.Vector3(0, 1, 0)
  const axisQuat = new THREE.Quaternion().setFromUnitVectors(upVec, asset.crownAxis)

  let pulseRing: THREE.Object3D | undefined
  const ringRadius = Math.max(asset.size.x, asset.size.z) * 0.44

  if (tooth.is_missing || tooth.condition === 'MISSING') {
    // =========================================================================
    // 真实缺牙处理：彻底不渲染实体真牙网格！
    // 在该牙真实牙颈部（cervicalPoint）放置拔牙窝暗影槽 + 极细全息虚线槽环
    // =========================================================================
    const socketColor = tooth.has_conflict ? 0xf43f5e : isSelected ? 0xfbbf24 : isDark ? 0x38bdf8 : 0x0284c7

    const socketMesh = new THREE.Mesh(
      new THREE.CylinderGeometry(ringRadius * 0.68, ringRadius * 0.36, 0.1, 28),
      new THREE.MeshStandardMaterial({
        color: isDark ? 0x07101e : 0x94a3b8,
        roughness: 0.9,
        metalness: 0.05,
        transparent: true,
        opacity: isSelected ? 0.88 : 0.72,
      }),
    )
    socketMesh.position.copy(asset.cervicalPoint).addScaledVector(asset.crownAxis, -0.02)
    socketMesh.quaternion.copy(axisQuat)
    group.add(socketMesh)

    // 极细虚线全息缺牙定位环（干净清爽，绝不叠放高面数线框造成浑浊色块！）
    const circlePts: THREE.Vector3[] = []
    for (let i = 0; i <= 48; i++) {
      const a = (i / 48) * Math.PI * 2
      circlePts.push(new THREE.Vector3(Math.cos(a) * ringRadius * 0.92, 0, Math.sin(a) * ringRadius * 0.92))
    }
    const dashedLine = new THREE.Line(
      new THREE.BufferGeometry().setFromPoints(circlePts),
      new THREE.LineDashedMaterial({
        color: socketColor,
        dashSize: 0.075,
        gapSize: 0.055,
        transparent: true,
        opacity: isSelected || isHovered ? 0.96 : 0.82,
      }),
    )
    dashedLine.computeLineDistances()
    dashedLine.position.copy(asset.cervicalPoint).addScaledVector(asset.crownAxis, 0.1)
    dashedLine.quaternion.copy(axisQuat)
    group.add(dashedLine)

    pulseRing = dashedLine
  } else {
    // =========================================================================
    // 真实人体解剖牙渲染（Dental Scope / BodyParts3D 真牙网格 + Studio HDR PBR）
    // =========================================================================
    const toothNode = new THREE.Group()

    let surfaceColor = new THREE.Color(gumStyle === 'CLINICAL' ? '#faf8f2' : '#f7f9fb')
    let emissiveColor = new THREE.Color(isDark ? '#0b1829' : '#000000')
    let emissiveIntensity = isDark ? 0.05 : 0.0
    let opacity = 1.0

    if (tooth.has_conflict || tooth.condition === 'IMPACTED') {
      surfaceColor = new THREE.Color('#fb7185')
      emissiveColor = new THREE.Color('#e11d48')
      emissiveIntensity = isSelected ? 0.52 : 0.36
      opacity = 0.88
    } else if (tooth.condition === 'IMPLANT') {
      surfaceColor = new THREE.Color('#5eead4')
      emissiveColor = new THREE.Color('#0d9488')
      emissiveIntensity = isSelected ? 0.48 : 0.32
      opacity = 0.72
    } else if (tooth.condition === 'ROOT_CANAL') {
      surfaceColor = new THREE.Color('#e0f2fe')
      emissiveColor = new THREE.Color('#0284c7')
      emissiveIntensity = isSelected ? 0.38 : 0.2
      opacity = 0.8
    } else if (tooth.condition === 'CROWN') {
      surfaceColor = new THREE.Color('#ecfdf5')
      emissiveColor = new THREE.Color('#14b8a6')
      emissiveIntensity = isSelected ? 0.32 : 0.15
    } else if (tooth.condition === 'FILLING') {
      surfaceColor = new THREE.Color('#f1f5f9')
      emissiveColor = new THREE.Color('#2563eb')
      emissiveIntensity = isSelected ? 0.28 : 0.1
    } else if (tooth.condition === 'CARIES') {
      surfaceColor = new THREE.Color('#fef3c7')
      emissiveColor = new THREE.Color('#d97706')
      emissiveIntensity = isSelected ? 0.36 : 0.2
    } else if (tooth.condition === 'PERIO') {
      surfaceColor = new THREE.Color('#ffedd5')
      emissiveColor = new THREE.Color('#ea580c')
      emissiveIntensity = isSelected ? 0.36 : 0.18
    } else if (tooth.has_patient_reported) {
      surfaceColor = new THREE.Color('#fef9e7')
      emissiveColor = new THREE.Color('#f59e0b')
      emissiveIntensity = isSelected ? 0.4 : 0.22
    } else if (isSelected) {
      surfaceColor = new THREE.Color('#fffbeb')
      emissiveColor = new THREE.Color('#f59e0b')
      emissiveIntensity = 0.28
    } else if (isHovered) {
      emissiveColor = new THREE.Color('#14b8a6')
      emissiveIntensity = 0.2
    }

    if (ghosted) {
      opacity = 0.12
      emissiveIntensity = 0.02
    } else if (xrayMode) {
      surfaceColor = isAbnormal ? new THREE.Color(meta.colorHex) : new THREE.Color(isDark ? '#7dd3fc' : '#0284c7')
      opacity = isAbnormal ? 0.46 : 0.26
      emissiveIntensity = Math.max(emissiveIntensity, 0.28)
    }

    const mat = new THREE.MeshPhysicalMaterial({
      color: surfaceColor,
      vertexColors: true,
      emissive: emissiveColor,
      emissiveIntensity,
      roughness: tooth.condition === 'CROWN' || tooth.condition === 'IMPLANT' ? 0.1 : 0.17,
      metalness: 0.02,
      ior: 1.62, // 真实人类牙釉质折射率
      clearcoat: xrayMode ? 0.25 : 1.0,
      clearcoatRoughness: 0.09,
      envMapIntensity: isDark ? 1.15 : 1.25,
      sheen: 0.32,
      sheenRoughness: 0.35,
      sheenColor: new THREE.Color(isDark ? '#e0f2fe' : '#ffffff'),
      transparent: opacity < 0.99,
      opacity,
      depthWrite: !ghosted && !xrayMode && opacity >= 0.95,
    })

    const mesh = new THREE.Mesh(asset.geometry, mat)
    toothNode.add(mesh)

    // 阻生智齿：围绕自身真实解剖质心做 32° 近中倾斜埋伏
    if (tooth.condition === 'IMPACTED') {
      const pivot = asset.cervicalPoint.clone()
      const isLeft = Number(tooth.fdi[0]) === 2 || Number(tooth.fdi[0]) === 3
      const tiltDir = (isLeft ? 1 : -1) * (asset.isUpper ? -0.45 : 0.45)
      toothNode.position.copy(pivot)
      mesh.position.copy(pivot).negate()
      toothNode.rotation.z = tiltDir
      toothNode.position.addScaledVector(asset.crownAxis, -0.22)
    }

    group.add(toothNode)

    // 种植体：沿真实解剖根轴（cervical -> apex）置入金属钛合金螺纹植体
    if (tooth.condition === 'IMPLANT') {
      const rootDir = new THREE.Vector3().subVectors(asset.apexPoint, asset.cervicalPoint).normalize()
      const rootQuat = new THREE.Quaternion().setFromUnitVectors(upVec, rootDir)
      const len = Math.max(0.75, asset.rootLength * 0.78)
      const titaniumMat = new THREE.MeshStandardMaterial({
        color: 0xe2e8f0,
        emissive: 0x14b8a6,
        emissiveIntensity: xrayMode ? 0.85 : 0.38,
        metalness: 0.9,
        roughness: 0.18,
      })
      const fixtureGroup = new THREE.Group()
      fixtureGroup.position.copy(asset.cervicalPoint).addScaledVector(rootDir, len * 0.5)
      fixtureGroup.quaternion.copy(rootQuat)

      const post = new THREE.Mesh(new THREE.CylinderGeometry(0.15, 0.105, len, 20), titaniumMat)
      fixtureGroup.add(post)
      for (let i = 0; i < 6; i++) {
        const yOff = -len * 0.38 + (i / 5) * len * 0.74
        const r = 0.165 - i * 0.008
        const thread = new THREE.Mesh(new THREE.TorusGeometry(r, 0.022, 8, 22), titaniumMat)
        thread.rotation.x = Math.PI / 2
        thread.position.y = yOff
        fixtureGroup.add(thread)
      }
      group.add(fixtureGroup)
    }

    // 根管治疗：沿真实根管轴线发光蓝色充填芯
    if (tooth.condition === 'ROOT_CANAL') {
      const rootDir = new THREE.Vector3().subVectors(asset.apexPoint, asset.cervicalPoint).normalize()
      const rootQuat = new THREE.Quaternion().setFromUnitVectors(upVec, rootDir)
      const len = Math.max(0.85, asset.rootLength * 0.88)
      const canal = new THREE.Mesh(
        new THREE.CylinderGeometry(0.065, 0.025, len, 14),
        new THREE.MeshStandardMaterial({
          color: 0x38bdf8,
          emissive: 0x0ea5e9,
          emissiveIntensity: xrayMode ? 1.6 : 0.95,
          roughness: 0.15,
        }),
      )
      canal.position.copy(asset.cervicalPoint).addScaledVector(rootDir, len * 0.44)
      canal.quaternion.copy(rootQuat)
      group.add(canal)
    }

    // 树脂充填：在真实咬合面精准点缀高光蓝白复合树脂嵌体
    if (tooth.condition === 'FILLING') {
      const inlay = new THREE.Mesh(
        new THREE.SphereGeometry(ringRadius * 0.42, 18, 14),
        new THREE.MeshPhysicalMaterial({
          color: 0x60a5fa,
          emissive: 0x2563eb,
          emissiveIntensity: 0.45,
          roughness: 0.1,
          clearcoat: 1.0,
        }),
      )
      inlay.scale.set(1.0, 0.36, 0.92)
      inlay.position.copy(asset.occlusalTip).addScaledVector(asset.crownAxis, -0.05)
      inlay.quaternion.copy(axisQuat)
      group.add(inlay)
    }

    // 龋齿：在真实咬合面精准点缀琥珀龋坏灶
    if (tooth.condition === 'CARIES') {
      const lesion = new THREE.Mesh(
        new THREE.SphereGeometry(ringRadius * 0.34, 16, 12),
        new THREE.MeshStandardMaterial({
          color: 0x92400e,
          emissive: 0xf59e0b,
          emissiveIntensity: 0.55,
          roughness: 0.5,
        }),
      )
      lesion.scale.set(1.0, 0.4, 0.9)
      lesion.position.copy(asset.occlusalTip).addScaledVector(asset.crownAxis, -0.04)
      lesion.quaternion.copy(axisQuat)
      group.add(lesion)
    }
  }

  // =========================================================================
  // 对标设计图 1 的双层发光青金全息选中环 / 冲突红环 / 自述琥珀环
  // =========================================================================
  const haloAnchor =
    tooth.is_missing || tooth.condition === 'MISSING'
      ? asset.cervicalPoint.clone().addScaledVector(asset.crownAxis, 0.14)
      : asset.crownCenter.clone()

  if (isSelected) {
    const innerRing = new THREE.Mesh(
      new THREE.TorusGeometry(ringRadius * 1.18, 0.026, 12, 48),
      new THREE.MeshBasicMaterial({
        color: tooth.has_conflict ? 0xf43f5e : 0xfbbf24,
        transparent: true,
        opacity: 0.96,
      }),
    )
    innerRing.position.copy(haloAnchor)
    innerRing.quaternion.copy(axisQuat)
    innerRing.rotateX(Math.PI / 2)
    group.add(innerRing)

    const outerRing = new THREE.Mesh(
      new THREE.TorusGeometry(ringRadius * 1.5, 0.018, 10, 48),
      new THREE.MeshBasicMaterial({
        color: 0x2dd4bf,
        transparent: true,
        opacity: 0.85,
      }),
    )
    outerRing.position.copy(haloAnchor)
    outerRing.quaternion.copy(axisQuat)
    outerRing.rotateX(Math.PI / 2)
    group.add(outerRing)
    pulseRing = outerRing
  } else if (tooth.has_conflict || tooth.has_patient_reported || isHovered) {
    const haloColor = tooth.has_conflict ? 0xf43f5e : tooth.has_patient_reported ? 0xf59e0b : 0x2dd4bf
    const halo = new THREE.Mesh(
      new THREE.TorusGeometry(ringRadius * 1.12, 0.018, 10, 40),
      new THREE.MeshBasicMaterial({
        color: haloColor,
        transparent: true,
        opacity: 0.78,
      }),
    )
    halo.position.copy(haloAnchor)
    halo.quaternion.copy(axisQuat)
    halo.rotateX(Math.PI / 2)
    group.add(halo)
    pulseRing = halo
  }

  return { group, hitMesh, pulseRing, localAnchor: haloAnchor }
}

export function DentalTwin3DCanvas({
  teeth,
  selectedFdi,
  onSelectTooth,
  theme = 'dark',
  heightClass = 'h-[450px] sm:h-[520px]',
  showQuickMatrix = true,
}: DentalTwin3DCanvasProps) {
  const { locale, bi } = useI18n()
  const containerRef = useRef<HTMLDivElement | null>(null)
  const [preset, setPreset] = useState<ViewPreset>('FULL')
  const [gumStyle, setGumStyle] = useState<GumStyle>('FROSTED')
  const [hoveredTooth, setHoveredTooth] = useState<{ tooth: ToothRecord; x: number; y: number } | null>(null)
  const [modelLoading, setModelLoading] = useState(true)
  const [loadFailed, setLoadFailed] = useState(false)

  const teethMap = useMemo(() => {
    const map = new Map<string, ToothRecord>()
    for (const t of teeth) map.set(t.fdi, t)
    return map
  }, [teeth])

  const calloutSpecs = useMemo(() => pickPriorityCallouts(teeth, selectedFdi, locale), [teeth, selectedFdi, locale])
  const calloutSpecsRef = useRef<CalloutSpec[]>(calloutSpecs)
  calloutSpecsRef.current = calloutSpecs

  const calloutSvgRef = useRef<SVGSVGElement | null>(null)
  const calloutLineRefs = useRef<Record<string, SVGPolylineElement | null>>({})
  const calloutDotRefs = useRef<Record<string, SVGCircleElement | null>>({})
  const calloutLabelRefs = useRef<Record<string, HTMLButtonElement | null>>({})

  const onSelectRef = useRef(onSelectTooth)
  onSelectRef.current = onSelectTooth
  const hoveredFdiRef = useRef<string | null>(null)
  const teethRef = useRef(teeth)
  teethRef.current = teeth
  const selectedRef = useRef(selectedFdi)
  selectedRef.current = selectedFdi
  const presetRef = useRef(preset)
  presetRef.current = preset
  const gumStyleRef = useRef(gumStyle)
  gumStyleRef.current = gumStyle

  const sceneStateRef = useRef<{
    scene: THREE.Scene
    camera: THREE.PerspectiveCamera
    renderer: THREE.WebGLRenderer
    controls: OrbitControls
    upperJawGroup: THREE.Group
    lowerJawGroup: THREE.Group
    bundle: RealDentalAnatomyBundle | null
    toothLocalAnchors: Map<string, { isUpper: boolean; pos: THREE.Vector3 }>
    hitMeshes: THREE.Mesh[]
    pulseRings: THREE.Object3D[]
    targetCamPos: THREE.Vector3 | null
    targetLookAt: THREE.Vector3 | null
    rebuildTeeth: () => void
  } | null>(null)

  useEffect(() => {
    const el = containerRef.current
    if (!el) return

    let renderer: THREE.WebGLRenderer
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'high-performance' })
    } catch {
      setLoadFailed(true)
      setModelLoading(false)
      return
    }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
    renderer.setSize(el.clientWidth || 680, el.clientHeight || 480)
    renderer.toneMapping = THREE.ACESFilmicToneMapping
    renderer.toneMappingExposure = theme === 'dark' ? 1.02 : 0.98
    el.innerHTML = ''
    el.appendChild(renderer.domElement)

    const scene = new THREE.Scene()

    // Studio HDR 摄影棚级 IBL 环境反射贴图（柔和通透的瓷釉质高光反射）
    const pmrem = new THREE.PMREMGenerator(renderer)
    const envRT = pmrem.fromScene(new RoomEnvironment(), 0.045)
    scene.environment = envRT.texture

    const camera = new THREE.PerspectiveCamera(
      29.5,
      Math.max(el.clientWidth, 1) / Math.max(el.clientHeight, 1),
      0.1,
      80,
    )
    // 黄金画廊级留白构图：完整上下颌牙弓居中悬浮约占画布 64%，四周留足高级呼吸空间与引线展示区
    camera.position.set(0, 1.95, 16.4)

    const controls = new OrbitControls(camera, renderer.domElement)
    controls.enableDamping = true
    controls.dampingFactor = 0.075
    controls.minDistance = 5.2
    controls.maxDistance = 24
    controls.maxPolarAngle = Math.PI * 0.85
    controls.minPolarAngle = Math.PI * 0.14
    controls.target.set(0, -0.22, 0.0)

    // 旗舰医学级三点雕塑光：暖白主光刻画瓷釉立体感 + 冰青轮廓光点亮磨砂玻璃边缘 + 柔和底光提亮下磨牙咬合面
    const hemi = new THREE.HemisphereLight(0xf4faff, 0x162234, theme === 'dark' ? 0.68 : 0.9)
    scene.add(hemi)
    const keyLight = new THREE.DirectionalLight(0xfffaf2, theme === 'dark' ? 1.18 : 1.32)
    keyLight.position.set(4.5, 8.2, 10.5)
    scene.add(keyLight)
    const rimLeft = new THREE.DirectionalLight(0x38bdf8, theme === 'dark' ? 1.25 : 0.5)
    rimLeft.position.set(-8.5, 3.2, -6.5)
    scene.add(rimLeft)
    const rimRight = new THREE.DirectionalLight(0x2dd4bf, theme === 'dark' ? 1.1 : 0.45)
    rimRight.position.set(8.5, 2.5, -5.5)
    scene.add(rimRight)
    const underFill = new THREE.PointLight(0xdbeafe, theme === 'dark' ? 0.52 : 0.35, 24)
    underFill.position.set(0, -4.2, 7.5)
    scene.add(underFill)

    const baseGroup = createHolographicBase(theme === 'dark')
    const upperJawGroup = new THREE.Group()
    const lowerJawGroup = new THREE.Group()
    scene.add(baseGroup, upperJawGroup, lowerJawGroup)

    const state = {
      scene,
      camera,
      renderer,
      controls,
      upperJawGroup,
      lowerJawGroup,
      bundle: null as RealDentalAnatomyBundle | null,
      toothLocalAnchors: new Map<string, { isUpper: boolean; pos: THREE.Vector3 }>(),
      hitMeshes: [] as THREE.Mesh[],
      pulseRings: [] as THREE.Object3D[],
      targetCamPos: null as THREE.Vector3 | null,
      targetLookAt: null as THREE.Vector3 | null,
      rebuildTeeth: () => {},
    }

    state.rebuildTeeth = () => {
      const bundle = state.bundle
      if (!bundle) return

      while (upperJawGroup.children.length > 0) upperJawGroup.remove(upperJawGroup.children[0])
      while (lowerJawGroup.children.length > 0) lowerJawGroup.remove(lowerJawGroup.children[0])
      state.hitMeshes = []
      state.pulseRings = []
      state.toothLocalAnchors.clear()

      const isDark = theme === 'dark'
      const curPreset = presetRef.current
      const curGumStyle = gumStyleRef.current
      const jawOpenFactor = curPreset === 'OPEN_JAW' ? 1 : 0
      const xrayMode = curPreset === 'XRAY'
      const anomaliesOnly = curPreset === 'ANOMALIES'

      const upTr = getRealJawTransform(true, jawOpenFactor)
      upperJawGroup.position.set(0, upTr.posY, upTr.posZ)
      upperJawGroup.rotation.set(upTr.rotX, 0, 0)

      const lowTr = getRealJawTransform(false, jawOpenFactor)
      lowerJawGroup.position.set(0, lowTr.posY, lowTr.posZ)
      lowerJawGroup.rotation.set(lowTr.rotX, 0, 0)

      // 1. 真实解剖上/下牙龈网格（烘焙柔和边缘过渡着色，支持「全息磨砂玻璃」与「临床丝绒珊瑚粉」双奢华质感）
      const isClinicalGum = curGumStyle === 'CLINICAL' && !xrayMode
      const gumMat = new THREE.MeshPhysicalMaterial({
        color: xrayMode
          ? isDark
            ? 0x164e63
            : 0x0e7490
          : isClinicalGum
            ? 0xe49da8
            : isDark
              ? 0x8bb0cc
              : 0xdcaeb7,
        vertexColors: true,
        emissive: xrayMode ? 0x0ea5e9 : isClinicalGum ? 0x451524 : isDark ? 0x17324d : 0x2d1820,
        emissiveIntensity: xrayMode ? 0.28 : isClinicalGum ? 0.14 : isDark ? 0.24 : 0.04,
        roughness: isClinicalGum ? 0.28 : 0.2,
        metalness: 0.02,
        clearcoat: isClinicalGum ? 0.85 : 1.0,
        clearcoatRoughness: isClinicalGum ? 0.22 : 0.14,
        sheen: isClinicalGum ? 0.65 : 0.85,
        sheenColor: new THREE.Color(isClinicalGum ? '#ffe4e8' : '#e0f2fe'),
        transparent: true,
        opacity: xrayMode ? 0.14 : anomaliesOnly ? 0.15 : isClinicalGum ? 0.62 : isDark ? 0.34 : 0.44,
        side: THREE.DoubleSide,
        depthWrite: false,
      })

      if (bundle.gingivaUpper) {
        const m = new THREE.Mesh(bundle.gingivaUpper, gumMat)
        m.renderOrder = 3
        upperJawGroup.add(m)
      }
      if (bundle.gingivaLower) {
        const m = new THREE.Mesh(bundle.gingivaLower, gumMat)
        m.renderOrder = 3
        lowerJawGroup.add(m)
      }

      // 2. X 光透视模式下显现真实上/下颌骨与牙槽骨透视结构！
      if (xrayMode) {
        const boneMat = new THREE.MeshPhysicalMaterial({
          color: isDark ? 0x38bdf8 : 0x0284c7,
          emissive: 0x0369a1,
          emissiveIntensity: 0.25,
          roughness: 0.4,
          transparent: true,
          opacity: 0.13,
          side: THREE.DoubleSide,
          depthWrite: false,
        })
        for (const bg of bundle.upperBones) {
          const bm = new THREE.Mesh(bg, boneMat)
          bm.renderOrder = 1
          upperJawGroup.add(bm)
        }
        for (const bg of bundle.lowerBones) {
          const bm = new THREE.Mesh(bg, boneMat)
          bm.renderOrder = 1
          lowerJawGroup.add(bm)
        }
      }

      // 3. 渲染全部 32 颗真实人体解剖牙齿（缺失牙直接隐藏网格，呈现真实缺牙空槽）
      for (const tooth of teethRef.current) {
        const asset = bundle.teeth.get(tooth.fdi)
        if (!asset) continue
        const built = buildRealToothObject(tooth, asset, {
          isSelected: selectedRef.current === tooth.fdi,
          isHovered: hoveredFdiRef.current === tooth.fdi,
          xrayMode,
          anomaliesOnly,
          isDark,
          gumStyle: curGumStyle,
        })
        if (asset.isUpper) upperJawGroup.add(built.group)
        else lowerJawGroup.add(built.group)
        state.hitMeshes.push(built.hitMesh)
        state.toothLocalAnchors.set(tooth.fdi, { isUpper: asset.isUpper, pos: built.localAnchor })
        if (built.pulseRing) state.pulseRings.push(built.pulseRing)
      }
    }

    sceneStateRef.current = state

    let cancelled = false
    setModelLoading(true)
    loadRealDentalAnatomy()
      .then((bundle) => {
        if (cancelled) return
        state.bundle = bundle
        setModelLoading(false)
        setLoadFailed(false)
        state.rebuildTeeth()
      })
      .catch(() => {
        if (cancelled) return
        setModelLoading(false)
        setLoadFailed(true)
      })

    const raycaster = new THREE.Raycaster()
    const pointer = new THREE.Vector2()
    let downX = 0
    let downY = 0

    const pickTooth = (clientX: number, clientY: number): string | null => {
      const rect = renderer.domElement.getBoundingClientRect()
      pointer.x = ((clientX - rect.left) / rect.width) * 2 - 1
      pointer.y = -((clientY - rect.top) / rect.height) * 2 + 1
      raycaster.setFromCamera(pointer, camera)
      const hits = raycaster.intersectObjects(state.hitMeshes, false)
      return (hits[0]?.object?.userData?.fdi as string) || null
    }

    const onPointerMove = (e: PointerEvent) => {
      const fdi = pickTooth(e.clientX, e.clientY)
      renderer.domElement.style.cursor = fdi ? 'pointer' : 'grab'
      if (fdi !== hoveredFdiRef.current) {
        hoveredFdiRef.current = fdi
        state.rebuildTeeth()
      }
      if (fdi) {
        const rect = el.getBoundingClientRect()
        const tooth = teethRef.current.find((t) => t.fdi === fdi)
        if (tooth) {
          setHoveredTooth({ tooth, x: e.clientX - rect.left, y: e.clientY - rect.top })
        }
      } else {
        setHoveredTooth(null)
      }
    }

    const onPointerDown = (e: PointerEvent) => {
      downX = e.clientX
      downY = e.clientY
      state.targetCamPos = null
      state.targetLookAt = null
    }

    const onPointerUp = (e: PointerEvent) => {
      const moved = Math.hypot(e.clientX - downX, e.clientY - downY)
      if (moved > 6) return
      const fdi = pickTooth(e.clientX, e.clientY)
      if (fdi) onSelectRef.current(fdi)
    }

    const onPointerLeave = () => {
      if (hoveredFdiRef.current !== null) {
        hoveredFdiRef.current = null
        state.rebuildTeeth()
      }
      setHoveredTooth(null)
    }

    renderer.domElement.addEventListener('pointermove', onPointerMove)
    renderer.domElement.addEventListener('pointerdown', onPointerDown)
    renderer.domElement.addEventListener('pointerup', onPointerUp)
    renderer.domElement.addEventListener('pointerleave', onPointerLeave)

    const resizeObserver = new ResizeObserver(() => {
      if (!el.clientWidth || !el.clientHeight) return
      camera.aspect = el.clientWidth / el.clientHeight
      camera.updateProjectionMatrix()
      renderer.setSize(el.clientWidth, el.clientHeight)
    })
    resizeObserver.observe(el)

    // 实时 60fps 3D→2D 投影计算悬浮折线引线（直接读取真牙世界矩阵坐标）
    const worldVec = new THREE.Vector3()
    const projVec = new THREE.Vector3()
    const updateCalloutsOverlay = () => {
      const width = el.clientWidth
      const height = el.clientHeight
      const specs = calloutSpecsRef.current
      const showOverlay = Boolean(state.bundle) && width >= 460 && height >= 300
      if (calloutSvgRef.current) {
        calloutSvgRef.current.style.opacity = showOverlay ? '1' : '0'
      }
      if (!showOverlay || specs.length === 0) return

      upperJawGroup.updateWorldMatrix(true, false)
      lowerJawGroup.updateWorldMatrix(true, false)

      type Projected = { spec: CalloutSpec; ax: number; ay: number; side: 'left' | 'right'; targetY: number }
      const leftList: Projected[] = []
      const rightList: Projected[] = []

      for (const spec of specs) {
        const anchorInfo = state.toothLocalAnchors.get(spec.fdi)
        if (!anchorInfo) continue
        const jawGrp = anchorInfo.isUpper ? upperJawGroup : lowerJawGroup
        worldVec.copy(anchorInfo.pos).applyMatrix4(jawGrp.matrixWorld)
        projVec.copy(worldVec).project(camera)
        const ax = (projVec.x * 0.5 + 0.5) * width
        const ay = (-projVec.y * 0.5 + 0.5) * height
        const side: 'left' | 'right' = ax < width * 0.5 ? 'left' : 'right'
        const clampedY = Math.max(76, Math.min(height - 82, ay - (anchorInfo.isUpper ? 18 : -10)))
        const entry: Projected = { spec, ax, ay, side, targetY: clampedY }
        if (side === 'left') leftList.push(entry)
        else rightList.push(entry)
      }

      const spreadSide = (list: Projected[]) => {
        list.sort((a, b) => a.targetY - b.targetY)
        const minGap = 54
        for (let i = 1; i < list.length; i++) {
          if (list[i].targetY - list[i - 1].targetY < minGap) {
            list[i].targetY = list[i - 1].targetY + minGap
          }
        }
        const maxBottom = height - 82
        if (list.length > 0 && list[list.length - 1].targetY > maxBottom) {
          const shift = list[list.length - 1].targetY - maxBottom
          for (const item of list) item.targetY = Math.max(72, item.targetY - shift)
        }
      }
      spreadSide(leftList)
      spreadSide(rightList)

      for (const item of [...leftList, ...rightList]) {
        const { spec, ax, ay, side, targetY } = item
        const lineEl = calloutLineRefs.current[spec.fdi]
        const dotEl = calloutDotRefs.current[spec.fdi]
        const labelEl = calloutLabelRefs.current[spec.fdi]
        const visible = ax > 16 && ax < width - 16 && ay > 24 && ay < height - 30

        const edgeX = side === 'left' ? Math.max(120, width * 0.16) : Math.min(width - 120, width * 0.84)
        const elbowDx = Math.min(34, Math.abs(edgeX - ax) * 0.45)
        const elbowX = side === 'left' ? Math.max(edgeX + 18, ax - elbowDx) : Math.min(edgeX - 18, ax + elbowDx)

        if (dotEl) {
          dotEl.setAttribute('cx', ax.toFixed(1))
          dotEl.setAttribute('cy', ay.toFixed(1))
          dotEl.style.opacity = visible ? '1' : '0'
        }
        if (lineEl) {
          lineEl.setAttribute(
            'points',
            `${ax.toFixed(1)},${ay.toFixed(1)} ${elbowX.toFixed(1)},${targetY.toFixed(1)} ${edgeX.toFixed(1)},${targetY.toFixed(1)}`,
          )
          lineEl.style.opacity = visible ? '1' : '0'
        }
        if (labelEl) {
          labelEl.style.opacity = visible ? '1' : '0'
          labelEl.style.pointerEvents = visible ? 'auto' : 'none'
          if (side === 'left') {
            labelEl.style.transform = `translate3d(${(edgeX - 8).toFixed(1)}px, ${targetY.toFixed(1)}px, 0) translate(-100%, -50%)`
            labelEl.style.textAlign = 'right'
          } else {
            labelEl.style.transform = `translate3d(${(edgeX + 8).toFixed(1)}px, ${targetY.toFixed(1)}px, 0) translate(0%, -50%)`
            labelEl.style.textAlign = 'left'
          }
        }
      }
    }

    let raf = 0
    const clock = new THREE.Timer()
    clock.connect(document)
    const animate = () => {
      raf = requestAnimationFrame(animate)
      clock.update()
      const t = clock.getElapsed()

      for (const ring of state.pulseRings) {
        const s = 1 + Math.sin(t * 2.8) * 0.045
        ring.scale.set(s, s, s)
      }

      if (state.targetCamPos && state.targetLookAt) {
        camera.position.lerp(state.targetCamPos, 0.085)
        controls.target.lerp(state.targetLookAt, 0.095)
        if (
          camera.position.distanceTo(state.targetCamPos) < 0.04 &&
          controls.target.distanceTo(state.targetLookAt) < 0.04
        ) {
          state.targetCamPos = null
          state.targetLookAt = null
        }
      }

      controls.update()
      renderer.render(scene, camera)
      updateCalloutsOverlay()
    }
    animate()

    return () => {
      cancelled = true
      cancelAnimationFrame(raf)
      resizeObserver.disconnect()
      renderer.domElement.removeEventListener('pointermove', onPointerMove)
      renderer.domElement.removeEventListener('pointerdown', onPointerDown)
      renderer.domElement.removeEventListener('pointerup', onPointerUp)
      renderer.domElement.removeEventListener('pointerleave', onPointerLeave)
      clock.dispose()
      controls.dispose()
      envRT.dispose()
      pmrem.dispose()
      renderer.dispose()
      sceneStateRef.current = null
    }
  }, [theme])

  useEffect(() => {
    const st = sceneStateRef.current
    if (!st || !st.bundle) return
    st.rebuildTeeth()

    if (selectedFdi) {
      const anchor = st.toothLocalAnchors.get(selectedFdi)
      if (anchor) {
        const jawGrp = anchor.isUpper ? st.upperJawGroup : st.lowerJawGroup
        jawGrp.updateWorldMatrix(true, false)
        const wp = anchor.pos.clone().applyMatrix4(jawGrp.matrixWorld)
        const gentleX = Math.max(-2.8, Math.min(2.8, wp.x * 0.75))
        const gentleY = preset === 'OPEN_JAW' ? 2.65 : 2.0 + (anchor.isUpper ? -0.15 : 0.2)
        const gentleZ = preset === 'OPEN_JAW' ? 17.6 : 16.0
        st.targetCamPos = new THREE.Vector3(gentleX, gentleY, gentleZ)
        st.targetLookAt = new THREE.Vector3(wp.x * 0.1, -0.22, 0.0)
      }
    }
  }, [teeth, selectedFdi, preset, gumStyle])

  function resetCamera() {
    setPreset('FULL')
    const st = sceneStateRef.current
    if (!st) return
    st.targetCamPos = new THREE.Vector3(0, 1.95, 16.4)
    st.targetLookAt = new THREE.Vector3(0, -0.22, 0.0)
  }

  const isDark = theme === 'dark'
  const palette = isDark ? CALLOUT_COLORS : CALLOUT_COLORS_LIGHT

  return (
    <div className="dental-3d-root space-y-3">
      <div
        className={`twin-stage relative w-full ${heightClass} rounded-2xl overflow-hidden border transition-colors ${
          isDark
            ? 'border-teal-500/25 bg-[#07111e] shadow-[inset_0_0_80px_rgba(13,148,136,0.14)]'
            : 'border-slate-200 bg-gradient-to-b from-[#edf5f8] via-[#f7fbfd] to-[#e7eff4]'
        }`}
        style={{
          backgroundImage: isDark
            ? 'radial-gradient(circle at 50% 45%, rgba(20, 184, 166, 0.15), transparent 60%), radial-gradient(rgba(148, 163, 184, 0.14) 1px, transparent 1px)'
            : 'radial-gradient(circle at 50% 45%, rgba(13, 148, 136, 0.08), transparent 60%), radial-gradient(rgba(100, 116, 139, 0.14) 1px, transparent 1px)',
          backgroundSize: '100% 100%, 24px 24px',
        }}
      >
        {/* 左上角交互提示 + 牙龈质感切换胶囊 */}
        <div className="absolute top-3 left-3 z-20 flex flex-wrap items-center gap-1.5 max-w-[68%]">
          <span
            className={`pointer-events-none inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-semibold backdrop-blur-md border ${
              isDark
                ? 'bg-slate-900/78 text-teal-300 border-teal-500/30'
                : 'bg-white/88 text-teal-800 border-teal-200'
            }`}
          >
            <Sparkles className="h-3 w-3 shrink-0" />
            <span className="truncate">{bi('真实人体解剖 3D · 拖拽 360° · 点击任意牙位', '3D Human Dental Anatomy · Drag 360° · Click Any Tooth')}</span>
          </span>
          <button
            type="button"
            onClick={() => setGumStyle((prev) => (prev === 'FROSTED' ? 'CLINICAL' : 'FROSTED'))}
            className={`dental-3d-btn inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11px] font-semibold backdrop-blur-md border cursor-pointer transition-colors ${
              isDark
                ? '!bg-slate-900/80 !text-slate-200 !border-slate-700 hover:!border-teal-400'
                : '!bg-white/90 !text-slate-700 !border-slate-200 hover:!border-teal-500'
            }`}
            title={bi('切换半透明全息磨砂牙龈或临床拟真牙龈', 'Switch between frosted glass gingiva and realistic clinical gingiva')}
          >
            <Palette className="h-3 w-3 text-teal-400 shrink-0" />
            <span>{gumStyle === 'FROSTED' ? bi('全息磨砂龈', 'Frosted Gum') : bi('临床拟真龈', 'Clinical Gum')}</span>
          </button>
        </div>

        {/* 右上角紧凑图例 */}
        <div
          className={`pointer-events-none absolute top-3 right-3 z-20 hidden md:flex flex-col gap-1 rounded-xl px-2.5 py-2 text-[11px] backdrop-blur-md border ${
            isDark
              ? 'bg-slate-900/75 text-slate-300 border-slate-700/70'
              : 'bg-white/85 text-slate-700 border-slate-200'
          }`}
        >
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full border border-dashed border-sky-400 bg-transparent" />
            {bi('真实缺牙空槽', 'Missing Socket')}
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-teal-400" />
            {bi('种植 / 冠 / 根管 / 补牙', 'Implant / Crown / RCT / Filling')}
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-amber-400" />
            {bi('当前选中 / 龋齿 / 自述', 'Selected / Caries / Reported')}
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-rose-500" />
            {bi('阻生 / 冲突自动隔离', 'Impacted / Conflict Isolated')}
          </span>
        </div>

        {/* 3D WebGL 渲染容器 + 加载指示 */}
        {loadFailed ? (
          <div className="flex h-full flex-col items-center justify-center p-6 text-center">
            <p className={`text-sm font-semibold ${isDark ? 'text-slate-200' : 'text-slate-800'}`}>
              {bi('3D 解剖模型暂未就绪，可使用下方 32 颗 FDI 交互牙位矩阵查看全部单牙档案。', '3D anatomy model is unavailable. Use the 32-tooth FDI matrix below to inspect every tooth.')}
            </p>
          </div>
        ) : (
          <>
            <div ref={containerRef} className="h-full w-full" aria-label={bi('3D 32颗FDI真实解剖牙位数字孪生画布', 'Interactive 3D 32-Tooth FDI Dental Twin Canvas')} />
            {modelLoading && (
              <div className="pointer-events-none absolute inset-0 z-20 flex items-center justify-center">
                <div
                  className={`rounded-2xl px-4 py-2.5 text-[13px] font-semibold backdrop-blur-md border shadow-lg ${
                    isDark
                      ? 'bg-slate-900/85 text-teal-300 border-teal-500/35'
                      : 'bg-white/90 text-teal-800 border-teal-200'
                  }`}
                >
                  {bi('正在载入真实人体解剖 32 颗牙位 3D 模型…', 'Loading 3D 32-tooth dental anatomy model…')}
                </div>
              </div>
            )}
          </>
        )}

        {/* 3D→2D 实时悬浮折线引线标注层 */}
        {!loadFailed && (
          <>
            <svg
              ref={calloutSvgRef}
              className="pointer-events-none absolute inset-0 z-10 h-full w-full transition-opacity duration-200"
              aria-hidden="true"
            >
              {calloutSpecs.map((spec) => {
                const c = palette[spec.tone]
                return (
                  <g key={spec.fdi}>
                    <polyline
                      ref={(el) => {
                        calloutLineRefs.current[spec.fdi] = el
                      }}
                      fill="none"
                      stroke={c.line}
                      strokeWidth={spec.tone === 'selected' ? 1.65 : 1.25}
                      strokeDasharray={spec.tone === 'missing' ? '4 3' : undefined}
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      style={{ opacity: 0 }}
                    />
                    <circle
                      ref={(el) => {
                        calloutDotRefs.current[spec.fdi] = el
                      }}
                      r={spec.tone === 'selected' ? 3.5 : 2.6}
                      fill={c.line}
                      style={{ opacity: 0 }}
                    />
                  </g>
                )
              })}
            </svg>

            <div className="pointer-events-none absolute inset-0 z-10 overflow-hidden">
              {calloutSpecs.map((spec) => {
                const c = palette[spec.tone]
                return (
                  <button
                    key={spec.fdi}
                    type="button"
                    ref={(el) => {
                      calloutLabelRefs.current[spec.fdi] = el
                    }}
                    onClick={() => onSelectTooth(spec.fdi)}
                    className="dental-3d-btn absolute top-0 left-0 cursor-pointer select-none leading-tight !bg-transparent !border-0 !p-0 !shadow-none !rounded-none transition-opacity hover:brightness-125 focus:outline-none"
                    style={{ opacity: 0 }}
                  >
                    <div
                      className="font-mono text-[17px] font-bold tracking-tight drop-shadow-[0_1px_6px_rgba(0,0,0,0.65)]"
                      style={{ color: c.title }}
                    >
                      {spec.fdi}
                    </div>
                    {spec.subtitle && (
                      <div
                        className="text-[11px] font-semibold whitespace-nowrap drop-shadow-[0_1px_4px_rgba(0,0,0,0.65)]"
                        style={{ color: c.sub }}
                      >
                        {spec.subtitle}
                      </div>
                    )}
                  </button>
                )
              })}
            </div>
          </>
        )}

        {/* 鼠标悬停实时浮标 */}
        {hoveredTooth && (
          <div
            className={`pointer-events-none absolute z-30 -translate-x-1/2 -translate-y-full rounded-xl px-3 py-1.5 text-[12px] shadow-lg backdrop-blur-md border whitespace-nowrap ${
              isDark
                ? 'bg-slate-950/92 text-slate-100 border-teal-400/40'
                : 'bg-white/95 text-slate-900 border-slate-300'
            }`}
            style={{
              left: Math.min(Math.max(hoveredTooth.x, 90), 540),
              top: Math.max(hoveredTooth.y - 12, 46),
            }}
          >
            <div className="flex items-center gap-2 font-bold">
              <span className="font-mono text-teal-400">#{hoveredTooth.tooth.fdi}</span>
              <span>{localizeToothName(hoveredTooth.tooth.fdi, hoveredTooth.tooth.name_zh, locale)}</span>
            </div>
            <div className={`text-[11px] mt-0.5 ${isDark ? 'text-slate-300' : 'text-slate-600'}`}>
              {getToothConditionMeta(hoveredTooth.tooth.condition, locale).label}
              {hoveredTooth.tooth.has_conflict ? bi(' · 冲突已隔离', ' · Conflict Isolated') : ''}
              {hoveredTooth.tooth.has_patient_reported ? bi(' · 含患者自述', ' · Patient Reported') : ''}
            </div>
          </div>
        )}

      </div>
        {/* 工具栏独立于画布，窄屏可换行 */}
        <div className="twin-bar absolute bottom-2.5 left-1/2 z-20 -translate-x-1/2 max-w-[98%]">
          <div
            className={`inline-flex flex-nowrap items-center justify-center gap-0.5 sm:gap-1 rounded-2xl p-1 backdrop-blur-xl border shadow-lg ${
              isDark
                ? 'bg-slate-900/88 border-slate-700/80 text-slate-200'
                : 'bg-white/92 border-slate-200/90 text-slate-700'
            }`}
          >
            {(
              [
                ['FULL', bi('全口视角', 'Full Arch'), RotateCcw],
                ['OPEN_JAW', bi('上下颌展开', 'Open Jaw'), Layers],
                ['XRAY', bi('X光透视', 'X-Ray View'), ScanLine],
                ['ANOMALIES', bi('仅看异常牙位', 'Anomalies Only'), Eye],
              ] as const
            ).map(([key, label, Icon]) => {
              const active = preset === key
              return (
                <button
                  key={key}
                  type="button"
                  aria-pressed={active}
                  onClick={() => (key === 'FULL' || active ? resetCamera() : setPreset(key))}
                  className={`dental-3d-btn inline-flex items-center gap-1.5 rounded-xl px-2.5 py-1.5 text-[11.5px] font-semibold !border-0 transition-all cursor-pointer whitespace-nowrap ${
                    active
                      ? '!bg-[#0D9488] !text-white shadow-sm'
                      : isDark
                        ? '!bg-transparent !text-slate-300 hover:!bg-slate-800 hover:!text-white'
                        : '!bg-transparent !text-slate-700 hover:!bg-slate-100 hover:!text-slate-950'
                  }`}
                >
                  <Icon className="h-3.5 w-3.5 shrink-0" />
                  <span>{label}</span>
                </button>
              )
            })}
          </div>
        </div>

      {/* 32 颗 FDI 牙位精准矩阵快选条 */}
      {showQuickMatrix && (
        <div
          className={`rounded-2xl border p-3 space-y-2 ${
            isDark ? 'border-slate-800 bg-slate-900/60' : 'border-slate-200 bg-white'
          }`}
          aria-label={bi('32颗FDI牙位快选矩阵', '32-Tooth FDI Quick Selector Matrix')}
        >
          {(
            [
              [bi('上颌 (18–28)', 'Upper (18–28)'), UPPER_ARCH_FDI_ORDER],
              [bi('下颌 (48–38)', 'Lower (48–38)'), LOWER_ARCH_FDI_ORDER],
            ] as const
          ).map(([rowLabel, order]) => (
            <div key={rowLabel} className="flex items-center gap-2">
              <span
                className={`w-[86px] shrink-0 text-[11px] font-semibold ${
                  isDark ? 'text-slate-400' : 'text-slate-500'
                }`}
              >
                {rowLabel}
              </span>
              <div className="grid flex-1 grid-cols-8 sm:grid-cols-16 gap-1">
                {order.map((fdi) => {
                  const t = teethMap.get(fdi)
                  const selected = selectedFdi === fdi
                  const isMissing = t?.is_missing || t?.condition === 'MISSING'
                  const hasConflict = Boolean(t?.has_conflict)
                  const hasReported = Boolean(t?.has_patient_reported)
                  const abnormal = t ? hasSpecialState(t) : false
                  const condMeta = getToothConditionMeta(t?.condition ?? 'HEALTHY', locale)
                  return (
                    <button
                      key={fdi}
                      type="button"
                      onClick={() => onSelectTooth(fdi)}
                      title={`#${fdi} ${localizeToothName(fdi, t?.name_zh, locale)} · ${condMeta.label}`}
                      aria-pressed={selected}
                      className={`dental-3d-btn relative flex flex-col items-center justify-center rounded-lg py-1 px-0.5 text-[11px] font-mono font-bold transition-all cursor-pointer border ${
                        selected
                          ? '!bg-[#0D9488] !text-white !border-[#2dd4bf] scale-105 shadow-sm z-10'
                          : isMissing
                            ? isDark
                              ? '!border-dashed !border-sky-500/70 !bg-slate-950/75 !text-sky-300 hover:!border-teal-400'
                              : '!border-dashed !border-sky-400 !bg-sky-50/70 !text-sky-700 hover:!border-teal-500'
                            : hasConflict
                              ? isDark
                                ? '!border-rose-500/70 !bg-rose-950/50 !text-rose-300'
                                : '!border-rose-400 !bg-rose-50 !text-rose-700'
                              : abnormal
                                ? isDark
                                  ? '!border-teal-500/50 !bg-teal-950/45 !text-teal-200'
                                  : '!border-teal-300 !bg-teal-50 !text-teal-800'
                                : isDark
                                  ? '!border-slate-800 !bg-slate-900/90 !text-slate-400 hover:!border-slate-600'
                                  : '!border-slate-200 !bg-slate-50 !text-slate-700 hover:!border-teal-400'
                      }`}
                    >
                      <span>{fdi}</span>
                      <span className="text-[9px] font-sans font-medium leading-tight opacity-85">
                        {isMissing ? bi('缺牙', 'Miss') : condMeta.shortLabel}
                      </span>
                      {(hasConflict || hasReported) && !selected && (
                        <span
                          className={`absolute -top-0.5 -right-0.5 h-2 w-2 rounded-full ${
                            hasConflict ? 'bg-rose-500' : 'bg-amber-400'
                          }`}
                        />
                      )}
                    </button>
                  )
                })}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
