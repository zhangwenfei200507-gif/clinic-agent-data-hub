# =====================================================================
# 口腔医疗 Agent 数据中台 —— Windows PowerShell 一键启动与自检脚本
# 用法: .\scripts\bootstrap_local.ps1
# =====================================================================

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

Write-Host "[1/5] 检查并创建本地持久化目录（PG19 与 Redis 8 独立新卷，保留旧卷供回滚）..." -ForegroundColor Cyan
New-Item -ItemType Directory -Force -Path "volumes\pg19data", "volumes\redis8", "volumes\vault", "volumes\object_store" | Out-Null

Write-Host "[2/5] 检查 Docker 引擎状态..." -ForegroundColor Cyan
docker info --format "{{.ServerVersion}}" | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Error "Docker 引擎未运行，请先启动 Docker Desktop 后重试。"
    exit 1
}

Write-Host "[3/5] 启动 Compose PostgreSQL (pgvector) 与 Redis 服务..." -ForegroundColor Cyan
docker compose up -d
if ($LASTEXITCODE -ne 0) {
    Write-Error "docker compose up 失败。"
    exit 1
}

Write-Host "[4/5] 按 Compose 服务名发现并等待 PostgreSQL 容器健康就绪..." -ForegroundColor Cyan
$PgContainerId = (docker compose ps -q postgres).Trim()
if (-not $PgContainerId) {
    Write-Error "未找到 Compose 服务 postgres 对应的容器。"
    exit 1
}
$MaxWait = 30
for ($i = 1; $i -le $MaxWait; $i++) {
    $status = docker inspect -f "{{.State.Health.Status}}" $PgContainerId 2>$null
    if ($status -eq "healthy") {
        Write-Host "PostgreSQL 已就绪 (healthy)。" -ForegroundColor Green
        break
    }
    if ($i -eq $MaxWait) {
        Write-Error "等待 PostgreSQL 就绪超时，请查看 docker compose logs postgres。"
        exit 1
    }
    Start-Sleep -Seconds 2
}

Write-Host "[5/5] 应用幂等增量迁移并执行数据库安全基线与 Redis 健康自检..." -ForegroundColor Cyan
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (Test-Path $VenvPython) {
    & $VenvPython scripts\apply_schema_migrations.py
    & $VenvPython scripts\health_check.py
} else {
    python scripts\apply_schema_migrations.py
    python scripts\health_check.py
}
