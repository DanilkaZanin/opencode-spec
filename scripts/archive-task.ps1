<#
.SYNOPSIS
  Архивирует выполненную задачу в C:\Users\<user>\task-archive\<сервис>\<КЛЮЧ>\:
  рабочие файлы задачи TASK-<КЛЮЧ>.md, PLAN-<КЛЮЧ>.md, RELATED-<КЛЮЧ>.md, REVIEW-<КЛЮЧ>.md, SPEC-REVIEW-<КЛЮЧ>.md
  и files\ - не-Java файлы, изменённые в ветке задачи
  (SQL-фикстуры, JSON, миграции, yml и т.п.), и неотслеживаемые файлы задачи.
.DESCRIPTION
  Запускать из папки репозитория сервиса. Ключ берётся из имени текущей ветки (feat/<КЛЮЧ>);
  можно передать явно: archive-task <JIRA_PROJECT>-1772.
  Если текущая ветка относится к другой задаче (архивируем старую, пока пишется новая), изменения берутся
  из локальной ветки, в имени которой есть ключ, а не из рабочей копии; из неотслеживаемых файлов
  берутся только те, в имени которых есть ключ. Файлы текущей задачи не затрагиваются.
  Неотслеживаемые файлы с ключом другой задачи в пути не архивируются.
  После успешной архивации из репозитория
  удаляются рабочие файлы задачи и все заархивированные неотслеживаемые файлы (фикстуры, тестовые данные),
  копия остаётся в архиве; файлы в git не удаляются. Повторный запуск обновляет архив задачи.
#>
param(
    [string]$Key,
    [string]$Base = "origin/develop",
    [string]$ArchiveRoot = (Join-Path $HOME "task-archive")
)

$ErrorActionPreference = "Stop"
# Вывод в UTF-8: скрипт вызывается и из opencode, который читает вывод как UTF-8
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
# Рабочие файлы задачи: <ИМЯ>-<КЛЮЧ>.md, копируются в корень архива задачи
$workFilePrefixes = @("TASK", "PLAN", "RELATED", "REVIEW", "SPEC-REVIEW", "IT-PLAN")
# Рабочие файлы любой задачи: в files\ не попадают (SUMMARY - от старых архивов)
$workFilePattern = '^(TASK|PLAN|RELATED|API|REVIEW|SPEC-REVIEW|IT-PLAN|SUMMARY)-[A-Z][A-Z0-9_]+-\d+\.md$'
# Не копировать в files\: Java-код есть в git, сгенерированная модель объёмная
$excludePatterns = @('\.java$', '^generated-model/', '(^|/)target/', $workFilePattern)
$maxFileBytes = 5MB

function Fail([string]$message) {
    Write-Host "ERROR: $message" -ForegroundColor Red
    exit 1
}

# Запуск git без прерывания скрипта на выводе в stderr (PowerShell 5.1)
function Invoke-Git([string[]]$gitArgs) {
    $ErrorActionPreference = "Continue"
    $result = & git -C $script:root @gitArgs 2>$null
    if ($LASTEXITCODE -ne 0) { return $null }
    return $result
}

# Сохранить файл из коммита байт в байт: вывод git через конвейер PowerShell портит кодировку
function Save-GitFile([string]$ref, [string]$path, [string]$target) {
    $startInfo = New-Object System.Diagnostics.ProcessStartInfo "git", "-C `"$script:root`" show `"$($ref):$path`""
    $startInfo.UseShellExecute = $false
    $startInfo.RedirectStandardOutput = $true
    $process = [System.Diagnostics.Process]::Start($startInfo)
    $stream = [System.IO.File]::Create($target)
    try { $process.StandardOutput.BaseStream.CopyTo($stream) }
    finally { $stream.Close() }
    $process.WaitForExit()
}

# Ключ в строке как отдельный ключ: <JIRA_PROJECT>-212 не совпадает с <JIRA_PROJECT>-2121
function Test-HasKey([string]$text) {
    return $text -match "(^|[^A-Z0-9_])$([regex]::Escape($Key))(\D|$)"
}

# В строке есть ключ другой задачи
function Test-HasOtherKey([string]$text) {
    return @([regex]::Matches($text, '(?<![A-Z0-9_])[A-Z][A-Z0-9_]+-\d+(?!\d)') | Where-Object { $_.Value -ne $Key }).Count -gt 0
}

$root = git rev-parse --show-toplevel 2>$null
if (-not $root) { Fail "текущая папка не в git-репозитории сервиса" }
$script:root = (Resolve-Path $root).Path
# Сервис: имя репозитория из origin, чтобы клоны в других папках (например, dtk1) архивировались в общую папку сервиса
$originUrl = git remote get-url origin 2>$null
$service = if ($originUrl) { [IO.Path]::GetFileNameWithoutExtension($originUrl.TrimEnd('/')) } else { Split-Path $root -Leaf }

$branch = Invoke-Git @("branch", "--show-current")
if (-not $Key) {
    if ($branch -match '([A-Z][A-Z0-9_]+-\d+)') { $Key = $Matches[1] }
    else { Fail "в имени ветки '$branch' нет ключа задачи; передай его явно: archive-task <JIRA_PROJECT>-1234" }
}

