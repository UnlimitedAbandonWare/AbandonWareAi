(function () {
  'use strict';
  const config = window.G2AgentConfig;
  const byId = id => document.getElementById(id);
  const form = byId('agent-form'), name = byId('profile-name'), endpoint = byId('endpoint');
  const notice = byId('notice'), state = byId('profile-state');
  let revision = 0, storage = null, copyPending = false;
  const unverified = '실제 답변 전달 미확인 · G2 화면 표시 미확인';
  function say(message) { notice.textContent = message; state.textContent = unverified; }
  function changed() { revision++; say('수정한 주소는 아직 저장하지 않았습니다. 실제 연결은 미확인입니다.'); }
  name.addEventListener('input', changed);
  endpoint.addEventListener('input', changed);
  function readProfile() {
    try { return config.createProfile(name.value, endpoint.value); }
    catch {
      say('이름은 1~80자로 입력하세요. 주소에는 경로가 /api/chat/sync인 전체 URL이나 /v1/chat/completions로 끝나는 전체 URL을 입력하세요. 공개 주소는 HTTPS를 사용하고 사용자 정보·쿼리·프래그먼트는 넣지 마세요.');
      return null;
    }
  }
  form.addEventListener('submit', event => {
    event.preventDefault(); revision++;
    const profile = readProfile();
    if (!profile) return;
    try {
      if (!storage) throw Error('STORAGE_UNAVAILABLE');
      storage.setItem(config.STORAGE_KEY, JSON.stringify(profile));
      name.value = profile.name; endpoint.value = profile.endpoint;
      say('이 브라우저에 이름과 주소를 저장했습니다. 실제 연결은 아직 확인하지 않았습니다.');
    } catch { say('이 브라우저에 저장하지 못했습니다. 주소를 직접 복사할 수 있습니다.'); }
  });
  byId('generate-draft').addEventListener('click', () => {
    revision++;
    try {
      endpoint.value = config.createDraft(window.location.origin);
      say('현재 사이트의 기본 연결 주소(/api/chat/sync) 초안을 채웠습니다. awxe_ 토큰은 G2 연결 홈에서 발급하며, 실제 안경 전달은 별도로 확인하세요.');
    } catch { say('현재 사이트에서 주소 초안을 만들 수 없습니다. 준비된 서버의 전체 연결 주소를 직접 입력하세요.'); }
  });
  byId('copy-endpoint').addEventListener('click', async () => {
    if (copyPending) return;
    const stamp = ++revision, profile = readProfile();
    if (!profile) return;
    copyPending = true; byId('copy-endpoint').disabled = true;
    try {
      if (!navigator.clipboard || typeof navigator.clipboard.writeText !== 'function') throw Error('CLIPBOARD_UNAVAILABLE');
      await navigator.clipboard.writeText(profile.endpoint);
      if (stamp === revision) say('연결 주소를 복사했습니다. Even 앱의 URL에 붙여넣으세요. 실제 답변 전달은 미확인입니다.');
    } catch { if (stamp === revision) say('주소를 복사하지 못했습니다. URL 입력란에서 직접 선택해 복사하세요.'); }
    finally { copyPending = false; byId('copy-endpoint').disabled = false; }
  });
  byId('remove-profile').addEventListener('click', () => {
    revision++;
    try {
      if (!storage) throw Error('STORAGE_UNAVAILABLE');
      storage.removeItem(config.STORAGE_KEY);
      name.value = '내 G2 에이전트'; endpoint.value = '';
      say('이 브라우저의 G2 연결 프로필을 삭제했습니다.');
    } catch { say('저장된 프로필을 삭제하지 못했습니다. 브라우저의 저장 권한을 확인하세요.'); }
  });
  say('Even 앱에 입력할 연결 주소를 준비하세요. 실제 연결은 미확인입니다.');
  try {
    storage = window.localStorage;
    const raw = storage.getItem(config.STORAGE_KEY);
    if (raw !== null) {
      const profile = config.decodeProfile(raw);
      if (profile) {
        name.value = profile.name; endpoint.value = profile.endpoint;
        say('이 브라우저에 저장한 주소를 불러왔습니다. 실제 연결은 아직 확인하지 않았습니다.');
      } else say('저장된 G2 프로필의 형식을 확인할 수 없습니다. 주소를 다시 입력하세요.');
    }
  } catch { say('브라우저 저장소를 사용할 수 없습니다. 주소 입력과 복사는 사용할 수 있습니다.'); }
})();
