"""仅为本机合成租户启动 8090 只读诊断入口。其他业务接口仍按原权限工作。"""

import os
import sys
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    sys.path.insert(0, str(root / "src"))
    os.environ.update(
        DIAGNOSTICS_ENABLED="true",
        DIAGNOSTICS_ALLOW_SCENARIO_MUTATIONS="false",
        DIAGNOSTICS_MCP_PROBE_URL="http://127.0.0.1:8090/mcp",
        INCREMENTAL_SCHEDULER_ENABLED="false",
    )
    from dental_hub.config import get_settings

    cfg = get_settings()
    if (
        cfg.app_env != "local_dev"
        or not cfg.is_synthetic_mode
        or cfg.default_tenant_id != cfg.diagnostics_synthetic_tenant_id
    ):
        raise SystemExit("仅允许本机合成租户运行诊断服务")
    import uvicorn

    uvicorn.run("dental_hub.mcp_server.app:app", host="127.0.0.1", port=8090, access_log=False)


if __name__ == "__main__":
    main()
