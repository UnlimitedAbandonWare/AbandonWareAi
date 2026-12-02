# Rule Breaker: GPU-pinned Ollama instances (does NOT touch the default 11434 instance)
# Usage: powershell -NoProfile -File start-ollama-gpu.ps1 -Role positive|neutral
param([ValidateSet('positive','neutral')][string]$Role)
$cfg = @{
  positive = @{ Uuid='GPU-3d34d77c-1173-6bc7-a96d-c2d9b7c4e670'; Port=11437; Ctx=16384; Overhead=1610612736 }  # RTX 3060 (display) keep >=2GB free
  neutral  = @{ Uuid='GPU-4032bebe-fd12-b9cb-77fa-d4ac53a0e586'; Port=11438; Ctx=65536; Overhead=2147483648 }  # RTX 3090 keep peak <= ~21GB
}[$Role]
$listening = netstat -ano | Select-String ":$($cfg.Port)\s+.*LISTENING"
if ($listening) { "already listening on $($cfg.Port)"; exit 0 }
$env:CUDA_VISIBLE_DEVICES = $cfg.Uuid
$env:OLLAMA_HOST = "127.0.0.1:$($cfg.Port)"
$env:OLLAMA_FLASH_ATTENTION = '1'
$env:OLLAMA_VULKAN = '0'           # 0.32.x also enumerates Vulkan devices, which ignore CUDA_VISIBLE_DEVICES
$env:GGML_VK_VISIBLE_DEVICES = '-1'
$env:OLLAMA_KV_CACHE_TYPE = 'q8_0'
$env:OLLAMA_NUM_PARALLEL = '1'
$env:OLLAMA_MAX_LOADED_MODELS = '1'
$env:OLLAMA_CONTEXT_LENGTH = "$($cfg.Ctx)"
$env:OLLAMA_KEEP_ALIVE = '10m'   # host commit memory is tight on this PC (CUDA_Host alloc failure seen 08:02)
$env:OLLAMA_GPU_OVERHEAD = "$($cfg.Overhead)"
$env:OLLAMA_MAX_QUEUE = '16'
$log = Join-Path $PSScriptRoot "..\var\logs\ollama-$Role.log"
Start-Process -WindowStyle Hidden -FilePath 'ollama' -ArgumentList 'serve' -RedirectStandardError $log -RedirectStandardOutput "$log.out"
"started $Role on $($cfg.Port) pinned to $($cfg.Uuid)"