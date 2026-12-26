import hmac
import json
import secrets

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .patient_session import same_origin, local_patient_demo
from ..config import settings
from ..config import cache
from ..hub_client import hub_pool
from ..mcp_transport import (
    ExpectedReply,
    McpInputRequired,
    McpReplyError,
    McpRpcError,
    build_mcp_request,
    consume_sse_reply,
    decode_reply,
)

router=APIRouter(prefix="/api/doctor")
COOKIE="clinic_staff_session"
CSRF="clinic_staff_csrf"
CLINIC_ROLES = frozenset({"DOCTOR", "IMAGING", "NURSE"})


def session_key(token):
    return "clinic_app:staff_bridge:"+token


def bridge_state(request):
    token=request.cookies.get(COOKIE,"")
    raw=cache().get(session_key(token)) if token else None
    if not raw:
        raise HTTPException(401,"请先使用员工工号登录")
    state=json.loads(raw)
    if request.method not in ("GET","HEAD"):
        same_origin(request)
        if not all(hmac.compare_digest(state["csrf"],x) for x in
                   (request.headers.get("X-CSRF-Token",""),request.cookies.get(CSRF,""))):
            raise HTTPException(403,"请刷新登录页")
    return state


def _staff_client(state: dict, headers: dict[str, str]) -> httpx.Client:
    """复用 HubPool TCP/TLS 长连接，同时按请求构造独立 httpx.Client 隔离员工会话 Cookie 与 CSRF 头。"""
    cfg = settings()
    return httpx.Client(
        base_url=cfg.clinic_hub_url,
        cookies=state.get("cookies", {}),
        trust_env=False,
        transport=hub_pool(cfg.clinic_hub_url, cfg.clinic_hub_ca_file).borrow(),
        headers=headers,
        timeout=httpx.Timeout(95, connect=4),
    )


def staff_call(state,method,path,body=None):
    try:
        with _staff_client(state, {"X-CSRF-Token": state.get("hub_csrf", "")}) as client:
            res=client.request(method,path,json=body)
            if not res.is_success:
                try:
                    detail=res.json().get("detail",{})
                except ValueError:
                    detail={}
                raise HTTPException(res.status_code,detail.get("message","员工操作未获批准") if isinstance(detail,dict) else "员工操作未获批准")
            return res.json(),dict(client.cookies)
    except httpx.HTTPError:
        raise HTTPException(503,"中台员工服务暂不可用")


def _staff_mcp_post(state: dict, *, method: str, target_name: str, params: dict) -> dict:
    request_id, trace_id, hdrs, payload = build_mcp_request(
        method=method,
        params=params,
        target_name=target_name,
        client_name="clinic-staff-bff",
        client_version="0.2.0",
        extra_headers={"X-CSRF-Token": state.get("hub_csrf", "")},
    )
    expected = ExpectedReply(
        request_id=request_id,
        method=method,
        target=target_name,
        trace_id=trace_id,
        require_project_trace=(method == "tools/call"),
        allowed_uris=frozenset({target_name}) if method == "resources/read" else None,
    )
    try:
        with _staff_client(state, hdrs) as client:
            res = client.post("/mcp", json=payload)
            if not res.is_success:
                try:
                    body = res.json()
                    detail = body.get("detail") or body.get("error") or {}
                except ValueError:
                    detail = {}
                msg = detail.get("message", "员工 MCP 操作未获批准") if isinstance(detail, dict) else "员工 MCP 操作未获批准"
                raise HTTPException(res.status_code, msg)
            content_type = (res.headers.get("content-type") or "").lower()
            if "text/event-stream" in content_type:
                decoded = None
                for kind, item in consume_sse_reply(res.iter_lines(), expected):
                    if kind == "result":
                        decoded = item
                if decoded is None:
                    raise McpReplyError("中台员工 MCP 流式响应缺失终帧")
                return decoded
            return decode_reply(res.json(), expected)
    except HTTPException:
        raise
    except McpRpcError as exc:
        if exc.rpc_code == -32003:
            raise HTTPException(403, exc.rpc_message) from None
        if exc.rpc_code == -32002 or (exc.rpc_code == -32602 and "未找到" in exc.rpc_message):
            raise HTTPException(404, exc.rpc_message) from None
        if exc.rpc_code == -32602:
            raise HTTPException(400, exc.rpc_message) from None
        raise HTTPException(409, exc.rpc_message) from None
    except (McpReplyError, McpInputRequired, ValueError):
        raise HTTPException(503, "中台 MCP 响应格式或绑定校验异常") from None
    except httpx.HTTPError:
        raise HTTPException(503, "中台员工 MCP 服务暂不可用") from None


