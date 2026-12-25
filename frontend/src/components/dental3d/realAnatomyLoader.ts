import * as THREE from 'three'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'
import { MeshoptDecoder } from 'three/examples/jsm/libs/meshopt_decoder.module.js'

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
