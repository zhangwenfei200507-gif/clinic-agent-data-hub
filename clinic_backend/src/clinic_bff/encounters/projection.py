"""基于仓库三维牙列的二维教学投影。模拟纹理和标记均不具备诊断含义。"""
from functools import lru_cache
from io import BytesIO
from pathlib import Path
import re
import zlib

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

UPPER = '18 17 16 15 14 13 12 11 21 22 23 24 25 26 27 28'.split()
LOWER = '48 47 46 45 44 43 42 41 31 32 33 34 35 36 37 38'.split()
TYPES = {'MISSING':'缺牙', 'IMPLANT':'种植体', 'CROWN':'修复冠', 'CARIES':'龋坏',
         'FILLING':'充填', 'IMPACTED':'阻生', 'ROOT_CANAL':'根管治疗', 'PERIO':'牙周标记'}
SIZES = {'PANORAMIC':(2560,1160), 'PERIAPICAL':(1200,1500)}
MINT = (97, 242, 212)


def targets(region):
    return list(dict.fromkeys(re.findall(r'(?<![#0-9])([1-4][1-8])(?![0-9])',region)))


def layout(modality, region):
    """各牙独立配准到目标画布，坐标为中心、宽、高。"""
    positions = {}
    if modality == 'PERIAPICAL':
        ids = targets(region)
        if len(ids)!=1:
            raise ValueError('根尖片请指定一颗目标牙，例如 36。多个区域请分开开单。')
        arch = UPPER if ids[0] in UPPER else LOWER
        start = max(0,min(13,arch.index(ids[0])-1))
        for i,fdi in enumerate(arch[start:start+3]):
            w = [288,268,301,314,314,362,355,340][int(fdi[1])-1]
            h = [986,928,1094,934,932,905,870,826][int(fdi[1])-1]
            positions[fdi]=(236+i*364,750,w,h)
    elif modality == 'PANORAMIC':
        for arch in (UPPER,LOWER):
            top = arch is UPPER
            widths = [121,96,111,104,102,149,142,123] if top else [82,85,97,104,108,165,157,138]
            heights = [314,289,350,298,282,269,253,230] if top else [269,281,328,300,295,279,265,241]
            for index,fdi in enumerate(arch):
                n = int(fdi[1])-1
                offset = sum(widths[:n])+widths[n]/2+6*n+4
                x = 1280+round(offset)*(1 if index>=8 else -1)
                bite = 603-round(124*(offset/1000)**2)
                h = heights[n]
                positions[fdi]=(x,bite+(-1 if top else 1)*(h//2+12),widths[n],h)
    else:
        raise ValueError('二维牙位模拟仅支持全景片或根尖片')
    return positions


@lru_cache(maxsize=1)
def atlas():
    data=zlib.decompress(Path(__file__).with_name('teeth.bin').read_bytes())
    arrays=np.frombuffer(data,dtype='uint8').reshape(32,456,240)
    return dict(zip(sorted(UPPER+LOWER),arrays))


def smooth(x):
    return np.clip(x,0,1)


@lru_cache(maxsize=2)
def background(kind,upper):
    width,height=SIZES[kind]
    rng=np.random.default_rng(364718)
    x=np.linspace(-1,1,width,dtype='float32')[None,:]
    y=np.linspace(0,1,height,dtype='float32')[:,None]
    # 多尺度明暗层模拟颌骨外轮廓及骨小梁纹理，刻意不提供毫米标尺和曝光参数。
    def bell(v,s):
        return np.exp(-((v/s)**2))
    if kind=='PANORAMIC':
        a=np.abs(x)
        v=y+.176*x*x
        jaw_edge=.938-.115*x*x-.91*smooth((a-.75)*4)**2
        lower=smooth((v-.615)*14)*smooth((jaw_edge-y)*60)
        upper_bone=smooth((.420-v)*13)*smooth((.94-a)*12)
        process=bell(a-.876,.067)*smooth((y-.10)*8)*smooth((.62-y)*10)
        bone=smooth(lower+upper_bone+process)
        light=13+66*bone+16*bell(v-.53,.29)
        light+=31*bell(y-jaw_edge,.012)+11*bell(y-jaw_edge,.031)
        light+=8*bell(v-.408,.024)+8*bell(v-.634,.024)
        light-=40*bell(a-.449,.233)*bell(v-.155,.121)
        light+=18*bell(v-.245+.68*(a-.5)**2,.010)*bell(a-.48,.28)
        light+=19*bell(y-.173+.40*(a-.61),.017)*bell(a-.684,.178)
        light-=27*bell(a-.096,.063)*bell(y-.148,.131)
        light+=18*bell(x,.009)*bell(y-.16,.15)
        light-=18*bell(v-.858+.135*a,.023)*smooth((a-.23)*10)*smooth((.9-a)*12)
        light+=18*process+14*bell(a-.909,.019)*bell(y-.424,.26)
        mask=smooth((1-a)*12)*smooth((1-y)*19)*smooth(y*12)
    else:
        v=y if upper else 1-y
        bone=smooth((.55-v)*7)
        light=19+79*bone+8*bell(v-.478,.05)
        mask=.95-.19*x*x
    grain=np.zeros((height,width),dtype='float32')
    for size,level in [(110,6),(38,5),(14,6),(6,5),(3,4),(1,4)]:
        z=rng.standard_normal((height//size,width//size),dtype='float32')
        grain+=np.asarray(Image.fromarray(z).resize((width,height),Image.Resampling.BICUBIC))*level
    return ((light+grain*(.28+.73*bone))*mask).astype('float32')


@lru_cache(maxsize=72)
def tooth(fdi,w,h,condition):
    # 网格的实际射线厚度提供牙冠、根分叉和根尖轮廓，边缘增强用于小屏阅读。
    z=atlas()[fdi].astype('float32')/255
    density=Image.fromarray(z)
    z=np.asarray(density.resize((w,h),Image.Resampling.BICUBIC)).clip(0,1)
    mask=Image.fromarray((smooth(z*22)*255).astype('uint8'))
    rim=np.array(mask.filter(ImageFilter.GaussianBlur(max(2,w*.044))),dtype='float32')/255
    inside=smooth(z*23)
    t=np.linspace(0,1,h,dtype='float32')[:,None]
    v=1-t if fdi in UPPER else t
    u=np.linspace(-1,1,w,dtype='float32')[None,:]
    crown=smooth((.50-v)*4.1)
    border=inside*(1-rim)
    diff=(z**.58)*(89+72*crown)+border*(80+67*crown)-38*rim*(1-inside)
    # 沿网格投影中的每束牙根估计中央透亮带，不使用固定数量的直线。
    x=np.arange(w,dtype='float32')[None,:]
    left=np.maximum.accumulate(np.where(z<.04,x,0),axis=1)
    right=np.minimum.accumulate(np.where(z<.04,x,w)[:,::-1],axis=1)[:,::-1]
    central=(x-.5*(left+right))/(1+right-left)
    core=np.exp(-(central/(.064+.126*smooth((.52-v)*4)))**2)*inside
    core=core*smooth((v-.135)*8)*smooth((1-v)*4)
    canal=np.asarray(Image.fromarray((core*255).astype("uint8")).filter(ImageFilter.GaussianBlur(max(w*.016,1))),dtype="float32")/255
    diff-=canal*(25+18*crown)
    diff-=18*smooth((z-.67)*3)*smooth((v-.12)*7)
    diff+=23*inside*crown*smooth((.79-z)*3)
    if condition=='CROWN':
        diff+=120*crown*inside
    if condition=='FILLING':
        diff+=135*inside*smooth((.17-v+.03*np.cos(9*u))*48)*smooth((.50-np.abs(u))*14)
    if condition=='CARIES':
        diff-=68*inside*np.exp(-((u-.63)/.24)**2-((v-.22)/.084)**2)
    if condition=='IMPLANT':
        screw=smooth((.32-.18*v+.041*np.cos(v*151)-np.abs(u))*70)*smooth((.987-v)*34)
        diff=np.where(v<.32,inside*174,screw*183)
    if condition=='ROOT_CANAL':
        diff+=168*canal
    if condition=='IMPACTED':
        angle=(26 if fdi[0] in '13' else -26)
        diff=np.array(Image.fromarray(diff).rotate(angle,resample=Image.Resampling.BICUBIC))
    return diff


@lru_cache(maxsize=12)
def font(size):
    for name in ('C:/Windows/Fonts/msyhbd.ttc','/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc'):
        if Path(name).is_file():
            return ImageFont.truetype(name,size=size)
    return ImageFont.load_default(size=size)


def render(modality,region,findings):
    positions=layout(modality,region)
    w,h=SIZES[modality]
    upper=next(iter(positions)) in UPPER
    field=background(modality,upper).copy()
    focus=set(targets(region))
    marked={k:v['condition'] for k,v in findings.items() if k in positions and v.get('condition') in TYPES}
    for fdi,(x,y,tw,th) in positions.items():
        code=marked.get(fdi,'')
        if code=='MISSING':
            continue
        left,top=x-tw//2,y-th//2
        field[top:top+th,left:left+tw]+=tooth(fdi,tw,th,code)
    layer=Image.fromarray(np.clip(field,0,255).astype('uint8')).filter(ImageFilter.GaussianBlur(1.25))
    lut=[int(i*.95) for i in range(256)]
    img=Image.merge('RGB',(layer.point(lut),layer,layer.point([min(255,int(i*1.035)) for i in range(256)])))
    d=ImageDraw.Draw(img)
    local=modality=='PERIAPICAL'
    cyan=MINT
    ink=(211,225,235)
    cn=Path('C:/Windows/Fonts/msyhbd.ttc').exists() or Path('/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc').exists()
    for fdi,(x,y,tw,th) in positions.items():
        active=fdi in focus or fdi in marked
        row=(116 if fdi in UPPER else h-111) if not local else (125 if upper else h-121)
        if active:
            d.rounded_rectangle((x-37,row-28,x+37,row+28),radius=15,fill=cyan)
            sign=1 if row<h/2 else -1
            end=y-sign*(th//2+14)
            d.line((x,row+sign*32,x,end),fill=(88,185,173),width=2)
            d.ellipse((x-5,end-5,x+5,end+5),fill=cyan)
        d.text((x,row),fdi,font=font(34 if active else 31),anchor='mm',fill=(7,40,43) if active else ink)
        if fdi in marked:
            code=marked[fdi]
            label=TYPES[code] if cn else '•'
            d.text((x,row+(-51 if row<h/2 else 51)),label,anchor='mm',font=font(25),fill=cyan)
    for x,txt in [(64,'R'),(w-64,'L')]:
        d.text((x,h//2),txt,fill=ink,font=font(46),anchor='mm')
    caption='二维口腔影像投影' if cn else 'DENTAL PROJECTION'
    d.text((w//2, h-27 if not local or upper else 31),caption,anchor='mm',font=font(27),fill=(157,192,203))
    label='根尖局部' if local else '全景'
    info='、'.join(f'{fdi}号牙{TYPES[code]}' for fdi,code in marked.items())
    desc=f'二维{label}模拟示意图。'
    if focus:
        desc+='关注牙位 '+'、'.join(sorted(focus.intersection(positions)))+'。'
    desc+=('档案标记：'+info+'。' if info else '未提供明确的牙位状态标记。')
    desc+='其余轮廓为参考模型，不能据此判断病变。'
    buf=BytesIO()
    img.save(buf,format='PNG',compress_level=3)
    return buf.getvalue(),desc


def legacy_preview(kind,region,description):
    """限定为旧版生成器的已存档标签，不把检查目的作为结论，也不改写原文件。"""
    normalized=description.partition('清晰可见：')[2].split('；余留')[0]
    labels={'缺牙':'MISSING','种植体修复':'IMPLANT','牙冠修复':'CROWN','龋坏':'CARIES',
            '补牙充填':'FILLING','阻生智齿':'IMPACTED','根管治疗':'ROOT_CANAL','牙周炎症':'PERIO'}
    matches=re.findall(r'(?:^|；)([1-4][1-8])号牙('+'|'.join(labels)+')',normalized)
    if kind=='PERIAPICAL' and len(targets(region))!=1:
        kind='PANORAMIC'
    return render(kind,region,{fdi:{'condition':labels[text]} for fdi,text in matches})[0]

