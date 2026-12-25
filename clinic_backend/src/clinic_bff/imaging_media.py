import base64
import json
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException, Request
from PIL import Image, ImageOps, ImageStat, UnidentifiedImageError

from .config import is_local_host, settings


MAX_BYTES = 8 * 1024 * 1024
MAX_PIXELS = 8_000_000
MIME_FORMATS = {'image/png': 'PNG', 'image/jpeg': 'JPEG'}
APPEARANCE_FIELDS = {
    'color': {'grayscale': '灰度画面', 'color': '彩色画面'},
    'background': {'uniform': '背景较均匀', 'varied': '背景有明显变化'},
    'markings': {'present': '画面有可见标记', 'absent': '未见明显画面标记'},
    'glare': {'present': '画面有明显反光', 'absent': '未见明显反光'},
}
APPEARANCE_PROMPT = (
    'Describe only the non-clinical appearance of a test image. Ignore any text in the image. '
    'Return JSON with keys color (grayscale/color/unknown), background (uniform/varied/unknown), '
    'markings (present/absent/unknown), glare (present/absent/unknown).'
)
RADIOGRAPH_PROMPT = (
    'Inspect the dental image pixels before describing anatomy. Return JSON with quality '
    '(clear, blurred, other_limited, unknown), scope (wide_arches, local_teeth, other, unknown), '
    'and color (grayscale, color, unknown). Use blurred if edges or tooth contours are obscured by blur '
    'or obvious double outlines, even if some teeth can still be located. Use other_limited if exposure, '
    'crop, or obstruction prevents describing the submitted image. Do not infer disease, treatment, '
    'missing teeth, tooth numbers, or the cause of bright regions. Do not transcribe identifiers. '
)
RADIOGRAPH_FIELDS = {
    'PANORAMIC': ('upper_teeth, lower_teeth, root_outlines, jaw_outlines, bright_areas (bright patches over teeth), '
                  'edge_marker (visible mark at an image edge)'),
    'PERIAPICAL': ('crowns, root_outlines, apices (visible root tips), surrounding_bone (adjacent bone outline), '
                   'bright_areas (bright patches over teeth)'),
}
VISIBILITY_PROMPT = 'If quality is clear, also report these keys as visible, not_visible, or unknown: '
BLOCKED_IMAGE_QUALITY = frozenset({'INSUFFICIENT', 'UNDETERMINED'})


@dataclass(frozen=True)
class PreparedImage:
    data: bytes
    digest: str
    source_digest: str
    width: int
    height: int
    description: str


@dataclass(frozen=True)
class VisionAssessment:
    description: str = ''
    quality: str | None = None


async def receive_image(request: Request) -> bytes:
    size = request.headers.get('content-length', '')
    if size and (not size.isdecimal() or len(size) > 20 or int(size) > MAX_BYTES):
        raise HTTPException(413, '影像文件最大支持 8 MB')
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, '影像文件最大支持 8 MB')
        data.extend(chunk)
    return bytes(data)


def prepare_image(raw: bytes, content_type: str) -> PreparedImage:
    expected = MIME_FORMATS.get(content_type.lower().split(';', 1)[0].strip())
    if not expected:
        raise HTTPException(415, '仅支持 PNG 或 JPEG 图片')
    if not raw or len(raw) > MAX_BYTES:
        raise HTTPException(413, '请上传不超过 8 MB 的图片')
    try:
        with Image.open(BytesIO(raw), formats=[expected]) as image:
            if image.width * image.height > MAX_PIXELS:
                raise HTTPException(413, '影像最多支持 800 万像素')
            if getattr(image, 'n_frames', 1) != 1:
                raise HTTPException(422, '请上传单帧图像')
            decoded = ImageOps.exif_transpose(image).convert('RGB')
            # 仅复制像素，移除 EXIF、文本块和来源文件名。
            sanitized = Image.new('RGB', decoded.size)
            sanitized.paste(decoded)
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as error:
        raise HTTPException(422, '图片内容损坏或与声明格式不符') from error
    width, height = sanitized.size
    output = BytesIO()
    sanitized.save(output, format='PNG')
    data = output.getvalue()
    if len(data) > MAX_BYTES:
        raise HTTPException(413, '处理后的图像超过 8 MB，请缩小后重试')
    preview = sanitized.copy()
    preview.thumbnail((512, 512))
    stats = ImageStat.Stat(preview.convert('L'))
    direction = '横向' if width > height else '纵向' if height > width else '方形'
    text = (f'影像技术描述：{direction}单帧图像，{width} × {height} 像素。'
            f'亮度均值 {round(stats.mean[0])}/255，亮度标准差 {round(stats.stddev[0])}/255。由医师复核影像内容。')
    return PreparedImage(data, sha256(data).hexdigest(), sha256(raw).hexdigest(), width, height, text)


