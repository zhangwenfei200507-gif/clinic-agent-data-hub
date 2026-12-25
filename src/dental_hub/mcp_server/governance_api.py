"""中台路由组合与按当前员工权限进行的一次性全局检索。"""
from .clinical_labels import labels
from fastapi import APIRouter, Header, Query, Response
from .auth_deps import CURRENT_STAFF_PRINCIPAL as CURRENT_STAFF_PRINCIPAL, resolve_verified_context
from . import metrics_router, apps_router, knowledge_router, patients_router, cleaning_router
from .schemas import OperatorRole
from .knowledge_router import _chunk_online_document as _chunk_online_document

router = APIRouter()
for module in (metrics_router,apps_router,knowledge_router,patients_router,cleaning_router):
    router.include_router(module.router)


@router.get("/governance/search")
def search(response:Response,q:str=Query(min_length=2,max_length=100),
           x_operator_id:str|None=Header(None),x_operator_role:OperatorRole|None=Header(None),
           x_agent_id:str=Header("GLOBAL_SEARCH"), x_tenant_id:str|None=Header(None),
           x_branch_id:str|None=Header(None), x_api_key:str|None=Header(None),authorization:str|None=Header(None)):
    ctx, principal=resolve_verified_context(response=response,x_operator_id=x_operator_id,
        x_operator_role=x_operator_role,x_agent_id=x_agent_id,x_tenant_id=x_tenant_id,
        x_branch_id=x_branch_id,x_api_key=x_api_key,authorization=authorization,
        allowed_roles=frozenset({"ADMIN","DOCTOR","FRONT_DESK","SYSTEM"}),require_mfa=True,
        mfa_operation="patients:list")
    if len(q.strip())<2:
        from fastapi import HTTPException
        raise HTTPException(422,"请输入至少两个字符")
    args=(ctx,principal,response,q.strip(),1,5)
    patients=patients_router._query_list_desensitized_patients(*args,ctx.branch_id,None)
    knowledge=knowledge_router._query_list_knowledge_chunks(*args,None,None)
    dictionary=knowledge_router._query_list_golden_dictionaries(*args,None)
    records=[]
    if ctx.operator_role in {"ADMIN","DOCTOR","SYSTEM"}:
        records=cleaning_router._query_get_cleaning_feed(*args,None)["items"]
    return labels({"patients":patients["items"],"knowledge":[{"doc_title":row["doc_title"]} for row in knowledge["items"]],
            "dictionary":dictionary["items"],"cleaning":[{"event_id":row["event_id"],"event_type":row["event_type"],
            "encounter_date":row["encounter_date"]} for row in records],
            "hint":"" if patients["access_policy"]["allow_name_search"] else "当前为脱敏视图，请使用患者编码检索档案。"})
