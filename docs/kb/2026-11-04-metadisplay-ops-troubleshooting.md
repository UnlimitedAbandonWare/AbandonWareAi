---
title: Meta Ray-Ban Display 운영 표 — 네트워크 경로(폰 BT 테더)와 지연, 배터리·충전 LED, 화면 꺼짐(20s dim/25s sleep)·재연결, receiver 오류→증상→조치 문제해결 (2026-11-04)
verified_at: 2026-11-04
review_by: 2027-02-02
importance: high
device: Meta Display
triggers: [meta display ops, MRBD 운영, MRBD 문제해결, meta display troubleshooting, 배터리, battery 6 hours, charging case LED, bluetooth 5.3, Wi-Fi 6, BT tether, 폰 블루투스 경유, 지연, latency, 화면 꺼짐, display sleep, dim 20s, 재연결, reconnect, RECONNECTING, lens_link_expired, reconnect_from_phone, pairing, 페어링, force restart, 강제 재시작, 백오프, exponential backoff, Meta AI app]
sources:
  - url: https://www.ray-ban.com/usa/l/discover-meta-ray-ban-display
    note: 공식 제품 사양 — 600×600·Wi-Fi 6·BT 5.3·배터리 6h/case +24h·band 18h·iOS15.2+/Android10+ (검색 인용 2026-11-04, T1)
  - url: https://www.meta.com/help/ai-glasses/1116302600085081/
    note: 공식 도움말 — 안경 최대 6h·케이스 추가 24h·밴드 별도 배터리 (본문 페치 2026-11-04, T1)
  - url: https://www.meta.com/help/ai-glasses/1092014862992659/
    note: 공식 도움말 — 케이스 충전 절차·내/외부 LED 의미(녹>95%·주황·적색 점멸=충전 오류) (본문 페치 2026-11-04, T1)
  - url: https://www.tomsguide.com/computing/smart-glasses/meta-ray-ban-display-review
    note: 실기 리뷰 — 안경 248mAh·밴드 134mAh/18h·혼합사용 6h 명세, 스트리밍 시 소모 가속 체감 (검색 인용 2026-11-04, T3)
  - url: https://www.uploadvr.com/meta-ray-ban-display-review/
    note: 실기 리뷰 — 인터넷이 폰 BT 경유라 지연·영상통화 픽셀화/끊김 관측 (형제 KB 인용+검색 2026-11-04, T3)
  - url: https://www.ray-ban.com/usa/c/frequently-asked-questions-meta-ray-ban-display
    note: 공식 FAQ — Meta AI 앱 필수·페어링 절차(케이스 파란 LED)·Wi-Fi 필요 구간·2손가락 더블탭 깨우기/잠들기 (본문 페치 2026-11-04, T1)
  - url: https://www.meta.com/help/ai-glasses/642437007866653/
    note: 공식 도움말 — BT 연결 오류 조치(거리·앞주머니·다른 BT 해제), Android 통화/라이브스트림은 Wi-Fi 켜고 VPN·핫스팟 끄기, Pixel Android14 잠금 우회 (본문 페치 2026-11-04, T1)
  - url: https://www.meta.com/help/ai-glasses/852077233025627/
    note: 공식 도움말 — 페어링 실패 체크(앱 최신·BT·Wi-Fi·1h 충전·45s 대기·앱에서 시작·흰 LED 점멸 시 강제 재시작) (본문 페치 2026-11-04, T1)
  - url: https://www.meta.com/help/ai-glasses/905490264519056/
    note: 공식 도움말 — 재시작/강제 재시작 절차·재연결 수 분 소요·그래도 안 되면 페어링 해제+BT 목록 삭제 후 재페어링 (본문 페치 2026-11-04, T1)
  - url: https://www.meta.com/help/ai-glasses/2459826397825392/
    note: 공식 도움말 — MRBD 전용 강제 재시작(캡처 버튼+전원, 빨간 LED, ~17s)·공장 초기화는 최후 (검색 인용 2026-11-04, T1)
  - url: https://wearables.developer.meta.com/docs/develop/dat/display-android/
    note: 공식 DAT — 화면 20s 무활동 dim·25s sleep, sleep은 세션 종료 아님, DisplayState/DisplayError 분류 (검색 인용 2026-11-04, T1)
  - url: https://wearables.developer.meta.com/docs/develop/webapps/build/
    note: 공식 Build 가이드 — 웹앱은 공개 HTTPS URL 필요·Meta AI 앱에 등록 (형제 KB 인용 2026-11-04, T1)
---

# Meta Ray-Ban Display(MRBD) 운영·문제해결 표 (한 장)

