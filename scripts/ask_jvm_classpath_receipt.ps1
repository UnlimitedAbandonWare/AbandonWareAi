#Requires -Version 5.1
# plan4: JVM ClassNotFound/NoClassDefFound stderr 결속 receipt 도우미.
# stderr에서 예외 종류·클래스명·줄번호·cause 여부 토큰만 추출하고, classpath manifest는
# basename 토큰으로만 환원한다. 스택 원문·실행 인자 원문·환경변수·절대경로는 저장하지 않는다.
# verdict: LINKED(클래스명 추출+결속) / UNKNOWN(토큰 없음=정상 종료 조건) /
#          MISMATCH(외부 NCDF와 cause CNF의 클래스가 다름).
param(
    [string]$ErrLogPath = "",
    [string]$ErrText = "",
    [string]$ClasspathManifestPath = "",
    [string]$OutPath = "",
    [int]$ListenerPid = 0,
    [string]$RunId = "",
    [string]$Root = ""
)

function ConvertFrom-AwxCnfToken {
    # stderr 한 줄에서 예외 토큰만 추출한다. 원문 라인은 반환하지 않는다.
    param([string]$Line, [int]$LineNumber)

    $m = [regex]::Match($Line, '(ClassNotFoundException|NoClassDefFoundError)\s*:\s*(?:wrong name:\s*)?([A-Za-z_$][\w$]*(?:[./][A-Za-z_$][\w$]*)*)')
    if (-not $m.Success) {
        return $null
    }
    return [ordered]@{
        line = $LineNumber
        kind = if ($m.Groups[1].Value -eq 'ClassNotFoundException') { 'ClassNotFound' } else { 'NoClassDefFound' }
        className = ($m.Groups[2].Value -replace '/', '.')
        causedBy = [bool]($Line -match '^\s*Caused by:')
    }
}

