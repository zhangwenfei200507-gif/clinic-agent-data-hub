// 由已有解剖模型沿各牙颊舌方向做平行投影。生成的是可视化纹理，不能推算真实组织密度。
import { readFileSync, writeFileSync } from 'node:fs'
import { deflateSync } from 'node:zlib'
import { MeshoptDecoder } from 'three/examples/jsm/libs/meshopt_decoder.module.js'
import { Vector3 } from 'three'

await MeshoptDecoder.ready
const asset = file=>new URL('../public/models/'+file,import.meta.url)
const target = file=>new URL('../../clinic_backend/src/clinic_bff/encounters/'+file,import.meta.url)
const landmarks=JSON.parse(readFileSync(asset('dental_landmarks.json'),'utf8').replace(/^\uFEFF/,''))
const glb=readFileSync(asset('dental_arch_core.glb'))
const end=20+glb.readUInt32LE(12)
const doc=JSON.parse(glb.toString('utf8',20,end))
const buffers=new Map()
function read(i) {
  const a=doc.accessors[i], v=doc.bufferViews[a.bufferView], c=v.extensions.EXT_meshopt_compression
  if(!buffers.has(v)){
    const data=new Uint8Array(c.count*c.byteStride)
    const from=end+8+(c.byteOffset||0)
    MeshoptDecoder.decodeGltfBuffer(data,c.count,c.byteStride,glb.subarray(from,from+c.byteLength),c.mode,c.filter)
    buffers.set(v,new DataView(data.buffer))
  }
  const data=buffers.get(v)
  return Array.from({length:a.count},(_,idx)=>{
    const offset=(a.byteOffset||0)+idx*c.byteStride
    if(a.type==='VEC3')return new Vector3(...[0,2,4].map(j=>data.getInt16(offset+j,true)/32767))
    return a.componentType===5123?data.getUint16(offset,true):data.getUint32(offset,true)
  })
}
const w=240,h=456, layers=[]
for(const fdi of Object.keys(landmarks).sort()){
  const node=doc.nodes.find(n=>n.name==='tooth-'+fdi)
  const mesh=doc.meshes[node.mesh].primitives[0]
  const buccal=new Vector3(...landmarks[fdi].buccal).normalize()
  const up=new Vector3(...landmarks[fdi].axis).multiplyScalar(+fdi<30?-1:1)
  const side=up.clone().cross(buccal).normalize()
  up.copy(buccal).cross(side).normalize()
  const vs=read(mesh.attributes.POSITION).map(v=>[v.dot(side),-v.dot(up),v.dot(buccal)])
  for (let k=0;k<2;k++){
    const col=vs.map(v=>v[k]),lo=Math.min(...col),hi=Math.max(...col)
    for(const v of vs)v[k]=1+(v[k]-lo)*((k?h:w)-3)/(hi-lo)
  }
  const ids=read(mesh.indices), thickness=new Float32Array(w*h)
  // 对每个像素累计射线与三角网格各交点的带符号深度差，保留多根间隙。
  for(let j=0;j<ids.length;j+=3){
    const [a,b,c]=[vs[ids[j]],vs[ids[j+1]],vs[ids[j+2]]]
    const dx=b[0]-a[0],dy=b[1]-a[1],ex=c[0]-a[0],ey=c[1]-a[1],det=dx*ey-dy*ex
    if(Math.abs(det)<1e-8)continue
    const maxX=Math.max(a[0],b[0],c[0]),maxY=Math.max(a[1],b[1],c[1])
    for(let y=Math.ceil(Math.min(a[1],b[1],c[1]));y<=maxY;y++){
      for(let x=Math.ceil(Math.min(a[0],b[0],c[0]));x<=maxX;x++){
        const u=((x-a[0])*ey-(y-a[1])*ex)/det,v=((y-a[1])*dx-(x-a[0])*dy)/det
        if(u>=0 && v>=0 && u+v<=1)thickness[y*w+x]+=Math.sign(det)*(a[2]+u*(b[2]-a[2])+v*(c[2]-a[2]))
      }
    }
  }
  const peak=Array.from(thickness,Math.abs).sort((a,b)=>a-b)[Math.floor(w*h*0.998)]
  if(!peak)throw Error('空投影 '+fdi)
  layers.push(Buffer.from(thickness.map(z=>Math.round(255*Math.min(1,Math.abs(z)/peak)))))
}
if(layers.length!==32)throw Error('模型牙位数异常')
writeFileSync(target('teeth.bin'),deflateSync(Buffer.concat(layers),{level:9}))
// 逐牙投影的许可声明保存在输出目录 ATTRIBUTION.md，重建时不覆盖。