대상: `main/resources/static/assets/display/meta/` 렌즈 페이지와 폰 생산자(`assets/display/` app.js)를 포함한 MRBD 운영 경로. G2(576×288 흑백, BLE)와 수치·경로를 섞지 않는다(사용자 확정 T0 — 이 문장이 G2의 유일한 등장). 하드웨어·receiver 계약은 `2026-11-04-metadisplay-spec-receiver.md`, 렌더는 `2026-11-04-metadisplay-render-guidelines.md`, 입력·자막은 `2026-11-04-metadisplay-input-subtitle.md` 참조 — 여기서는 **네트워크·지연·배터리·꺼짐/재연결·문제해결 표**만 다룬다.

## 1. 연결 경로 (공식 + 이 리포 실측)

| 구간 | 매체 | 근거 |
|---|---|---|
| 안경 ↔ 휴대폰(Meta AI 앱) | Bluetooth 5.3 (데이터·제어 전부) | [1][5][6] |
| 안경 ↔ 인터넷 | **폰 BT 경유**가 기본 — 안경 자체 셀룰러 없음. Wi-Fi 6는 Meta AI·미디어 임포트·업데이트 전용 | [1][5][6] |
| 안경 웹앱 ↔ 우리 서버 | 안경 브라우저 → 공개 HTTPS URL → 서버. Meta AI 앱의 Display 설정(Web apps → Add a web app)에 URL 등록 필요 | [12] + spec-receiver §4 |
| 폰 생산자 ↔ 서버 | `/api/assist/display/relay/*` 폴링 + `/lens/link` 토큰 발급 | repo |
| Neural Band ↔ 안경 | BT 5.2 (밴드 자체 배터리) | [1][4] |

- UploadVR 실측: 인터넷 전체가 폰 BT를 거치므로 느림 — 영상통화 픽셀화·버벅임 반복 관측 [5]. 텍스트 힌트 동기(이 리포 용도)에는 충분하나 **고대역 스트림 가정 금지**.
- Wi-Fi 없이도 캡처·일부 음성 제어 가능. Meta AI·임포트·업데이트는 Wi-Fi 필요 [6].
- 지원 OS: iOS 15.2+/Android 10+ (제품 페이지 [1]; FAQ는 iOS 14.4+ 표기 — 최신 제품 페이지 우선).

## 2. 지연·타임아웃 예산

| 단계 | 값 | 근거 |
|---|---|---|
| 안경 렌즈 페이지 POST 타임아웃 | **4s** — fetch AbortController 및 XHR `timeout=4000` | receiver.js:71-72,153,159 |
| 폴링 실패 시 재시도 | 지수 백오프 `retry=min(30000, retry*2)`, 시작 1s → 상한 30s | receiver.js:94,230 |
| Retry-After 존중 | 429/503 응답 헤더 파싱해 `retryNotBefore` 적용 | receiver.js:114-136,230 |
| 패널 표시 갱신 | 하드웨어 90Hz/콘텐츠 30Hz — 텍스트 폴링 주기와 무관 | [1]·spec-receiver |
| 강제 재시작 후 Meta AI 재연결 | 수 분 소요 가능 — 공식이 "a few minutes" 안내 | [9][10] |

- 렌즈 응답이 늦는다고 곧바로 연결 단절로 보지 않는다: `lens_producer_waiting`(생산자 대기)은 503으로 오며 상태줄은 `Waiting for Fold6 producer…` (receiver.js:227,428).
- 폰↔서버 지연은 별도 구간 — 안경은 폰을 거치지 않고 서버 HTTPS를 직접 폴링하므로, "안경 표시 느림"의 원인이 (a) 안경↔서버 HTTPS, (b) 폰↔서버 릴레이, (c) 안경↔폰 BT인지 분리해 진단한다.

## 3. 배터리·충전 (공식)

| 항목 | 값 | 근거 |
|---|---|---|
| 안경 배터리 | 248mAh(960mWh), **mixed-use 최대 6h** | [1][4] |
| 충전 케이스 | 완충 시 **+24h** 추가 사용 | [2][3] |
| Neural Band | 134mAh, 최대 18h | [1][4] |
| 안경 충전 LED(케이스 내부) | 녹>95% / 주황 20–95% / 주황 점멸<20% / **적색 점멸=충전 오류**(액체·고온) | [3] |
| 케이스 LED(외부) | 녹>75% / 주황 20–75% / 주황 점멸<20% / 적색 점멸=충전 오류 | [3] |
| 페어링 LED | 케이스 파란 점멸=페어링 모드(뒷면 버튼 5s), 안경 흰 점멸=페어링 진행 | [6][8] |

