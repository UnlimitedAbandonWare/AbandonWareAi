<#
.SYNOPSIS
    파일 수정 전 백업 + 이유 기록 래퍼. rat_cli.py backup 을 호출하고
    결과를 한 줄(`BACKUP <경로> <sha12> <id>`)로 출력한다.
    이유 없는 백업은 거부한다(exit 2). Windows PowerShell 5.1 호환.
.EXAMPLE
    Backup-WithWhy.ps1 -Path a.txt,b.txt -Why "수정 전 보존" -Tag rat -Brief b-1
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string[]]$Path,
    [string]$Why,
    [string]$Tag = "",
    [string]$Brief = "",
    [string]$Python = ""
)
$ErrorActionPreference = 'Stop'
# D3: 한글 -Why/경로와 UTF-8 JSON 출력이 코드페이지에 무관하게 보존되도록
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = [Console]::OutputEncoding

if ([string]::IsNullOrWhiteSpace($Why)) {
    [Console]::Error.WriteLine('Backup-WithWhy: -Why 가 비어 있습니다. 기록 없는 백업은 만들지 않습니다. -Why "<수정 이유>" 를 넘기세요.')
    exit 2
}
if (-not $Python) {
    foreach ($c in @('python', 'py', 'python3')) {
        if (Get-Command $c -ErrorAction SilentlyContinue) { $Python = $c; break }
    }
}
if (-not $Python) {
    [Console]::Error.WriteLine('Backup-WithWhy: python 실행 파일을 찾지 못했습니다.')
    exit 3
}
$cli = Join-Path $PSScriptRoot 'rat_cli.py'
if (-not (Test-Path -LiteralPath $cli)) {
    [Console]::Error.WriteLine("Backup-WithWhy: rat_cli.py 없음: $cli")
    exit 3
}

# CommandLineToArgvW 규칙의 수동 인용: PS5.1 네이티브 인수 전달은 비ASCII/따옴표를
# 망가뜨릴 수 있어 ProcessStartInfo.Arguments(UTF-16)로 직접 전달한다.
function Quote-Arg([string]$s) {
    if ($s.Length -gt 0 -and $s -notmatch '[\s"]') { return $s }
    $e = $s -replace '(\\*)"', '$1$1\"'
    $e = $e -replace '(\\+)$', '$1$1'
    return '"' + $e + '"'
}

function Invoke-RatCli([string[]]$argv) {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $Python
    $psi.Arguments = (($argv | ForEach-Object { Quote-Arg $_ }) -join ' ')
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    $psi.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'
    $proc = [System.Diagnostics.Process]::Start($psi)
    $out = $proc.StandardOutput.ReadToEnd()
    $err = $proc.StandardError.ReadToEnd()
    $proc.WaitForExit()
    return @{ code = $proc.ExitCode; out = $out; err = $err }
}

# powershell -File 호출에서 `-Path a,b` 는 단일 문자열로 바인딩된다.
# 실존하는 콤마 파일명은 그대로 두고, 그렇지 않으면 콤마 분리 목록으로 해석한다.
$targets = @()
foreach ($p in $Path) {
    if ($p -match ',' -and -not (Test-Path -LiteralPath $p)) { $targets += ($p -split ',') }
    else { $targets += $p }
}

foreach ($p in $targets) {
    $argv = @('-B', $cli, 'backup', '--file', $p, '--why', $Why)
    if ($Tag) { $argv += @('--tag', $Tag) }
    if ($Brief) { $argv += @('--brief', $Brief) }
    $r = Invoke-RatCli $argv
    if ($r.code -ne 0) {
        $msg = ($r.out + $r.err).Trim()
        if ($msg) { [Console]::Error.WriteLine($msg) }
        exit $r.code
    }
    try {
        $rec = $r.out.Trim() | ConvertFrom-Json
    } catch {
        [Console]::Error.WriteLine("Backup-WithWhy: CLI 출력 JSON 파싱 실패: $($r.out.Trim())")
        exit 4
    }
    Write-Output ("BACKUP {0} {1} {2}" -f $rec.backup_path, $rec.sha_backup, $rec.id)
}
exit 0
