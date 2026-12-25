"""任务 5：统一开发环境、锁文件、原生内核与规则清单多进程一致性核查脚本。"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
from pathlib import Path
import platform
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]

KEY_PY_PACKAGES = (
    "fastapi",
    "uvicorn",
    "psycopg",
    "redis",
    "pydantic",
    "pydantic-settings",
    "httpx",
    "cryptography",
    "PyYAML",
    "numpy",
    "pillow",
    "alibabacloud-dysmsapi20170525",
    "pgvector",
    "PyJWT",
    "pydicom",
    "anyio",
    "pytest",
    "ruff",
    "dental-core-py",
)

LOCK_FILES = (
    "uv.lock",
    "clinic_backend/uv.lock",
    "deploy/constraints.hub.txt",
    "deploy/constraints.clinic-bff.txt",
    "native/dental_core/Cargo.lock",
    "frontend/package-lock.json",
    "clinic_frontend/package-lock.json",
)


def _cmd_out(cmd: list[str]) -> str | None:
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if res.returncode == 0:
            return (res.stdout or res.stderr).strip().splitlines()[0]
    except Exception:
        pass
    return None


def _sha256_short(path: Path) -> str | None:
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _rules_digest() -> dict[str, str | None]:
    base = ROOT / "trusted_sources"
    files = {
        "fdi_tooth_codes.json": base / "dicts" / "fdi_tooth_codes.json",
        "tooth_surfaces_and_signs.json": base / "dicts" / "tooth_surfaces_and_signs.json",
        "clinical_contraindications.json": base / "rules" / "clinical_contraindications.json",
    }
    combined = hashlib.sha256()
    per_file: dict[str, str | None] = {}
    for name, p in files.items():
        per_file[name] = _sha256_short(p)
        if p.is_file():
            combined.update(name.encode("utf-8"))
            combined.update(p.read_bytes())
    per_file["combined"] = combined.hexdigest()[:16]
    return per_file


def _native_probe() -> dict:
    try:
        import dental_core

        d_dir = ROOT / "trusted_sources" / "dicts"
        r_path = ROOT / "trusted_sources" / "rules" / "clinical_contraindications.json"
        eng = dental_core.DentalCoreEngine(str(d_dir), str(r_path))
        manifest = eng.engine_manifest()
        methods = sorted(m for m in dir(eng) if not m.startswith("_"))
        return {
            "installed": True,
            "file": getattr(dental_core, "__file__", None),
            "manifest": manifest,
            "engine_methods": methods,
        }
    except Exception as exc:
        return {"installed": False, "error": f"{type(exc).__name__}: {exc}"}


def _frontend_versions(folder: str) -> dict[str, str | None]:
    pkg_lock = ROOT / folder / "package-lock.json"
    if not pkg_lock.is_file():
        return {}
    data = json.loads(pkg_lock.read_text(encoding="utf-8"))
    pkgs = data.get("packages") or {}
    targets = (
        "react",
        "react-dom",
        "tailwindcss",
        "vite",
        "typescript",
        "three",
        "@types/three",
        "@types/react",
        "lucide-react",
        "recharts",
        "vitest",
        "@playwright/test",
        "@axe-core/playwright",
    )
    out: dict[str, str | None] = {}
    for t in targets:
        rec = pkgs.get(f"node_modules/{t}")
        out[t] = rec.get("version") if isinstance(rec, dict) else None
    return out


def collect_report() -> dict:
    py_installed: dict[str, str | None] = {}
    for pkg in KEY_PY_PACKAGES:
        try:
            py_installed[pkg] = importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            py_installed[pkg] = None

    return {
        "platform": platform.platform(),
        "python": {
            "executable": sys.executable,
            "version": platform.python_version(),
            "packages": py_installed,
        },
        "toolchains": {
            "rustc": _cmd_out(["rustc", "--version"]),
            "cargo": _cmd_out(["cargo", "--version"]),
            "node": _cmd_out(["node", "--version"]),
            "npm": _cmd_out(["npm.cmd" if sys.platform == "win32" else "npm", "--version"]),
            "docker": _cmd_out(["docker", "--version"]),
        },
        "native_core": _native_probe(),
        "rules_digest": _rules_digest(),
        "lock_digests": {rel: _sha256_short(ROOT / rel) for rel in LOCK_FILES},
        "frontends": {
            "frontend": _frontend_versions("frontend"),
            "clinic_frontend": _frontend_versions("clinic_frontend"),
        },
    }


def main() -> int:
    print(json.dumps(collect_report(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
