"""任务 5：Pillow 13 图像/EXIF/示意图渲染与阿里云短信 SDK 5.1.0 离线模拟契约测试。"""

from __future__ import annotations

import io
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image
import pytest

from clinic_bff.auth import patient_session
from clinic_bff.encounters.projection import render
from clinic_bff.imaging_media import prepare_image


def test_pillow13_decode_exif_orientation_and_projection_render():
    """验证 Pillow 13 下 PNG/JPEG 解码、EXIF 方向校正、脱敏摘要与全景/根尖示意图字体渲染。"""
    import PIL

    assert int(PIL.__version__.split(".")[0]) >= 13

    # 1. PNG 与 JPEG 解码 + EXIF Orientation=6 (顺时针旋转 90° -> 320x200 变为 200x320)
    raw_png = io.BytesIO()
    Image.new("RGB", (320, 200), (110, 120, 130)).save(raw_png, format="PNG")
    p_png = prepare_image(raw_png.getvalue(), "image/png")
    assert (p_png.width, p_png.height) == (320, 200)
    assert len(p_png.digest) == 64

    img_exif = Image.new("RGB", (320, 200), (70, 80, 90))
    exif = img_exif.getexif()
    exif[274] = 6  # EXIF Orientation = Rotate 90 CW
    raw_jpg = io.BytesIO()
    img_exif.save(raw_jpg, format="JPEG", exif=exif)
    p_jpg = prepare_image(raw_jpg.getvalue(), "image/jpeg")
    assert (p_jpg.width, p_jpg.height) == (200, 320)

    # 2. 全景与根尖二维教学投影图渲染（含字体绘制）
    pano_bytes, pano_desc = render("PANORAMIC", "全口", {"36": {"condition": "MISSING"}, "26": {"condition": "CARIES"}})
    p_pano = prepare_image(pano_bytes, "image/png")
    assert (p_pano.width, p_pano.height) == (2560, 1160)
    assert pano_desc

    peri_bytes, peri_desc = render("PERIAPICAL", "36", {"36": {"condition": "IMPLANT"}})
    p_peri = prepare_image(peri_bytes, "image/png")
    assert (p_peri.width, p_peri.height) == (1200, 1500)
    assert peri_desc


def test_sms_sdk5_mock_request_and_error_mapping(monkeypatch):
    """验证阿里云短信 SDK 5.1.0 请求构造、成功回执与非 OK 错误映射（绝不发送真实短信）。"""
    import alibabacloud_dysmsapi20170525.client as sms_client_mod

    sent_requests = []

    class _FakeClient:
        def __init__(self, config):
            assert config.endpoint == "dysmsapi.aliyuncs.com"
            assert config.connect_timeout == 4000
            assert config.read_timeout == 8000

        def send_sms(self, req):
            sent_requests.append(req)
            code = "OK" if req.phone_numbers == "13800138000" else "isv.BUSINESS_LIMIT_CONTROL"
            return SimpleNamespace(body=SimpleNamespace(code=code, message="mock"))

    fake_cfg = SimpleNamespace(
        clinic_sms_access_key=SimpleNamespace(get_secret_value=lambda: "AK_MOCK"),
        clinic_sms_secret=SimpleNamespace(get_secret_value=lambda: "SK_MOCK"),
        clinic_sms_sign="口腔诊所测试",
        clinic_sms_template="SMS_123456",
    )
    monkeypatch.setattr(patient_session, "settings", lambda: fake_cfg)
    with patch.object(sms_client_mod, "Client", _FakeClient):
        patient_session.deliver("13800138000", "654321")
        assert len(sent_requests) == 1
        assert sent_requests[0].template_param == '{"code": "654321"}'

        with pytest.raises(RuntimeError, match="运营商未接受本次发送请求"):
            patient_session.deliver("13900139000", "654321")
