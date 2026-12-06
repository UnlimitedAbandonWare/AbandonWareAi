# 13. OS 비정상 재부팅(`2026-12-05 16:41:06 KST`) 감지·복구 및 추가 인과 영수증

## 1. 재부팅 충격 실측 결과 (`16:50 KST` 진단)
- **Windows 마지막 부팅 시각(`LastBootUpTime`)**: `2026-12-05T16:41:06.5000000+09:00`
- **전원 차단 손상 발견 (`CC-07`)**:
  - `var/central-coord/state.json` (29,529 bytes) 전체가 `\x00` NUL 바이트로 초기화된 NTFS 전원 차단 손상(`state-corrupt:JSONDecodeError`) 발생.
  - **인과 추적 (`CC-07`)**: `scripts/central_exec_coordinator.py:313-319`의 `Store.save()`가 임시 파일 기록(`tmp.write_text(...)`) 후 `os.fsync()` 없이 `os.replace(tmp, self.state_path)`를 호출함 → 전원 차단 시 NTFS MFT 메타데이터(파일 크기 29,529B)만 반영되고 데이터 클러스터는 디스크에 플러시되지 않아 NUL 바이트 파일 잔존(반면 `flush()+os.fsync()`를 수행한 `scripts/task_completion_gate.py:88-90` 및 본 세션 생성 파일 24개는 손상 `0건` 확인).
  - 이로 인해 부팅 직후 기동된 `agy-5f92dfe3d6ea7d911ac58164` 감독기가 `16:52:22 KST`에 `status=ERROR`로 정지했던 현상까지 정확히 규명됨.
- **런타임 및 함대 중단 상태**:
  - `Caddy` (`PID 13496`) 및 `dev` (`18190`, `PID 3396`)는 생존했으나, 메인 운영 서버 `main` (`18180`, 구 `PID 2760`)은 `alive=false` (`HTTP DOWN`) 상태.
  - 함대 매니페스트 2건(`agy-e310ed718d46b6eb64c47555`, `agy-5f92dfe3d6ea7d911ac58164`) 모두 감독기 중단(`supervisorRunning=false`) 및 재부팅 전 기동된 유령 `running` PID 보유.

## 2. 수행한 비파괴 복구 및 검증 영수증 (`16:53~16:55 KST`)
1. **`var/central-coord/state.json` 무손실 복구**:
   - 손상 원본을 `var/central-coord/state.json.nul-postboot-20261205.bak`으로 비파괴 보존.
   - 재부팅 직전(`16:14 KST`) 스냅샷에서 `verifyQueue` **22건 전량 복원**, `f.flush() + os.fsync(f.fileno()) + os.replace()` 순서로 원자적 저장 완료 → `central_exec_coordinator.py reap-stale` `status=ok` 정상화.
2. **메인 `18180` 운영 서버 및 공개 `/chat` 복구**:
   - `agy_turn_cockpit(focus="eye:server-guard:18180", check_live=true)` → `ALLOW_RESTART` 확인(`caddy.exe` 재시작 금지 준수).
   - `python -B run/g2-runtime/manage.py ensure` 실행 → `main` `PID 30908` (`boot-b1f6f15f5a2c64757bac`, `alive=true, ready=true`) 기동 완료.
   - 로컬 `http://127.0.0.1:18180/chat` **`HTTP 200 (34,215B)`** 및 공개 `https://abandonwareai.kro.kr/chat` **`HTTP 200 (34,215B, TLS_READY)`** 실측 확인.
3. **기존 실행 ID 보존 감독기 재가동 (`Zero Duplicate Fleet`)**:
   - 새 매니페스트(`agy-fba4c229...`)를 중복 생성하지 않고 기존 `agy-e310ed718d46b6eb64c47555.fleet-progress.json`과 선행 `agy-5f92dfe3d6ea7d911ac58164.fleet-progress.json`에 동일 설정으로 감독기 재연결(`handoff=supervisor-requested`).
   - `agy_fleet_pulse` 재확인 결과 두 매니페스트 모두 **`supervisorRunning=true`** 복구 완료, 재부팅 전 유령 PID 4건 자동 정합화(`running: 5 -> 1`, `registered: 10, pending: 5` 보존).
4. **산출물 및 테스트 무결성 재확인**:
   - 기작성 파일 24개 전수 NUL 바이트·JSON 파싱 검사 **오류 `0건`**, `pytest scripts/randomness_refinement/test_engine.py` **`12/12 PASS`**.
   - `SOL #3`의 `fixed_core` 패치 명세(`central_exec_coordinator.py`)에 `Store.save()` `os.fsync()` 의무화 및 `Store.load()` NUL 헤더 자동 격리 요건(`CC-07`) 추가 반영.
