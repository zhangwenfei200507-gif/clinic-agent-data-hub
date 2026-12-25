"""自动生成文件 — 唯一源为 shared/mcp-contract.json，请勿手工修改（运行 scripts/sync_mcp_contract.py 更新）。"""

from __future__ import annotations

import json

_CONTRACT_JSON = r'''{
  "contract_schema_version": 1,
  "protocol_version": "2026-07-28",
  "supported_versions": [
    "2026-07-28"
  ],
  "meta_prefix": "io.modelcontextprotocol/",
  "headers": {
    "accept": "application/json, text/event-stream",
    "protocol_version": "MCP-Protocol-Version",
    "method": "Mcp-Method",
    "name": "Mcp-Name",
    "trace_id": "X-Trace-Id"
  },
  "methods": {
    "discover": "server/discover",
    "tools_list": "tools/list",
    "tools_call": "tools/call",
    "resources_list": "resources/list",
    "resources_templates_list": "resources/templates/list",
    "resources_read": "resources/read",
    "prompts_list": "prompts/list",
    "prompts_get": "prompts/get",
    "ping": "ping"
  },
  "cacheable_complete_methods": [
    "server/discover",
    "tools/list",
    "prompts/list",
    "resources/list",
    "resources/templates/list",
    "resources/read"
  ],
  "name_mirror_param_key": {
    "tools/call": "name",
    "resources/read": "uri",
    "prompts/get": "name"
  },
  "error_codes": {
    "parse_error": -32700,
    "invalid_request": -32600,
    "method_not_found": -32601,
    "invalid_params": -32602,
    "internal_error": -32603,
    "header_mismatch": -32020,
    "unsupported_protocol_version": -32022,
    "resource_not_found": -32002,
    "access_denied": -32003,
    "stdio_rate_limited": 10029
  },
  "valid_samples": {
    "discover": {
      "jsonrpc": "2.0",
      "id": "sample-discover-1",
      "method": "server/discover",
      "params": {
        "_meta": {
          "io.modelcontextprotocol/protocolVersion": "2026-07-28",
          "io.modelcontextprotocol/clientCapabilities": {},
          "io.modelcontextprotocol/clientInfo": {
            "name": "clinic-mcp-host",
            "version": "1.0.0"
          }
        }
      }
    },
    "tools_list": {
      "jsonrpc": "2.0",
      "id": "sample-tools-list-1",
      "method": "tools/list",
      "params": {
        "_meta": {
          "io.modelcontextprotocol/protocolVersion": "2026-07-28",
          "io.modelcontextprotocol/clientCapabilities": {},
          "io.modelcontextprotocol/clientInfo": {
            "name": "clinic-mcp-host",
            "version": "1.0.0"
          }
        }
      }
    },
    "resources_read_cn": {
      "jsonrpc": "2.0",
      "id": "sample-resource-cn-1",
      "method": "resources/read",
      "params": {
        "uri": "dental-hub://knowledge/sops/种植牙术前评估",
        "_meta": {
          "io.modelcontextprotocol/protocolVersion": "2026-07-28",
          "io.modelcontextprotocol/clientCapabilities": {},
          "io.modelcontextprotocol/clientInfo": {
            "name": "clinic-mcp-host",
            "version": "1.0.0"
          }
        }
      }
    }
  },
  "invalid_samples": {
    "legacy_initialize": {
      "jsonrpc": "2.0",
      "id": "invalid-legacy-init",
      "method": "initialize",
      "params": {
        "protocolVersion": "2025-03-26",
        "capabilities": {}
      }
    },
    "unsupported_version": {
      "jsonrpc": "2.0",
      "id": "invalid-unsupported-ver",
      "method": "tools/list",
      "params": {
        "_meta": {
          "io.modelcontextprotocol/protocolVersion": "2025-03-26",
          "io.modelcontextprotocol/clientCapabilities": {}
        }
      }
    },
    "missing_meta": {
      "jsonrpc": "2.0",
      "id": "invalid-missing-meta",
      "method": "tools/list",
      "params": {}
    },
    "batch_array": [
      {
        "jsonrpc": "2.0",
        "id": "batch-1",
        "method": "ping",
        "params": {
          "_meta": {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientCapabilities": {}
          }
        }
      }
    ]
  }
}'''
MCP_CONTRACT: dict = json.loads(_CONTRACT_JSON)
MCP_PROTOCOL_VERSION: str = MCP_CONTRACT["protocol_version"]
MCP_SUPPORTED_VERSIONS: tuple[str, ...] = tuple(MCP_CONTRACT["supported_versions"])
MCP_META_PREFIX: str = MCP_CONTRACT["meta_prefix"]
MCP_HEADERS: dict[str, str] = dict(MCP_CONTRACT["headers"])
MCP_METHODS: dict[str, str] = dict(MCP_CONTRACT["methods"])
MCP_CACHEABLE_COMPLETE_METHODS: frozenset[str] = frozenset(MCP_CONTRACT["cacheable_complete_methods"])
MCP_NAME_MIRROR_PARAM_KEY: dict[str, str] = dict(MCP_CONTRACT["name_mirror_param_key"])
MCP_ERROR_CODES: dict[str, int] = dict(MCP_CONTRACT["error_codes"])
