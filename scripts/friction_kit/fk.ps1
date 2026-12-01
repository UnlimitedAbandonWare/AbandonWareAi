# fk.ps1 ? friction_kit �� �� ���� (Grok Bot 2026-10-11)
#   fk check <brief>   : ��� �� ��ħ �˻� (GO / QUEUED_BEHIND, exit 0/3)
#   fk send <brief>    : ���� ��Ʈ (����+����+�ߺ� �˻� �� Ŭ����+SENT.jsonl, exit 0/3)
#   fk map             : ���� PASTE_* ������ ��ħ ���� (BRIEF_MAP.md/json)
#   fk replay          : ���� 07�ú��� 8�ð� �α� ��� �� ���ؼ� ����
#   fk compare         : ���� ������ ���ؼ� vs �ֽ� ���ؼ� �� (���� ȿ��)
param([Parameter(Position=0)][ValidateSet('check','send','map','replay','compare')][string]$Cmd='replay',[Parameter(Position=1)][string]$Arg='',[Parameter(ValueFromRemainingArguments)][string[]]$Rest=@())
$root='C:\AbandonWare\demo-1\demo-1\src'; $kit=Join-Path $root 'scripts\friction_kit'; $env:PYTHONIOENCODING='utf-8'
Push-Location $root
try{
 switch($Cmd){
  'check'  { if(-not $Arg){ 'usage: fk check <brief path>'; exit 2 }; python -B (Join-Path $kit 'brief_preflight.py') $Arg; exit $LASTEXITCODE }
  'send'   { if(-not $Arg){ 'usage: fk send <brief path> [--again] [--order a,b,c]'; exit 2 }; python -B (Join-Path $kit 'brief_send.py') $Arg @Rest; exit $LASTEXITCODE }
  'map'    { python -B (Join-Path $root 'scripts\brief_overlap_map.py') @Rest; exit $LASTEXITCODE }
  'replay' { python -B (Join-Path $kit 'friction_replay.py') }
  'compare'{ $b=Get-ChildItem (Join-Path $root 'var\friction-replay') -Filter 'baseline-*.json' | Sort LastWriteTime
             if($b.Count -lt 2){ "���ؼ� $($b.Count)�� ? ���� �� 'fk replay'�� �� �� �� ��������"; break }
             $a=Get-Content $b[0].FullName -Raw -Encoding utf8 | ConvertFrom-Json; $z=Get-Content $b[-1].FullName -Raw -Encoding utf8 | ConvertFrom-Json
             "{0,-14}{1,10}{2,10}" -f '�׸�',$b[0].BaseName.Substring(9),$b[-1].BaseName.Substring(9)
             "{0,-14}{1,10}{2,10}" -f 'fails',$a.failTotal,$z.failTotal
             "{0,-14}{1,10}{2,10}" -f 'lease',$a.fails.lease,$z.fails.lease
             "{0,-14}{1,10}{2,10}" -f 'gaps>=15m',$a.gaps.count,$z.gaps.count
             "{0,-14}{1,10}{2,10}" -f 'barrier',$a.fails.barrier,$z.fails.barrier }
 }
} finally { Pop-Location }