- 실기 체감 주의: 스트리밍·통화 등 지속 사용 시 명세 6h보다 빨리 소모(Tom's Guide: 팟캐스트 ~1.5h에 40% 관측) [4]. 힌트 폴링 운영도 지속 폴링이므로 장시간 세션은 배터리 여유를 확보한다.

## 4. 화면 꺼짐·슬립·재연결

- **화면 수명(공식 DAT)**: 무활동 20s dim, 25s sleep — *sleep은 세션 종료가 아님*. 깨우면 이전 콘텐츠 복원 또는 새 뷰 전송 [11].
- **수동 깨우기/잠들기**: 터치패드 2손가락 더블탭 [6].
- **페이지 수명(우리 렌즈)**: `visibilitychange` hidden → `receiver.pause()` / visible → `receiver.start()` (receiver.js:656,769). `online` 이벤트 → pause+start로 즉시 재폴링 (:657,770). `pagehide` → dispose (:658,771). `pageshow` persisted(bfcache) → `location.reload()` (:659,772).
- **끊김 표시**: 폴링 실패 시 `connection='RECONNECTING'` + 상태줄 `Connecting…`, `reconnects++` 카운트 (:94,226-230,432). 오류 코드: `network|timeout|http_NNN|contract|unsupported|lens_link_expired|lens_link_denied` (:227).
- **종단 상태**: 토큰 무효/생산자 없음이 terminal이면 `DISCONNECTED` + `action='reconnect_from_phone'` — 상태줄이 폰 재연결 유도로 바뀌고 힌트·자막 상태를 비운다 (:226-230,428).
- **렌즈 링크 수명**: `/lens/link` 토큰 = 32바이트 hex(64자), `expiresAt = now + 43_200_000`(12h) — 만료·미등록 시 `404 lens_link_expired`, 거부 시 `403 lens_link_denied` (controller:328,343-344,355-364). sticky 링크 활성화 시 만료 grant는 스토어에서 재조회(:338-339).
- **폰 측 재연결(공식)**: 재시작 후 자동 재연결(수 분). 안 되면 Meta AI 앱에서 페어링 해제 + 폰 BT 목록 삭제 + 재페어링 [9].

## 5. 문제해결 표 (증상 → 확인 → 조치)

| 증상 | 먼저 확인 | 조치 |
|---|---|---|
| 안경이 앱과 연결 안 됨 | 폰 BT·Wi-Fi 켜짐, 앱 최신, 안경 1h+ 충전 | 안경 가까이·앞주머니, 다른 BT 기기 해제 → 재시작 → 강제 재시작(17s) → 페어링 해제+BT 목록 삭제+재페어링 [7][9] |
| 페어링 자체가 안 됨 | 케이스 LED 파란 점멸(버튼 5s), 안경 켠 채 케이스에 넣고 45s 대기 | **항상 앱에서 시작**(폰 BT 설정에서 연결 금지); BT 목록에 안경 있으면 삭제; 흰 LED 계속 점멸이면 강제 재시작; 그래도면 앱 재설치→공장 초기화 [8] |
| 영상통화·라이브스트림 끊김(Android) | 폰 Wi-Fi ON·VPN OFF·핫스팟 OFF | Pixel+Android 14는 폰 잠금이 개선 — 공식 알려진 이슈 [7] |
| 안경 웹앱이 안 열림 | URL이 공개 HTTPS인지, Meta AI 앱 → Display 설정 → Web apps에 등록됐는지 | 등록 후 재시도; 로컬·사설 IP URL은 불가 [12]. 본 체크아웃에서 미관측(확인 필요) |
| 렌즈에 `Connecting…`만 반복 | 서버 도달성·4s 타임아웃 초과 여부 | RECONNECTING 백오프(1s→30s)가 돌고 있으면 네트워크 측; `online` 이벤트 시 즉시 재폴링 (receiver.js:94,657) |
| 렌즈 `reconnect_from_phone` 표시 | 폰 생산자(설정/Conversate 화면)가 살아있는지, 토큰 12h 만료 여부 | terminal 상태 — 폰에서 `/lens/link` 재발급·재연결만이 복구 경로 (receiver.js:226-230, controller:328,343) |
| `Waiting for Fold6 producer…` | 생산자 세션(assistId) 존재 여부 | 503 `lens_producer_waiting`은 일시 상태 — 생산자 재개 대기 (controller:344, receiver.js:428) |
| 업데이트/임포트 실패 | 폰·안경 Wi-Fi 연결 | 앱 재실행→안경 재시작→BT/Wi-Fi 토글→폰 재시작 순 [7][9] |
| 충전 안 됨·적색 점멸 | 접점 액체·이물·고온 | 접점 닦고 재도킹, 식힌 뒤 재시도 [3] |
| 화면이 자꾸 꺼짐 | 결함 아님 — 20s dim/25s sleep이 정상 | 2손가락 더블탭으로 깨움; 세션은 유지됨 [11][6] |

## 6. 우리 코드 대조 (file:line, 2026-11-04 체크아웃)

`main/resources/static/assets/display/meta/receiver.js`(784줄):
- `:71-72` post() fetch + AbortController 4s, `:64-67` XHR 폴백 `timeout=4000`·`onerror=network`/`ontimeout=timeout`.
- `:94` relay `poll()` — 실패 시 RECONNECTING + `errorCode` 분류 + `retry=min(30000,retry*2)`, 성공 시 `retry=1000` 리셋.
- `:114-136` `httpError(status, retryAfter)` — 429/503 `Retry-After` 초/HTTP-date 파싱 → `retryAfterMs`.
- `:196-231` lens `poll()` — 성공 시 CONNECTED+retry 리셋; 실패 분류: 404→`lens_link_expired`, 403→`lens_link_denied`, `retryNotBefore`로 Retry-After 존중; terminal이면 DISCONNECTED+`reconnect_from_phone`+상태 초기화.
- `:239-247` `gesture()` — 별도 4s 타임아웃, 실패는 diagnostic만(폴링과 독립).
- `:428-432` `statusLine()` — `lens_producer_waiting`/`reconnect_from_phone`→"Waiting for Fold6 producer…", CONNECTING/RECONNECTING→"Connecting…".
- `:656-659,769-772` 수명 훅 — visibilitychange pause/start, online 재기동, pagehide dispose, pageshow(bfcache) reload.

`main/java/com/example/lms/assist/DisplayConversateController.java`:
- `:315-330` `/lens/link` — owner별 기존 유효 grant 재사용(sticky) 또는 새 64hex 토큰, `expiresAt=now+43_200_000`(12h), 만료 grant 청소.
- `:333-350` `/lens/text` — `limited(caller,2)` 레이트, 토큰 `^[a-f0-9]{64}` + grant 유효·assistId 일치 검증, 만료→404 `lens_link_expired`, sticky 생산자 부재→503 `lens_producer_waiting`; 응답에 `renderSafe()` prefs·`processing` 플래그 포함.
- `:355-364` `/lens/gesture` — 동일 grant 검증, `limited(caller,1)`.
- `:447-448` `/relay/diagnostics` — 렌즈/릴레이 측 진단 이벤트 수집 엔드포인트.

## 7. 확인 필요 / 주의

- 공식 "Meta AI 앱 → Display 설정 → Web apps → Add a web app" 등록 경로는 문서 기준 — 이 체크아웃·기기에서 미관측 [12].
- "폰 BT 경유 인터넷"은 리뷰 실측(T3). 안경 웹앱이 서버를 직접 HTTPS로 치는지 폰 프록시를 거치는지는 공식 문서에 명시 없음 — 어느 쪽이든 엔드투엔드 지연이 폰 BT 상태에 좌우된다는 운영 결론은 동일.
- iOS 최소 버전: 제품 페이지 15.2+ vs FAQ 14.4+ — 제품 페이지(신규) 우선, 구매·지원 문의 시 재확인.
- 화면 sleep(25s) 후 렌즈 페이지의 폴링이 브라우저에 의해 throttle/suspend되는지는 실기 미확인 — 우리 쪽은 `visibilitychange`/`online`/`pageshow`로 복귀 시 재기동하므로 **깨운 뒤 한 번은 상태줄을 확인**하는 절차를 권장.
- Neural Band는 자체 배터리·자체 BT(5.2) — 밴드 끊김과 안경 끊김은 별개 문제로 분리 진단 [1][4].

## 검증 상태

- 웹 검색 4회(공식 meta.com help 6건·Ray-Ban 제품/FAQ 2건·DAT 문서 2건·리뷰 2건) — 2026-11-04 인용.
- repo file:line 인용: receiver.js·DisplayConversateController.java 실측값 각 절 명기(2026-11-04 체크아웃).
- **NOT_RUN**: 실기 배터리 소모 측정·실기 재연결 시간·안경 브라우저 네트워크 경로(직접 HTTPS vs 폰 프록시) 확인·lens_visual_check(문서-only 변경이라 해당 없음).

## Codex/DOT가 결정할 것

- 렌즈 페이지가 깨어난 직후 "첫 폴링 성공"을 상태줄로 즉시 보여줄지(현재는 폴링 성공 시 CONNECTED로 자연 회복).
- 12h 링크 만료 전 생산자 측 사전 갱신(자동 re-link) 도입 여부 — 현재 만료는 terminal + `reconnect_from_phone` 경로.
