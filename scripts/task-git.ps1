<#
.SYNOPSIS
  Git-операции агентов, разрешённые только в ветке задачи feat/<КЛЮЧ>.

.DESCRIPTION
  Единственный способ для агентов делать rebase, коммит задачи и push. Перед любым действием, кроме start,
  проверяет, что текущая ветка (или ветка идущего rebase) — feat/<КЛЮЧ>; иначе ничего не делает и возвращает ERROR.
  Правила: ветка задачи создаётся от локального develop без upstream и ребейзится на него; локальный develop
  перед этим обновляется из origin/develop только fast-forward; в ветке ровно один коммит задачи (повторные
  коммиты дописываются в него через amend, лишние сжимаются); push только в origin/feat/<КЛЮЧ> с --force-with-lease.

  Действия:
    start     fetch, обновить локальный develop, перейти в feat/<КЛЮЧ> (нет — создать от develop без upstream)
    status    сверка с origin/feat/<КЛЮЧ> и develop (после fetch и обновления develop)
    update    подтянуть origin/feat/<КЛЮЧ> только fast-forward; ветки разошлись — DIVERGED
    sync      fetch, обновить локальный develop, rebase ветки задачи на него (без незакоммиченных правок)
    continue  продолжить rebase после разрешения конфликтов (файлы уже в git add)
    abort     отменить rebase
    commit    один коммит задачи: первый — с -Message, дальше amend; несколько коммитов — сжать в один
    push      push --force-with-lease в origin/feat/<КЛЮЧ> (в ветке должен быть ровно один коммит задачи)

  Последняя строка вывода: OK <ДЕЙСТВИЕ> … | CONFLICT <N> | DIVERGED <впереди> <позади> | ERROR: <причина>.
  Код выхода: 0 — OK, 1 — ERROR, 2 — CONFLICT, 3 — DIVERGED.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File C:/Users/dzanin/.config/opencode/scripts/task-git.ps1 -Key <JIRA_PROJECT>-1234 -Action commit -Message "feat: [<JIRA_PROJECT>-1234] Название"
#>
param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[A-Z][A-Z0-9]+-\d+$')]
    [string]$Key,

    [Parameter(Mandatory = $true)]
    [ValidateSet('start', 'status', 'update', 'sync', 'continue', 'abort', 'commit', 'push')]
    [string]$Action,

    [string]$Message
)

$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
$env:GIT_EDITOR = 'true'
$env:GIT_TERMINAL_PROMPT = '0'

$Branch = "feat/$Key"
$RemoteBranch = "origin/$Branch"
$BaseName = 'develop'
$Base = $BaseName
$RemoteBase = "origin/$BaseName"

function Stop-WithError([string]$Text) {
    Write-Output "ERROR: $Text"
    exit 1
}

function Invoke-Git {
    $output = & git @args 2>&1 | ForEach-Object { "$_" }
    $script:GitExit = $LASTEXITCODE
    return $output
}

function Get-RebaseRef {
    foreach ($dir in 'rebase-merge', 'rebase-apply') {
        $path = (& git rev-parse --git-path "$dir/head-name" 2>$null)
        if ($path -and (Test-Path -LiteralPath $path)) {
            return (Get-Content -LiteralPath $path -Raw).Trim()
        }
    }
    return $null
}

function Get-ConflictFiles {
    return @(& git diff --name-only --diff-filter=U 2>$null | Where-Object { $_ })
}

function Exit-Conflict {
    $files = Get-ConflictFiles
    $files | ForEach-Object { Write-Output $_ }
    Write-Output "CONFLICT $($files.Count)"
    exit 2
}

function Test-RemoteBranch {
    & git rev-parse --verify -q "refs/remotes/$RemoteBranch" *> $null
    return ($LASTEXITCODE -eq 0)
}

function Test-TrackedChanges {
    return [bool](& git status --porcelain --untracked-files=no 2>$null)
}

function Get-TaskBase {
    $mergeBase = (& git merge-base HEAD $Base 2>$null)
    if ($LASTEXITCODE -ne 0 -or -not $mergeBase) { Stop-WithError "нет общей истории с $Base (нужен git fetch)" }
    return $mergeBase.Trim()
}

function Get-TaskCommitCount([string]$From) {
    return [int](& git rev-list --count "$From..HEAD")
}

function Invoke-Fetch {
    $out = Invoke-Git fetch origin --prune -q
    if ($script:GitExit -ne 0) { $out | ForEach-Object { Write-Output $_ }; Stop-WithError 'git fetch origin не прошёл' }
}

function Test-LocalRef([string]$Ref) {
    & git rev-parse --verify -q $Ref *> $null
    return ($LASTEXITCODE -eq 0)
}