function Get-AwxCnfClasspathTokens {
    # manifest의 각 항목을 basename으로만 환원한다. 경로 원문은 결과에 남기지 않는다.
    param([string]$ManifestPath)

    $tokens = @()
    if (-not $ManifestPath -or -not (Test-Path -LiteralPath $ManifestPath -PathType Leaf)) {
        return $tokens
    }
    $raw = [IO.File]::ReadAllText($ManifestPath)
    foreach ($entry in ($raw -split "[`r`n;]+")) {
        $entry = $entry.Trim().Trim('"')
        if (-not $entry -or $entry.Length -gt 400) { continue }
        if ($entry -match '[%$]') { continue }
        $name = [IO.Path]::GetFileName($entry.TrimEnd('\'))
        if (-not $name -or $name -match '^[A-Za-z]:') { continue }
        if ($tokens -notcontains $name) {
            $tokens += $name
        }
        if ($tokens.Count -ge 50) { break }
    }
    return $tokens
}

function Get-AwxCnfSourceHint {
    # 결속된 클래스명 -> repo 상대 소스 경로 추정. 최상위 클래스 파일만 본다.
    param([string]$ClassName, [string]$Root)

    if (-not $ClassName -or -not $Root) {
        return "UNKNOWN"
    }
    $top = ($ClassName -split '\$')[0] -replace '\.', '/'
    $candidate = "main/java/$top.java"
    $local = Join-Path $Root ($candidate -replace '/', '\')
    if (Test-Path -LiteralPath $local -PathType Leaf) {
        return $candidate
    }
    return "UNKNOWN"
}

function New-AwxJvmClassFailureReceipt {
    param(
        [string]$StderrText = "",
        [string]$ErrLogPath = "",
        [string]$ClasspathManifestPath = "",
        [int]$ListenerPid = 0,
        [string]$RunId = "",
        [string]$Root = ""
    )

    $text = $StderrText
    $stderrReadable = $true
    if ([string]::IsNullOrEmpty($text) -and $ErrLogPath) {
        if (Test-Path -LiteralPath $ErrLogPath -PathType Leaf) {
            try {
                # 라이브 프로세스가 쓰는 중인 로그도 읽을 수 있게 공유 읽기로 연다.
                $fs = New-Object System.IO.FileStream($ErrLogPath, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
                try {
                    $sr = New-Object System.IO.StreamReader($fs)
                    $text = $sr.ReadToEnd()
                } finally {
                    if ($null -ne $sr) { $sr.Dispose() } else { $fs.Dispose() }
                }
            } catch {
                $stderrReadable = $false
            }
        } else {
            $stderrReadable = $false
        }
    }

    $tokens = @()
    $lineNo = 0
    foreach ($line in ($text -split "`r?`n")) {
        $lineNo++
        if ($tokens.Count -ge 8) { break }
        $tok = ConvertFrom-AwxCnfToken -Line $line -LineNumber $lineNo
        if ($null -ne $tok) {
            $tokens += $tok
        }
    }

    $cnf = @($tokens | Where-Object { $_.kind -eq 'ClassNotFound' -and $_.className })
    $ncdf = @($tokens | Where-Object { $_.kind -eq 'NoClassDefFound' -and $_.className })

    $verdict = "UNKNOWN"
    $reason = "no-class-failure-token"
    $className = ""
    $exceptionKind = ""
    if ($tokens.Count -gt 0) {
        $exceptionKind = [string]$tokens[0].kind
        $causedCnf = @($cnf | Where-Object { $_.causedBy })
        if ($causedCnf.Count -gt 0) {
            $className = [string]$causedCnf[0].className
        } elseif ($cnf.Count -gt 0) {
            $className = [string]$cnf[0].className
        } elseif ($ncdf.Count -gt 0) {
            $className = [string]$ncdf[0].className
        }
        if ($className) {
            if ($ncdf.Count -gt 0 -and $cnf.Count -gt 0 -and
                [string]$ncdf[0].className -cne $className) {
                $verdict = "MISMATCH"
                $reason = "outer-ncdf-vs-caused-cnf-differ"
            } else {
                $verdict = "LINKED"
                $reason = "class-failure-token-bound"
            }
        } else {
            $reason = "class-token-without-name"
        }
    } elseif (-not $stderrReadable) {
        $reason = "stderr-unavailable"
    }

    $detectedAtKst = [TimeZoneInfo]::ConvertTimeBySystemTimeZoneId(
        [DateTime]::UtcNow, 'Korea Standard Time').ToString("yyyy-MM-dd'T'HH:mm:ss'KST'")

    return [ordered]@{
        schemaVersion = "awx.jvm_class_failure_receipt.v1"
        runId = $RunId
        detectedAtKst = $detectedAtKst
        listenerPid = if ($ListenerPid -gt 0) { $ListenerPid } else { $null }
        className = $className
        exceptionKind = $exceptionKind
        stderrTokens = @($tokens | Select-Object -First 8)
        classpathTokens = @(Get-AwxCnfClasspathTokens -ManifestPath $ClasspathManifestPath)
        sourceHint = (Get-AwxCnfSourceHint -ClassName $className -Root $Root)
        verdict = $verdict
        reason = $reason
    }
}

if ($MyInvocation.InvocationName -ne '.') {
    # 단독 실행: stderr 로그/manifest를 읽어 receipt JSON만 출력·저장한다 (라이브 변경 없음).
    $receipt = New-AwxJvmClassFailureReceipt `
        -StderrText $ErrText `
        -ErrLogPath $ErrLogPath `
        -ClasspathManifestPath $ClasspathManifestPath `
        -ListenerPid $ListenerPid `
        -RunId $RunId `
        -Root $Root
    $json = $receipt | ConvertTo-Json -Depth 8 -Compress
    if ($OutPath) {
        $outDir = Split-Path -Parent $OutPath
        if ($outDir) {
            New-Item -ItemType Directory -Force -Path $outDir | Out-Null
        }
        [IO.File]::WriteAllText($OutPath, $json, (New-Object System.Text.UTF8Encoding($false)))
    }
    [Console]::Out.WriteLine($json)
    exit 0
}
