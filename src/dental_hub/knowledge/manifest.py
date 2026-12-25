"""可信数据源 MANIFEST.sha256 生成与完整性校验器（防基准被意外篡改或漂移）。"""

from __future__ import annotations

import hashlib
from pathlib import Path

from dental_hub.config import PROJECT_ROOT

TRUSTED_ROOT = PROJECT_ROOT / "trusted_sources"
MANIFEST_PATH = TRUSTED_ROOT / "MANIFEST.sha256"
TRACKED_SUBDIRS = ("dicts", "rules", "sops", "pricing", "golden_crawled")


class ManifestVerificationError(RuntimeError):
    """基准文件缺失或 SHA-256 指纹不匹配异常。"""


def file_sha256(path: Path) -> str:
    """计算单个文件的 SHA-256 十六进制摘要（统一按原始字节计算）。"""
    hasher = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def list_tracked_files() -> list[Path]:
    """按确定性字典序返回 trusted_sources 下所有受监管基准文件。"""
    files: list[Path] = []
    for sub in TRACKED_SUBDIRS:
        sub_dir = TRUSTED_ROOT / sub
        if not sub_dir.exists():
            continue
        for p in sorted(sub_dir.rglob("*")):
            if p.is_file() and p.name != "README.md":
                files.append(p)
    return sorted(files, key=lambda p: p.relative_to(TRUSTED_ROOT).as_posix())


def generate_manifest() -> dict[str, str]:
    """生成并写入 trusted_sources/MANIFEST.sha256。"""
    entries: dict[str, str] = {}
    lines: list[str] = []
    for file_path in list_tracked_files():
        rel = file_path.relative_to(TRUSTED_ROOT).as_posix()
        digest = file_sha256(file_path)
        entries[rel] = digest
        lines.append(f"{digest}  {rel}")

    MANIFEST_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return entries


def verify_manifest() -> dict[str, str]:
    """逐文件核验 MANIFEST.sha256，任意文件缺失、新增未登记或哈希不符即抛异常。"""
    if not MANIFEST_PATH.exists():
        raise ManifestVerificationError(f"缺少校验清单文件: {MANIFEST_PATH}")

    expected: dict[str, str] = {}
    for raw_line in MANIFEST_PATH.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split("  ", maxsplit=1)
        if len(parts) != 2:
            raise ManifestVerificationError(f"MANIFEST 格式损坏: {line}")
        digest, rel_path = parts
        expected[rel_path] = digest

    actual_files = {p.relative_to(TRUSTED_ROOT).as_posix(): p for p in list_tracked_files()}

    missing = set(expected.keys()) - set(actual_files.keys())
    if missing:
        raise ManifestVerificationError(f"缺失受监管基准文件: {sorted(missing)}")

    unregistered = set(actual_files.keys()) - set(expected.keys())
    if unregistered:
        raise ManifestVerificationError(f"发现未登记至 MANIFEST 的未知文件: {sorted(unregistered)}")

    for rel_path, expected_hash in expected.items():
        actual_hash = file_sha256(actual_files[rel_path])
        if actual_hash != expected_hash:
            raise ManifestVerificationError(
                f"文件哈希不匹配（可能被篡改）: {rel_path} | 期望={expected_hash[:12]} 实际={actual_hash[:12]}"
            )

    return expected


if __name__ == "__main__":
    result = generate_manifest()
    print(f"已生成 MANIFEST.sha256，共锁定 {len(result)} 个权威基准文件。")