# fetch и обновление локального develop из origin/develop только fast-forward
function Update-LocalBase {
    Invoke-Fetch
    if (-not (Test-LocalRef "refs/remotes/$RemoteBase")) { Stop-WithError "нет $RemoteBase на origin" }
    if (-not (Test-LocalRef "refs/heads/$BaseName")) {
        $out = Invoke-Git branch --track $BaseName $RemoteBase
        if ($script:GitExit -ne 0) { $out | ForEach-Object { Write-Output $_ }; Stop-WithError "не удалось создать $BaseName" }
        return
    }
    if ((& git branch --show-current 2>$null) -eq $BaseName) {
        $out = Invoke-Git merge --ff-only $RemoteBase
    } else {
        $out = Invoke-Git fetch origin "refs/heads/${BaseName}:refs/heads/$BaseName"
    }
    if ($script:GitExit -ne 0) {
        $out | ForEach-Object { Write-Output $_ }
        Stop-WithError "локальный $BaseName не обновляется fast-forward из $RemoteBase (разошлись — сводит разработчик)"
    }
}

# у ветки задачи upstream только origin/feat/<КЛЮЧ> или никакого
function Clear-WrongUpstream {
    $upstream = (& git rev-parse --abbrev-ref --symbolic-full-name '@{u}' 2>$null)
    if ($LASTEXITCODE -eq 0 -and $upstream -and $upstream -ne $RemoteBranch) {
        & git branch --unset-upstream *> $null
        Write-Output "снят upstream $upstream"
    }
}

function Assert-Message {
    if ($Message -notmatch ('^(feat|fix): \[' + [regex]::Escape($Key) + '\] \S')) {
        Stop-WithError "сообщение должно быть вида '<feat|fix>: [$Key] <Название задачи>'"
    }
}

function Invoke-CommitWithMessage([string]$Text, [string[]]$Extra) {
    $file = [System.IO.Path]::GetTempFileName()
    try {
        [System.IO.File]::WriteAllText($file, $Text, (New-Object System.Text.UTF8Encoding($false)))
        $out = Invoke-Git commit @Extra -F $file
    } finally {
        Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
    }
    if ($script:GitExit -ne 0) { $out | ForEach-Object { Write-Output $_ }; Stop-WithError 'git commit не прошёл' }
}

# --- Проверка: только репозиторий и только ветка задачи ---
$top = (& git rev-parse --show-toplevel 2>$null)
if ($LASTEXITCODE -ne 0 -or -not $top) { Stop-WithError 'не git-репозиторий' }
Set-Location -LiteralPath $top

$rebaseRef = Get-RebaseRef
if ($Action -eq 'start') {
    if ($rebaseRef) { Stop-WithError "идёт rebase ветки '$rebaseRef': сначала continue или abort" }
    Update-LocalBase
    $current = (& git branch --show-current 2>$null)
    if ($current -eq $Branch) {
        $how = 'уже в ветке'
    } elseif (Test-LocalRef "refs/heads/$Branch") {
        $out = Invoke-Git checkout $Branch
        $how = 'переключено на локальную'
    } elseif (Test-RemoteBranch) {
        $out = Invoke-Git checkout --track -b $Branch $RemoteBranch
        $how = "создана от $RemoteBranch"
    } else {
        $out = Invoke-Git checkout --no-track -b $Branch $BaseName
        $how = "создана от локального $BaseName"
    }
    if ($script:GitExit -ne 0 -and $how -ne 'уже в ветке') {
        $out | ForEach-Object { Write-Output $_ }
        Stop-WithError "не удалось перейти в $Branch"
    }
    Clear-WrongUpstream
    Write-Output "OK START $Branch $how"
    exit 0
}
if ($rebaseRef) {
    if ($rebaseRef -ne "refs/heads/$Branch") { Stop-WithError "идёт rebase ветки '$rebaseRef', а не $Branch" }
    if ($Action -notin @('continue', 'abort', 'status')) { Stop-WithError 'идёт rebase: сначала continue или abort' }
} else {
    $current = (& git branch --show-current 2>$null)
    if ($current -ne $Branch) {
        Stop-WithError "текущая ветка '$current', а не ${Branch}: действие разрешено только в ветке задачи"
    }
    if ($Action -in @('continue', 'abort')) { Stop-WithError 'rebase не идёт' }
}

