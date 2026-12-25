"""从唯一契约源 shared/mcp-contract.json 生成并校验 Python（中台/诊所）与 TypeScript 协议常量。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
CONTRACT_PATH = ROOT / "shared" / "mcp-contract.json"

TARGETS = (
    ROOT / "src" / "dental_hub" / "mcp_server" / "mcp_contract.py",
    ROOT / "clinic_backend" / "src" / "clinic_bff" / "mcp_contract.py",
    ROOT / "shared" / "mcpContract.ts",
)


def _render_python(contract: dict) -> str:
    pretty = json.dumps(contract, ensure_ascii=False, indent=2)
    return (
        '"""自动生成文件 — 唯一源为 shared/mcp-contract.json，请勿手工修改（运行 scripts/sync_mcp_contract.py 更新）。"""\n\n'
        "from __future__ import annotations\n\n"
        "import json\n\n"
        f"_CONTRACT_JSON = r'''{pretty}'''\n"
        "MCP_CONTRACT: dict = json.loads(_CONTRACT_JSON)\n"
        'MCP_PROTOCOL_VERSION: str = MCP_CONTRACT["protocol_version"]\n'
        'MCP_SUPPORTED_VERSIONS: tuple[str, ...] = tuple(MCP_CONTRACT["supported_versions"])\n'
        'MCP_META_PREFIX: str = MCP_CONTRACT["meta_prefix"]\n'
        'MCP_HEADERS: dict[str, str] = dict(MCP_CONTRACT["headers"])\n'
        'MCP_METHODS: dict[str, str] = dict(MCP_CONTRACT["methods"])\n'
        'MCP_CACHEABLE_COMPLETE_METHODS: frozenset[str] = frozenset(MCP_CONTRACT["cacheable_complete_methods"])\n'
        'MCP_NAME_MIRROR_PARAM_KEY: dict[str, str] = dict(MCP_CONTRACT["name_mirror_param_key"])\n'
        'MCP_ERROR_CODES: dict[str, int] = dict(MCP_CONTRACT["error_codes"])\n'
    )


def _render_typescript(contract: dict) -> str:
    pretty = json.dumps(contract, ensure_ascii=False, indent=2)
    return (
        "// 自动生成文件 — 唯一源为 shared/mcp-contract.json，请勿手工修改（运行 scripts/sync_mcp_contract.py 更新）。\n\n"
        f"export const MCP_CONTRACT = {pretty} as const\n\n"
        "export const MCP_PROTOCOL_VERSION = MCP_CONTRACT.protocol_version\n"
        "export const MCP_SUPPORTED_VERSIONS = MCP_CONTRACT.supported_versions\n"
        "export const MCP_META_PREFIX = MCP_CONTRACT.meta_prefix\n"
        "export const MCP_HEADERS = MCP_CONTRACT.headers\n"
        "export const MCP_METHODS = MCP_CONTRACT.methods\n"
        "export const MCP_CACHEABLE_COMPLETE_METHODS = MCP_CONTRACT.cacheable_complete_methods\n"
        "export const MCP_ERROR_CODES = MCP_CONTRACT.error_codes\n"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成或校验 MCP 唯一契约常量文件")
    parser.add_argument("--check", action="store_true", help="仅校验产物是否与 shared/mcp-contract.json 完全一致")
    args = parser.parse_args(argv)

    contract = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
    rendered = {
        TARGETS[0]: _render_python(contract),
        TARGETS[1]: _render_python(contract),
        TARGETS[2]: _render_typescript(contract),
    }

    drifted: list[str] = []
    for path, content in rendered.items():
        current = path.read_text(encoding="utf-8") if path.exists() else None
        if current != content:
            if args.check:
                drifted.append(str(path.relative_to(ROOT)))
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")

    if args.check:
        if drifted:
            print(f"MCP 契约产物与 shared/mcp-contract.json 不一致: {drifted}", file=sys.stderr)
            return 1
        print("MCP 契约产物一致性校验通过（3/3）")
        return 0

    print("已生成 MCP 契约产物:", [str(p.relative_to(ROOT)) for p in TARGETS])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
