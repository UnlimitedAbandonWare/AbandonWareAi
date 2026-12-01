# 커밋·배포 전 확인할 경계

이 문서는 2026-11-13에 확인한 로컬 작업 사본과 TLS 사전검사 문제를 설명한다. 아래의 로컬 검증 통과는 GitHub 업로드, 새 애플리케이션 빌드 또는 운영 배포 성공을 의미하지 않는다.

## 테스트 사본은 작업 파일과 독립시킨다

과거 테스트 실행 기록에서 임시 사본에 Gradle 파일이 없자, 프로젝트 최상위 파일을 하드링크로 연결하고 디렉터리를 정션으로 연결한 작업이 확인됐다. 테스트 이후 연결이 남아 README와 Gradle 입력이 원본과 같은 파일 식별자를 공유했다. 이 상태에서 입력 봉인 단계가 `hardlink-target`으로 실패했다. 실패 위치는 Gradle 실행이나 GitHub 인증보다 앞선다.

[입력 봉인](../scripts/coop_verify.py#L334)은 [체크포인트의 파일 연결 검사](../scripts/codex_work_checkpoint.py#L309)를 사용한다. 보호 검사가 이 상태를 거부하는 것은 정상이다. 소스·설정·래퍼 파일을 하드링크로 공유하거나 `.git`, `main`, `tools`를 원본으로 연결한 테스트 사본에서는 작업하지 않는다.

필요한 파일만 일반 복사하고, 복사본을 수정하기 전에 `os.path.samefile(original, fixture)`가 `False`인지 확인한다. 기존 [Git 테스트 사본 구성](../scripts/test_git_ship_easy.py#L350)은 작업 파일을 `shutil.copy2`로 복사하는 참고 구현이다. Git 객체 저장소의 하드링크 재사용과 수정 가능한 작업 파일의 하드링크는 구분해야 한다.

이번 복구에서는 임시 폴더 쪽의 식별자가 확인된 파일 연결 93개와 정션 53개를 정리했다. 원본 파일·디렉터리는 유지했고, 선택한 README·Gradle 입력 7개의 내용 해시도 유지했다. 원본 대응을 확인하지 못한 과거 항목 30개와 독립적인 테스트 스크립트 디렉터리는 보존했다. 해당 임시 폴더는 활성 테스트 사본으로 재사용하지 않는다. 비밀 파일의 내용은 읽지 않았으며, 비밀번호나 인증 설정을 변경하지 않았다.

## 비밀번호는 실제 실행과 같은 값으로 검사한다

[TLS 사전검사](../scripts/domain_public_https_preflight.ps1#L39)의 환경변수 읽기 함수는 경로·플래그의 앞뒤 공백을 제거한다. 이 처리가 두 TLS 비밀번호에도 적용되어 Java가 읽는 원래 문자열과 검사 입력이 달라졌다.

`SERVER_SSL_KEY_STORE_PASSWORD`와 `SERVER_SSL_KEY_PASSWORD` 호출에만 `-PreserveWhitespace`를 사용한다. 경로·플래그의 기존 trim, 미설정 값의 빈 문자열 처리, 공백만 있는 선택적 키 비밀번호 처리, 대소문자를 구분하는 비교는 유지한다. 비밀번호를 새로 설정하거나 명령줄 인자로 전달할 필요는 없다.

회귀 검증:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/domain_public_https_preflight_tests.ps1
python -B -m unittest scripts.test_checkpoint_windows_links -v
```

[비밀번호 회귀 검사](../scripts/domain_public_https_preflight_tests.ps1#L26)는 실제 함수와 호출부·분기식을 AST에서 추출하되, 환경변수 이름만 합성 이름으로 바꾼다. 앞뒤 공백 차이, 같은 공백 포함 값, 대소문자 차이, 미설정 키, 공백만 있는 키의 다섯 사례를 검사한다. 기존 코드는 2/5, 수정 후는 5/5였다. 별도 합성 PKCS#12 검사에서도 공백 포함 비밀번호로 인증서 가져오기가 성공했고 잘못된 비밀번호는 거부됐다. 이는 생성한 테스트 인증서에 대한 증거이며 실제 운영 인증서 검증은 아니다.

## 인증 실패는 발생 단계별로 판정한다

| 단계 | 확인 대상 | 다른 단계의 성공으로 대신할 수 없는 증거 |
|---|---|---|
| 로컬 입력 검사 | 파일 식별자, 링크 수, 작업 소유권 | GitHub 로그인은 하드링크 상태를 바꾸지 않는다. |
| 로컬 커밋 | 선택 파일, 비밀 검사, 인덱스, 커밋 메시지 | 커밋 예행연습은 실제 커밋이나 push가 아니다. |
| GitHub 전송 | 원격 대상, 승인 범위, Git 인증 결과 | 애플리케이션 관리자 비밀번호와 별개다. |
| TLS 기동 | 키 저장소, 비밀번호 입력 보존, 인증서와 도메인 | 공개 페이지의 HTTP 200만으로 새 TLS 설정을 검증할 수 없다. |
| 애플리케이션 실행 | 새 빌드, 실행 프로세스, 주 화면 요청 | 기존 서버 응답은 변경된 소스의 배포 증거가 아니다. |

로컬 커밋 준비는 기존 [커밋 진입점](../scripts/agent_git_vibe_commit.py#L2)의 `--dry-run`으로 확인한다. 파일은 이 작업에서 소유한 경로만 명시하고, 기존 인덱스 항목은 보존한다. `--dry-run` 결과의 `deferred`가 비어 있어야 다음 단계의 후보가 된다. 실제 커밋·게시·배포 권한은 별도로 적용된다.

```powershell
python -B scripts/agent_git_vibe_commit.py --repo . `
  --path scripts/domain_public_https_preflight.ps1 `
  --path scripts/domain_public_https_preflight_tests.ps1 `
  --path docs/COMMIT_DEPLOY_WORKFLOW.md `
  --message-file <Reason-Verify-Constraint를-작성한-UTF8-파일> `
  --dry-run --preserve-foreign-staged
```

현재 로컬 커밋 예행연습은 통과했다. 새 애플리케이션 배포는 아직 검증되지 않았다. 현재 작업 사본에서 추적 중인 `FactVerifierService.java`, `HybridRetriever.java`, 문서 등급 레지스트리와 위키 인덱스가 없다는 별도 장애가 확인됐다. 복구할 기준본과 소유권을 확인한 뒤, 기존 빌드·배포 경로로 새 산출물과 실행 요청을 연결해 검증해야 한다. 누락 파일을 임의로 복원하거나 보안·입력 보호 검사를 완화해 통과시키지 않는다.