switch ($Action) {
    'status' {
        Update-LocalBase
        $behindDevelop = [int](& git rev-list --count "HEAD..$Base")
        $own = Get-TaskCommitCount (Get-TaskBase)
        $feat = 'нет на origin'
        if (Test-RemoteBranch) {
            $counts = ((& git rev-list --left-right --count "HEAD...$RemoteBranch") -split '\s+')
            $feat = "впереди $($counts[0]) позади $($counts[1])"
        }
        $rebase = if ($rebaseRef) { ' | идёт rebase' } else { '' }
        Write-Output "OK STATUS $RemoteBranch`: $feat | от develop отстаёт на $behindDevelop | коммитов задачи $own$rebase"
    }

    'update' {
        Invoke-Fetch
        if (-not (Test-RemoteBranch)) { Write-Output "OK UPDATE $RemoteBranch нет, подтягивать нечего"; break }
        $counts = ((& git rev-list --left-right --count "HEAD...$RemoteBranch") -split '\s+')
        $ahead = [int]$counts[0]; $behind = [int]$counts[1]
        if ($behind -eq 0) { Write-Output 'OK UPDATE уже актуальна'; break }
        if ($ahead -gt 0) {
            & git log --oneline "HEAD..$RemoteBranch" | ForEach-Object { Write-Output $_ }
            Write-Output "DIVERGED $ahead $behind"
            exit 3
        }
        $out = Invoke-Git merge --ff-only $RemoteBranch
        if ($script:GitExit -ne 0) { $out | ForEach-Object { Write-Output $_ }; Stop-WithError 'fast-forward не прошёл' }
        Write-Output "OK UPDATE подтянуто коммитов: $behind"
    }

    'sync' {
        if (Test-TrackedChanges) { Stop-WithError 'есть незакоммиченные правки: сначала -Action commit' }
        Update-LocalBase
        $behind = [int](& git rev-list --count "HEAD..$Base")
        if ($behind -eq 0) { Write-Output 'OK SYNC уже на свежем develop, подтянуто 0'; break }
        $out = Invoke-Git rebase $Base
        if ($script:GitExit -ne 0) {
            if (Get-RebaseRef) { Exit-Conflict }
            $out | ForEach-Object { Write-Output $_ }
            Stop-WithError 'rebase не прошёл'
        }
        Write-Output "OK SYNC подтянуто из develop: $behind"
    }

    'continue' {
        $left = Get-ConflictFiles
        if ($left.Count -gt 0) {
            $left | ForEach-Object { Write-Output $_ }
            Stop-WithError "не разрешены конфликты в $($left.Count) файлах"
        }
        $out = Invoke-Git rebase --continue
        if ($script:GitExit -ne 0) {
            if (Get-RebaseRef) { Exit-Conflict }
            $out | ForEach-Object { Write-Output $_ }
            Stop-WithError 'rebase --continue не прошёл'
        }
        Write-Output 'OK SYNC rebase завершён'
    }

    'abort' {
        $out = Invoke-Git rebase --abort
        if ($script:GitExit -ne 0) { $out | ForEach-Object { Write-Output $_ }; Stop-WithError 'rebase --abort не прошёл' }
        Write-Output 'OK ABORT'
    }

    'commit' {
        if ($Message) { Assert-Message }
        $taskBase = Get-TaskBase
        $count = Get-TaskCommitCount $taskBase
        & git diff --cached --quiet
        $staged = ($LASTEXITCODE -ne 0)

        if ($count -eq 0) {
            if (-not $staged) { Stop-WithError 'нечего коммитить: файлы не добавлены (git add <путь>)' }
            if (-not $Message) { Stop-WithError 'первый коммит задачи: нужен -Message' }
            Invoke-CommitWithMessage $Message @()
        } elseif ($count -eq 1) {
            if (-not $staged -and -not $Message) { Stop-WithError 'нечего коммитить: файлы не добавлены (git add <путь>)' }
            if ($Message) { Invoke-CommitWithMessage $Message @('--amend') }
            else {
                $out = Invoke-Git commit --amend --no-edit
                if ($script:GitExit -ne 0) { $out | ForEach-Object { Write-Output $_ }; Stop-WithError 'git commit --amend не прошёл' }
            }
        } else {
            $text = $Message
            if (-not $text) {
                $first = @(& git rev-list --reverse "$taskBase..HEAD")[0]
                $text = ((& git log -1 --format=%B $first) -join "`n").Trim()
            }
            $out = Invoke-Git reset --soft $taskBase
            if ($script:GitExit -ne 0) { $out | ForEach-Object { Write-Output $_ }; Stop-WithError 'не удалось сжать коммиты' }
            Invoke-CommitWithMessage $text @()
            Write-Output "сжато коммитов: $count"
        }
        Write-Output "OK COMMIT $(& git log -1 --format='%h %s')"
    }

    'push' {
        if (Test-TrackedChanges) { Stop-WithError 'есть незакоммиченные правки: сначала -Action commit' }
        $count = Get-TaskCommitCount (Get-TaskBase)
        if ($count -ne 1) { Stop-WithError "в ветке коммитов задачи: $count, нужен ровно один (-Action commit сожмёт)" }
        $out = Invoke-Git push --force-with-lease -u origin "HEAD:refs/heads/$Branch"
        if ($script:GitExit -ne 0) {
            $out | ForEach-Object { Write-Output $_ }
            Stop-WithError "push отклонён: на $RemoteBranch есть коммиты, которых нет локально (сначала -Action status/update)"
        }
        Write-Output "OK PUSH $Branch $(& git log -1 --format='%h')"
    }
}
exit 0
