param([int]$Port,[string]$Model,[int]$GpuIndex,[int]$Ctx=8192,[string]$Think='false',[string]$Prompt='',[string]$PromptId='default',[int]$MaxPredict=600)
Set-Content "$env:TEMP\rb_peak_$GpuIndex.txt" 0
$sampler = Start-Job -ScriptBlock { param($i) $peak=0; $end=(Get-Date).AddMinutes(6); while((Get-Date) -lt $end){ $v=[int](nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits -i $i); if($v -gt $peak){$peak=$v; Set-Content -Path "$env:TEMP\rb_peak_$i.txt" -Value $peak}; Start-Sleep -Milliseconds 400 } } -ArgumentList $GpuIndex
if (-not $Prompt) { $Prompt = 'Write a TypeScript function `mergeIntervals(xs: [number,number][]): [number,number][]` that merges overlapping intervals, plus 4 Jest test cases including edge cases. Code only.' }
$body = @{ model=$Model; prompt=$Prompt; stream=$false; think=($Think -eq 'true'); options=@{ num_ctx=$Ctx; temperature=0.2; num_predict=$MaxPredict } } | ConvertTo-Json -Depth 5
$t0=Get-Date
try { $res = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/generate" -Method Post -Body ([Text.Encoding]::UTF8.GetBytes($body)) -ContentType 'application/json' -TimeoutSec 600 } catch { "ERR $($_.Exception.Message)"; Stop-Job $sampler; exit 1 }
Start-Sleep 1; Stop-Job $sampler; Remove-Job $sampler -Force
$peak = [Math]::Max([int](Get-Content "$env:TEMP\rb_peak_$GpuIndex.txt" -Raw).Trim(), [int](nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits -i $GpuIndex))
$tps = if ($res.eval_duration) { [math]::Round($res.eval_count / ($res.eval_duration/1e9),1) } else { 0 }
$ps = Invoke-RestMethod "http://127.0.0.1:$Port/api/ps"
$m = $ps.models | ? { $_.name -eq $Model -or $_.model -eq $Model } | select -First 1
[pscustomobject]@{ model=$Model; port=$Port; gpu=$GpuIndex; prompt_id=$PromptId; num_ctx=$Ctx; eval_tokens=$res.eval_count; tok_s=$tps; prompt_tok_s= if($res.prompt_eval_duration){[math]::Round($res.prompt_eval_count/($res.prompt_eval_duration/1e9),1)}else{0}; load_s=[math]::Round($res.load_duration/1e9,1); wall_s=[math]::Round(((Get-Date)-$t0).TotalSeconds,1); peak_vram_mib=$peak; size_vram_gb=[math]::Round($m.size_vram/1GB,2); size_gb=[math]::Round($m.size/1GB,2); at=(Get-Date -Format s) } | ConvertTo-Json -Compress