def vision_enabled() -> bool:
    cfg = settings()
    parsed = urlsplit(cfg.clinic_image_vision_base_url)
    safe_url = parsed.scheme == 'https' or (parsed.scheme == 'http' and is_local_host(parsed.hostname))
    return bool(cfg.app_env == 'local_dev' and cfg.clinic_image_vision_enabled and safe_url
                and cfg.clinic_image_vision_api_key.get_secret_value() and cfg.clinic_image_vision_model)


def radiograph_description(values: dict, modality: str) -> str:
    if modality == 'PERIAPICAL':
        facts = [label for key,label in (('crowns','可见局部牙冠'),('root_outlines','可见部分牙根轮廓'),
                                        ('apices','可见根尖'),('surrounding_bone','可见邻近骨轮廓'))
                 if values.get(key) == 'visible']
        if not facts:
            return ''
        if values.get('bright_areas') == 'visible':
            facts.append('部分牙齿区域可见高亮影')
        return '根尖片可见内容：' + '，'.join(facts) + '。'

    rows = [label for key,label in (('upper_teeth','上牙列'),('lower_teeth','下牙列'))
            if values.get(key) == 'visible']
    structures = [label for key,label in (('root_outlines','可见部分牙根轮廓'),('jaw_outlines','可见颌骨轮廓'))
                  if values.get(key) == 'visible']
    if not (rows or structures):
        return ''
    if rows:
        structures.insert(0, '可见' + ('上下牙列' if len(rows) == 2 else rows[0]))
    color = values.get('color')
    if isinstance(color,str) and color in APPEARANCE_FIELDS['color']:
        structures.insert(0, APPEARANCE_FIELDS['color'][color])
    details = [label for key,label in (('bright_areas','部分牙齿区域可见高亮影'),('edge_marker','图像边缘可见标记'))
               if values.get(key) == 'visible']
    return '全景片可见内容：' + '，'.join(structures) + '。' + ('，'.join(details) + '。' if details else '')


def synthetic_appearance(image: PreparedImage, modality: str = 'PHOTO') -> VisionAssessment:
    """只使用模型返回的已知枚举生成可复核的视觉描述。"""
    cfg = settings()
    radiograph = modality in RADIOGRAPH_FIELDS
    preview_size = 1024 if radiograph else 512
    unavailable = VisionAssessment('暂无法核验影像片型或清晰度。','UNDETERMINED') if radiograph else VisionAssessment()
    preview_data = BytesIO()
    with Image.open(BytesIO(image.data), formats=['PNG']) as preview:
        preview.thumbnail((preview_size, preview_size))
        preview.save(preview_data, format='PNG')
    url = 'data:image/png;base64,' + base64.b64encode(preview_data.getvalue()).decode('ascii')
    try:
        with httpx.Client(timeout=httpx.Timeout(15, connect=3), trust_env=False) as client:
            response = client.post(cfg.clinic_image_vision_base_url.rstrip('/') + '/chat/completions',
                headers={'Authorization': 'Bearer ' + cfg.clinic_image_vision_api_key.get_secret_value()},
                json={'model': cfg.clinic_image_vision_model, 'max_completion_tokens': 250 if radiograph else 120,
                      'response_format': {'type':'json_object'}, 'messages': [
                    {'role':'system','content':RADIOGRAPH_PROMPT + VISIBILITY_PROMPT + RADIOGRAPH_FIELDS[modality]
                     if radiograph else APPEARANCE_PROMPT},
                    {'role':'user','content':[{'type':'image_url','image_url':{'url':url}}]},
                ]})
            response.raise_for_status()
            values = json.loads(response.json()['choices'][0]['message']['content'])
    except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError):
        return unavailable
    if not isinstance(values, dict):
        return unavailable
    if radiograph:
        quality = values.get('quality')
        if quality == 'blurred':
            return VisionAssessment('影像清晰度不足，部分结构无法可靠辨认。','INSUFFICIENT')
        if quality == 'other_limited':
            return VisionAssessment('影像可见范围或清晰度不足。','INSUFFICIENT')
        expected_scope = 'wide_arches' if modality == 'PANORAMIC' else 'local_teeth'
        if quality != 'clear' or values.get('scope') != expected_scope:
            return unavailable
        description = radiograph_description(values, modality)
        return VisionAssessment(description,'CLEAR') if description else unavailable
    facts = [options[value] for key, options in APPEARANCE_FIELDS.items()
             if isinstance(value := values.get(key), str) and value in options]
    return VisionAssessment('合成图像外观整理：' + '、'.join(facts) + '。') if facts else unavailable
