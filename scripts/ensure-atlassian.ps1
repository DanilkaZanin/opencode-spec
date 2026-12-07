# Поднимает MCP-сервер Jira/Confluence (Docker-контейнер mcp-atlassian), если он не отвечает.
# Порядок: порт 9000 отвечает - выход; Docker не запущен - старт Docker Desktop и ожидание;
# затем docker compose up -d и ожидание порта. Код выхода 0 - сервер доступен, 1 - нет.
param(
    [int]$DockerTimeoutSec = 120,
    [int]$PortTimeoutSec = 60
)

$ErrorActionPreference = 'SilentlyContinue'
$McpPort = 9000
$ComposeFile = Join-Path $env:USERPROFILE '.config\opencode\mcp-atlassian\compose.yml'
$DockerDesktop = Join-Path $env:ProgramFiles 'Docker\Docker\Docker Desktop.exe'
$PollSec = 3

# Порт Docker принимает соединения раньше, чем сервер готов, поэтому ждём любого HTTP-ответа (в том числе 4xx).
function Test-McpPort {
    try {
        Invoke-WebRequest -Uri "http://127.0.0.1:$McpPort/mcp" -UseBasicParsing -TimeoutSec 3 | Out-Null
        return $true
    } catch [System.Net.WebException] {
        return $null -ne $_.Exception.Response
    } catch {
        return $false
    }
}

function Test-DockerDaemon {
    docker info --format '{{.ServerVersion}}' *> $null
    $LASTEXITCODE -eq 0
}

function Wait-Until([scriptblock]$Condition, [int]$TimeoutSec) {
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        if (& $Condition) { return $true }
        Start-Sleep -Seconds $PollSec
    }
    return (& $Condition)
}

if (Test-McpPort) { Write-Output 'OK mcp-atlassian уже запущен'; exit 0 }

if (-not (Test-DockerDaemon)) {
    if (-not (Test-Path $DockerDesktop)) { Write-Output "ERROR: не найден $DockerDesktop"; exit 1 }
    Start-Process -FilePath $DockerDesktop
    if (-not (Wait-Until { Test-DockerDaemon } $DockerTimeoutSec)) {
        Write-Output "ERROR: Docker не запустился за $DockerTimeoutSec с"; exit 1
    }
}

docker compose -f $ComposeFile up -d *> $null
if (Wait-Until { Test-McpPort } $PortTimeoutSec) { Write-Output 'OK mcp-atlassian запущен'; exit 0 }
Write-Output "ERROR: mcp-atlassian не ответил на порту $McpPort за $PortTimeoutSec с"
exit 1
