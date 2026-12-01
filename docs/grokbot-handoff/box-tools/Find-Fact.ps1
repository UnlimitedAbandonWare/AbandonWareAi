# Grok Bot fact finder (R8): read-only file:line search under the demo-1 root.
# Usage: powershell -NoProfile -File C:\Users\nninn\grokbot-tools\Find-Fact.ps1 -Pattern 'regex' [-Include '*.java','*.yml'] [-Sub 'main\java'] [-Max 30]
param([Parameter(Mandatory=$true)][string]$Pattern,[string[]]$Include=@('*.java','*.js','*.ts','*.py','*.ps1','*.yml','*.yaml','*.properties','*.md','*.html','*.toml','*.bat'),[string]$Sub='',[int]$Max=30,[switch]$Literal)
[Console]::OutputEncoding = [Text.Encoding]::UTF8; $env:GIT_OPTIONAL_LOCKS = '0'
$root = 'C:\AbandonWare\demo-1\demo-1\src'
$base = if ($Sub) { Join-Path $root $Sub } else { $root }
$skip = '\\(\.git|build|node_modules|\.gradle|var|data|out|bin|agent-prompts|__pycache__|\.next)\\'
$files = Get-ChildItem -Path $base -Recurse -File -Include $Include -ErrorAction SilentlyContinue | Where-Object { $_.FullName -notmatch $skip -and $_.Name -notmatch '^\.env' -and $_.FullName -notmatch '\\\.secrets' }
$p = @{ Pattern = $Pattern; Encoding = 'UTF8' }; if ($Literal) { $p.SimpleMatch = $true }
$n = 0
foreach ($m in ($files | Select-String @p)) {
  $rel = $m.Path.Substring($root.Length + 1)
  $line = $m.Line.Trim(); if ($line.Length -gt 200) { $line = $line.Substring(0,200) + '...' }
  Write-Output ("{0}:{1}: {2}" -f $rel, $m.LineNumber, $line)
  $n++; if ($n -ge $Max) { Write-Output "... (Max $Max reached)"; break }
}
Write-Output ("HITS {0}  ROOT {1}  HEAD {2}" -f $n, $base, ((& 'F:\git\cmd\git.exe' -C $root rev-parse --short=8 HEAD) 2>$null))
