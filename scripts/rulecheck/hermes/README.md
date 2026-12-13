# Hermes에서 로컬 설정 검사

저장소 루트에서 변경한 설정만 지정한다. 정적 Hypernova 탐지기와 같은 규칙을 사용하며,
설정값이나 수정 제안의 원문은 결과에 포함하지 않는다.

~~~powershell
python -X utf8 -B scripts/rulecheck/hypernova_param_monitor.py --files main/resources/application.yml
powershell -NoProfile -File scripts/rulecheck/rulecheck_hook.ps1 -Mode post-edit -Files scripts/rulecheck/core.py
~~~

JSON의 상태와 종료 코드를 함께 보존한다. 모니터는 PASS 또는 WARN에 0,
BLOCK에 1, 확인하지 못한 입력에 2를 반환한다. WARN이면 해당 줄의 호출 조건을 검토한다.
후속 작업에 넘길 때 검사 전후 지문과 원본 작업 ID를 함께 남긴다.

두 명령은 사용자가 실행하는 로컬 검사다. Hermes 설치, 서비스 등록, Git 훅 등록은 수행하지 않는다.
시맨틱 검토는 별도로 run.py에 --semantic을 지정한 경우에만 동작한다.
변경 전후 Java 보호 코드의 항목별 횟수만 루프백에 보내며 제안은 WARN으로 제한한다.
