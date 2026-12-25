"""只传递本次调用已完成的公开工具进度，绝不转发模型草稿或原始工具载荷。"""
from collections.abc import Callable
from contextvars import ContextVar
from decimal import Decimal, InvalidOperation


progress_sink: ContextVar[Callable[[str], None] | None] = ContextVar("progress_sink", default=None)


def publish_lookup(name: str, envelope: dict) -> None:
    sink = progress_sink.get()
    if not sink or envelope.get("status") != "success":
        return
    if (envelope.get("guardrail_signal") or {}).get("fallback_action") not in (None, "NONE"):
        return
    items = (envelope.get("data") or {}).get("items") or []
    if not items:
        return
    if name == "search_grounded_medical_sop":
        sink(f"已查到 {len(items)} 条相关资料，正在核对答复。")
    elif name == "query_verified_pricing_and_inventory":
        # 仅预览一个可明确识别的现行公开价目，其他项目等待最终核验。
        message = f"已查到本店价目，共 {len(items)} 项，正在核对答复。"
        approved = (envelope.get("guardrail_signal") or {}).get("fallback_action") == "NONE"
        if approved and len(items) == 1 and isinstance(items[0], dict):
            item = items[0]
            if item.get("item_name") in {"全口超声波舒适洁治与喷砂抛光", "全口超声波洁治", "洗牙"}:
                try:
                    amount = Decimal(str(item.get("effective_price")))
                    if amount.is_finite() and 0 < amount < 100000 and amount.as_tuple().exponent >= -2:
                        message = f"已查到本店价目，{item['item_name']}现行价 {amount:f} 元。正在核对其他问题。"
                except InvalidOperation:
                    pass
        sink(message)
