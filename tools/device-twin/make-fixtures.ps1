# device-twin audio fixtures — System.Speech ko-KR voice -> 16kHz/16bit/mono PCM wav.
# Chrome --use-file-for-fake-audio-capture REPEATS the file: every fixture pads
# >=200s of trailing silence so the utterance cannot re-fire inside a scenario run.
# Run: powershell -NoProfile -ExecutionPolicy Bypass -File tools\device-twin\make-fixtures.ps1
param(
  [string]$OutDir = "$PSScriptRoot\fixtures"
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,[System.Speech.AudioFormat.AudioChannel]::Mono)

function Write-TtsWav([string]$Path, [scriptblock]$Build) {
  $pb = New-Object System.Speech.Synthesis.PromptBuilder
  $pb.Culture = [Globalization.CultureInfo]'ko-KR'
  & $Build $pb | Out-Null
  $synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
  try {
    $ko = $synth.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -eq 'ko-KR' } | Select-Object -First 1
    if ($ko) { $synth.SelectVoice($ko.VoiceInfo.Name) }
    if (Test-Path $Path) { Remove-Item $Path -Force }
    $synth.SetOutputToWaveFile($Path, $fmt)
    $synth.Speak($pb)
    $synth.SetOutputToNull()
  } finally { $synth.Dispose() }
  Write-Host "wrote $Path ($([math]::Round((Get-Item $Path).Length/1KB)) KB)"
}

# silence.wav — 순수 무음 (수음 경로만 필요한 시나리오)
Write-TtsWav (Join-Path $OutDir 'silence.wav') { param($pb) $pb.AppendBreak([TimeSpan]::FromSeconds(240)) }

# nova-q.wav — 노바 호출 + 짧은 질문 (wake probe에서 확인된 어투 재사용)
Write-TtsWav (Join-Path $OutDir 'nova-q.wav') { param($pb)
  $pb.AppendText('노바, 면접 강점을 한 줄로 말해줘')
  $pb.AppendBreak([TimeSpan]::FromSeconds(240))
}

# devin.wav — 사진 호출어 단독 (스냅샷 경로만, LLM 호출 없음)
Write-TtsWav (Join-Path $OutDir 'devin.wav') { param($pb)
  $pb.AppendText('데빈')
  $pb.AppendBreak([TimeSpan]::FromSeconds(240))
}

# talk.wav — 호출어 없는 일반 발화 (전사 릴레이 경로 검증, LLM 호출 없음)
Write-TtsWav (Join-Path $OutDir 'talk.wav') { param($pb)
  $pb.AppendText('오늘 점심으로 김치찌개를 먹을까 합니다')
  $pb.AppendBreak([TimeSpan]::FromSeconds(240))
}

# luna.wav — 루나 호출어 단독
Write-TtsWav (Join-Path $OutDir 'luna.wav') { param($pb)
  $pb.AppendText('루나')
  $pb.AppendBreak([TimeSpan]::FromSeconds(240))
}

# nova-clean.wav — 노바 질문 후 25초 뒤 클린 종료 호출
Write-TtsWav (Join-Path $OutDir 'nova-clean.wav') { param($pb)
  $pb.AppendText('노바, 오늘 일정 한 줄로 정리해줘')
  $pb.AppendBreak([TimeSpan]::FromSeconds(25))
  $pb.AppendText('클린')
  $pb.AppendBreak([TimeSpan]::FromSeconds(210))
}

# wake-probe.wav — 후보 발음 여러 개. probe 시나리오가 확정 전사를 덤프해
# 어느 표현이 정확히 "노바" 토큰으로 들리는지 고른다.
Write-TtsWav (Join-Path $OutDir 'wake-probe.wav') { param($pb)
  $slow = New-Object System.Speech.Synthesis.PromptStyle([System.Speech.Synthesis.PromptRate]::ExtraSlow)
  $pb.AppendText('노바')
  $pb.AppendBreak([TimeSpan]::FromSeconds(7))
  $pb.StartStyle($slow); $pb.AppendText('노바'); $pb.EndStyle()
  $pb.AppendBreak([TimeSpan]::FromSeconds(7))
  $pb.AppendText('노바.')
  $pb.AppendBreak([TimeSpan]::FromSeconds(7))
  $pb.AppendText('네, 노바')
  $pb.AppendBreak([TimeSpan]::FromSeconds(7))
  $pb.AppendText('노바, 테스트입니다')
  $pb.AppendBreak([TimeSpan]::FromSeconds(200))
}
Write-Host "fixtures ready: $OutDir"