def staff_mcp_tool(state: dict, tool_name: str, arguments: dict) -> dict:
    """使用当前已认证员工会话 Cookie 通过标准 MCP POST /mcp 调用工具，返回 data 负载。"""
    decoded = _staff_mcp_post(
        state,
        method="tools/call",
        target_name=tool_name,
        params={"name": tool_name, "arguments": arguments},
    )
    envelope = decoded.get("structuredContent") or {}
    if decoded.get("isError") or envelope.get("status") not in ("success", "blocked"):
        msg = (envelope.get("data") or {}).get("message") if isinstance(envelope.get("data"), dict) else None
        status_code = 403 if envelope.get("status") == "denied" else 409
        raise HTTPException(status_code, msg or "员工操作未获中台批准")
    return envelope.get("data") if isinstance(envelope.get("data"), dict) else envelope


def staff_mcp_resource(state: dict, uri: str) -> dict:
    """使用当前已认证员工会话 Cookie 通过标准 MCP POST /mcp 读取资源模板并解析 JSON。"""
    decoded = _staff_mcp_post(
        state,
        method="resources/read",
        target_name=uri,
        params={"uri": uri},
    )
    contents = decoded.get("contents") or []
    try:
        return json.loads(contents[0].get("text") or "{}")
    except ValueError as exc:
        raise HTTPException(503, "中台 MCP 资源解析失败") from exc


def needs_mfa(request, staff):
    return False


def actor(request,roles):
    state=bridge_state(request)
    body,_=staff_call(state,"GET","/auth/staff/session")
    staff=body.get("staff")
    if not staff:
        raise HTTPException(401,"员工登录已过期")
    if (staff["role"] not in roles or staff["tenant_id"]!=settings().clinic_tenant_id
            or staff["current_branch_id"]!=settings().clinic_branch_id):
        raise HTTPException(403,"请核对岗位与所属门店权限")
    return staff


def doctor(request:Request):
    return actor(request,{"DOCTOR"})


def imaging(request: Request):
    return actor(request, {"IMAGING"})


class Credentials(BaseModel):
    employee_no: str=Field(min_length=2,max_length=64)
    password: str=Field(default="",max_length=128)


@router.get("/auth/demo-accounts")
def demo_accounts(request: Request):
    """本地演示允许管理员维护患者领用库存与账单。"""
    scope = 'hub' if local_patient_demo(request) else 'clinic'
    data, _ = staff_call({}, "GET", f"/auth/staff/demo-accounts?scope={scope}&tenant_id={settings().clinic_tenant_id}")
    branch = settings().clinic_branch_id
    items = [
        item for item in (data.get("items") or [])
        if (item.get("role") == "DOCTOR" or (scope == "hub" and item.get("role") == "ADMIN")) and (not item.get("branches") or branch in item.get("branches"))
    ]
    return {"items": sorted(items,key=lambda x:x["role"] != "DOCTOR")}


@router.post("/auth/login")
def login(body:Credentials,request:Request,response:Response):
    same_origin(request)
    payload = {"employee_no": body.employee_no, "tenant_id": settings().clinic_tenant_id}
    if body.password:
        payload["password"] = body.password
    data,cookies=staff_call({},"POST","/auth/staff/login",payload)
    staff=data["staff"]
    roles = CLINIC_ROLES | ({"ADMIN"} if local_patient_demo(request) else set())
    if staff["role"] not in roles or staff["current_branch_id"]!=settings().clinic_branch_id:
        staff_call({"cookies":cookies,"hub_csrf":staff["csrf_token"]},"POST","/auth/staff/logout")
        raise HTTPException(403,"该工号未分配本门店的诊所岗位")
    token,csrf=secrets.token_urlsafe(32),secrets.token_urlsafe(32)
    cache().set(session_key(token),json.dumps(dict(cookies=cookies,csrf=csrf,hub_csrf=staff["csrf_token"])),ex=28800)
    for name,value,path in ((COOKIE,token,"/api"),(CSRF,csrf,"/")):
        response.set_cookie(name,value,path=path,httponly=name==COOKIE,secure=settings().clinic_cookie_secure,
                            samesite="lax",max_age=28800)
    return {"role":staff["role"],"mfa_needed":False,"enrolled":False}


@router.post("/auth/logout")
def logout(request:Request,response:Response):
    state=bridge_state(request)
    try:
        staff_call(state,"POST","/auth/staff/logout")
    finally:
        cache().delete(session_key(request.cookies[COOKIE]))
        response.delete_cookie(COOKIE,path="/api")
        response.delete_cookie(CSRF,path="/")
    return {"message":"已退出员工账号"}


@router.get("/session")
def session(principal=Depends(doctor)):
    return {"display_name":principal["display_name"]}
