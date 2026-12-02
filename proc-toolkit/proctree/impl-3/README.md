# proctree impl-3

PID/PPID 트리 분석. 부모->자식 간선에 **Kahn 위상정렬**을 적용하고
제거되지 않은 노드를 부모-자식 루프(`in_cycle`, PID 재사용 간선 포함)로
표시한다. `residual_count` 는 같은 `name` 을 가진 leftover/orphan 레코드
수다. fixture `orphans` 도 findings 행에 포함한다.

## 사용

```
python -B run.py --case <crash|zombie|timeout|permission|schema> \
    --fixture <path> --out <dir> --timeout-ms 800
python -B run.py --live --out <dir>   # 선택(psutil, 읽기 전용)
```

`<out>/result.json` 출력. 케이스 처리는 exit 0.

## 에러 분류 규칙

- `crash` — dict 인데 pid/name 이 없거나 null (naive 인덱싱 시 raise)
- `schema` — 레코드가 dict 가 아니거나 필드 타입이 틀림
- `timeout` — fixture `hang_ms` > `--timeout-ms` (실제로 기다리지 않음)
- `permission` — fixture `access_denied_pids` (denied pid 도 findings 에 보고)
- `zombie` — orphan/leftover pid, 또는 죽은 pid 가 local_port 점유