# Ветка задачи: текущая, если она этой задачи; иначе единственная локальная ветка с ключом в имени
$onTaskBranch = Test-HasKey $branch
if ($onTaskBranch) {
    $head = "HEAD"
    $taskBranch = $branch
}
else {
    $candidates = @(Invoke-Git @("branch", "--list", "--format=%(refname:short)") | Where-Object { Test-HasKey $_ })
    if ($candidates.Count -ne 1) {
        Fail "текущая ветка '$branch' не задачи $Key, а локальных веток с $Key в имени $($candidates.Count): $($candidates -join ', ')"
    }
    $head = $candidates[0]
    $taskBranch = $head
}

$baseCommit = Invoke-Git @("merge-base", $Base, $head)
if (-not $baseCommit) { Fail "не найдена точка ответвления $taskBranch от $Base (сделай git fetch)" }

$dest = Join-Path (Join-Path $ArchiveRoot $service) $Key
New-Item -ItemType Directory -Force $dest | Out-Null
Write-Host "Сервис: $service; задача: $Key; ветка: $taskBranch; база: $($baseCommit.Substring(0, 8))"
if (-not $onTaskBranch) { Write-Host "Текущая ветка $branch другой задачи: файлы ветки берутся из $taskBranch" }

# 1. Рабочие файлы задачи
$copied = @()
foreach ($prefix in $workFilePrefixes) {
    $file = "$prefix-$Key.md"
    $source = Join-Path $root $file
    if (-not (Test-Path $source)) { continue }
    Copy-Item $source $dest -Force
    $copied += $file
}
Write-Host "Рабочие файлы: $(if ($copied) { $copied -join ', ' } else { 'нет' })"

# 2. Изменённые в ветке не-Java файлы и неотслеживаемые файлы задачи.
#    На ветке задачи: изменения вместе с незакоммиченными, все неотслеживаемые.
#    На чужой ветке: только закоммиченное в ветке задачи и неотслеживаемые с ключом в пути.
#    Неотслеживаемые файлы с ключом другой задачи в пути не берутся: они относятся к ней.
$untracked = @(Invoke-Git @("ls-files", "--others", "--exclude-standard") | Where-Object {
    $_ -and -not (Test-HasOtherKey $_)
})
if ($onTaskBranch) {
    $changed = @(Invoke-Git @("diff", "--name-only", "--diff-filter=d", $baseCommit))
}
else {
    $changed = @(Invoke-Git @("diff", "--name-only", "--diff-filter=d", $baseCommit, $head))
    $untracked = @($untracked | Where-Object { Test-HasKey $_ })
}
$artifacts = @($untracked + $changed) | Where-Object { $_ } | Sort-Object -Unique | Where-Object {
    $path = $_
    -not ($excludePatterns | Where-Object { $path -match $_ })
}

$filesDir = Join-Path $dest "files"
if (Test-Path $filesDir) { Remove-Item $filesDir -Recurse -Force }
$archived = @()
# Неотслеживаемые файлы, скопированные в архив: удаляются из репозитория после архивации
$archivedUntracked = @()
foreach ($relative in $artifacts) {
    $target = Join-Path $filesDir ($relative -replace '/', '\')
    $fromWorkTree = $onTaskBranch -or ($untracked -contains $relative)
    if ($fromWorkTree) {
        $source = Join-Path $root $relative
        if (-not (Test-Path $source -PathType Leaf)) { continue }
        $size = (Get-Item $source).Length
    }
    else {
        $size = [long](Invoke-Git @("cat-file", "-s", "$($head):$relative"))
    }
    if ($size -gt $maxFileBytes) {
        Write-Host "Пропущен $relative`: больше $($maxFileBytes / 1MB) МБ" -ForegroundColor Yellow
        continue
    }
    New-Item -ItemType Directory -Force (Split-Path $target) | Out-Null
    if ($fromWorkTree) { Copy-Item (Join-Path $root $relative) $target -Force }
    else { Save-GitFile $head $relative $target }
    $status = if ($untracked -contains $relative) { "не в git" } else { "изменён в ветке" }
    if ($untracked -contains $relative) { $archivedUntracked += $relative }
    $archived += "- ``files/$relative`` ($status)"
}
Write-Host "Файлов в files\: $($archived.Count)"

# 3. Убрать из репозитория всё, что не в git и уже лежит в архиве: рабочие файлы задачи и неотслеживаемые
#    файлы из files\ (фикстуры, тестовые данные и т.п.). Файлы в git (изменённые в ветке) не трогаются,
#    файлы других задач тоже. Удаляется только то, копия чего есть в архиве.
$removed = @()
foreach ($file in $copied) {
    if (Test-Path (Join-Path $dest $file)) {
        Remove-Item (Join-Path $root $file) -Force
        $removed += $file
    }
}
foreach ($relative in $archivedUntracked) {
    if (Test-Path (Join-Path $filesDir ($relative -replace '/', '\'))) {
        Remove-Item (Join-Path $root $relative) -Force
        $removed += $relative
    }
}
if ($removed) { Write-Host "Удалены из репозитория: $($removed -join ', ')" }

Write-Host "OK: $dest" -ForegroundColor Green
