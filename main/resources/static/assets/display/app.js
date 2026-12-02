(function(){
  'use strict';
  const $=id=>document.getElementById(id),core=window.DisplayCore,query=new URLSearchParams(location.search);
  const testChannel=query.get('clientRole')==='test'?(query.get('channel')||'test-'+crypto.randomUUID().replace(/-/g,'')):null;
  const diagnosticsEnabled=!!testChannel;
  const debugPanel=$('device-debug');if(debugPanel)debugPanel.hidden=!diagnosticsEnabled;
  const standalone=document.body.hasAttribute('data-fold6-test')||new URLSearchParams(window.location.search).get('mode')==='phone-test';
  let phoneMode=standalone,pages=[],page=0,captionKey='',codeTimer=null,pendingAck=null,acked='',busy=false,voice,focusControls,ackAttempts=new Map();
  const resumeKey='awx.display.captureResume.'+(testChannel||'live');
  let resumeIntent=null,resumePending=false,resumeAllowed=true,resumeAttempt=0,captureStartPending=false;
  try{
    const saved=JSON.parse(sessionStorage.getItem(resumeKey)||'null'),age=Date.now()-saved?.savedAt;
    if(standalone&&age>=0&&age<60000&&/^[a-f0-9-]{36}$/.test(saved?.assistId||'')&&/^[a-f0-9-]{36}$/.test(saved?.generation||''))resumeIntent=saved;
    else sessionStorage.removeItem(resumeKey);
  }catch{}
  function clearResumeIntent(){resumeIntent=null;resumePending=false;captureStartPending=false;resumeAttempt++;try{sessionStorage.removeItem(resumeKey);}catch{}}
  function saveResumeIntent(){
    if(standalone&&voice?.isActive()&&!client.state.autoVoiceSettings?.modeEnabled&&client.state.assistId){
      try{sessionStorage.setItem(resumeKey,JSON.stringify({assistId:client.state.assistId,generation:crypto.randomUUID(),savedAt:Date.now()}));}catch{}
    }else clearResumeIntent();
  }
  async function resumeCaptureAfterReload(s){
    if(!resumeAllowed||!resumeIntent||!voice||!s.ready||s.connection!=='READY')return;
    if(s.assistId!==resumeIntent.assistId||s.autoVoiceSettings?.modeEnabled||Date.now()-resumeIntent.savedAt>=60000){clearResumeIntent();return;}
    if(!canCapture(s))return;
    clearResumeIntent();resumePending=true;
    $('microphone').textContent='폴드6 수음 재개';
    const attempt=resumeAttempt,assistId=s.assistId;
    let permission;try{permission=await navigator.permissions?.query({name:'microphone'});}catch{}
    if(!resumeAllowed||attempt!==resumeAttempt||voice.isActive()||client.state.assistId!==assistId||client.state.autoVoiceSettings?.modeEnabled||!canCapture(client.state))return;
    if(permission?.state==='granted'){
      const started=await voice.start(true);
      if(started)resumePending=false;
      else $('microphone').textContent='폴드6 수음 재개';
    }
  }
  let autoPrepared=false,autoScope='',autoSettingsKey='';
  function stopAutoVoice(){clearResumeIntent();autoPrepared=false;client.setAutoVoicePresentation(false);return voice?.stop('자동 음성 시작을 중지했습니다.');}
  function fillAutoVoice(s,accepted){
    const p=s.autoVoiceSettings,host=$('auto-voice-settings');if(!p||!host||!document.createElement)return;
    const scope=s.assistId,newScope=autoScope!==scope,previous=autoSettingsKey?JSON.parse(autoSettingsKey):null;
    const draft=!newScope&&previous?readAutoVoice():null;
    if(autoScope&&autoScope!==scope){autoPrepared=false;$('av-informed').checked=false;$('av-consent').checked=false;if(voice?.isActive())void voice.stop('새 세션에서 다시 준비해 주세요.');}
    autoScope=scope;
    const key=JSON.stringify(p);if(autoSettingsKey!==key||newScope||accepted){autoSettingsKey=key;
      const value=(field,x)=>field==='phrases'?(x||[]).map(q=>({id:q.id,language:q.language,text:q.text})):x;
      const same=(field,a,b)=>JSON.stringify(value(field,a))===JSON.stringify(value(field,b));
      // Unrelated echoes keep edits; successful Save/Reset acknowledges only its submitted snapshot.
      const hydrate=(field,write)=>{if(!draft||same(field,draft[field],previous[field])||accepted&&same(field,draft[field],accepted[field]))write();};
      for(const [id,field,prop] of [['av-mode','modeEnabled','checked'],['av-hints','hintsEnabled','checked'],['av-language','language','value'],['av-preset','preset','value'],['av-lines','hintLines','value'],['av-chars','hintChars','value']])hydrate(field,()=>{$(id)[prop]=p[field];});
      hydrate('phrases',()=>{$('av-phrases').replaceChildren();for(const phrase of p.phrases||[])addAutoPhrase(phrase);});
    }
    const phase=s.autoVoiceRuntime?.state||'DISARMED';
    $('av-status').textContent=phase+' · '+(p.hintsEnabled?'힌트 켜짐':'힌트 꺼짐 · 수음은 유지')+' · 최대 '+p.hintLines+'줄 / '+p.hintChars+'자';
    $('av-prepare').disabled=captureStartPending||!p.modeEnabled||!canCapture(s,true)||!!voice?.isActive();
    if(autoPrepared&&phase==='DISARMED'&&voice?.state.phase==='LISTENING')void stopAutoVoice();
  }
  function addAutoPhrase(p={}){
    const row=document.createElement('div');row.dataset.phraseId=p.id||'p'+crypto.randomUUID().replace(/-/g,'');
    const language=document.createElement('select');for(const value of ['ko','en']){const option=document.createElement('option');option.value=value;option.textContent=value==='ko'?'한국어':'English';language.append(option);}language.value=p.language||$('av-language').value;
    const text=document.createElement('input');text.value=p.text||'';text.setAttribute('aria-label','등록 문구');text.autocomplete='off';
    const remove=document.createElement('button');remove.type='button';remove.textContent='삭제';remove.onclick=()=>row.remove();row.append(language,text,remove);$('av-phrases').append(row);
  }
  function readAutoVoice(){return {modeEnabled:$('av-mode').checked,hintsEnabled:$('av-hints').checked,language:$('av-language').value,preset:$('av-preset').value,hintLines:Number($('av-lines').value),hintChars:Number($('av-chars').value),phrases:Array.from($('av-phrases').children,row=>({id:row.dataset.phraseId,language:row.querySelector('select').value,text:row.querySelector('input').value}))};}
  const errorMessages={pair_code_invalid:'연결 번호가 만료됐거나 맞지 않습니다.',pair_same_browser:'서로 다른 기기에서 연결해 주세요.',link_exists:'기존 연결을 먼저 해제해 주세요.',pair_expired:'승인 시간이 지났습니다. 새 연결 번호를 만드세요.',link_pending:'안경에서 확인 번호를 승인해 주세요.',asr_capacity:'다른 수음이 진행 중입니다.',asr_disabled:'전사 서버가 준비되지 않았습니다.',asr_unavailable:'전사에 연결하지 못했습니다. 잠시 후 다시 시작해 주세요.',display_rate_limited:'요청 한도에 도달했습니다. 잠시 후 다시 시도하세요.',invalid_segment_seconds:'수음 구간은 0 또는 5~60초 사이 정수만 가능합니다. 저장된 값을 지웠으니 다시 설정해 주세요.'};
  Object.assign(errorMessages,{phone_test_disabled:'단독 전사 테스트가 서버에서 꺼져 있습니다.',phone_test_transcription_only:'단독 테스트에서는 전사만 표시합니다.',asr_budget_exhausted:'전사 테스트 예산에 도달했습니다. 새 연결을 시작하지 않았습니다.',asr_budget_unavailable:'전사 예산을 확인할 수 없습니다. 서버 상태를 확인해 주세요.',asr_budget_invalid:'전사 예산 설정을 확인해 주세요.',asr_budget_busy:'전사 예산 확인이 진행 중입니다. 잠시 후 다시 시도하세요.',asr_budget_ledger_limit:'전사 예산 기록을 확인해 주세요.'});
  Object.assign(errorMessages,{context_file_unreadable:'TXT 파일을 읽지 못했습니다. 파일을 다시 선택해 주세요.',context_limit:'UTF-8 TXT 파일을 8,000자 이하로 선택해 주세요.',capture_active:'수음을 중지한 후 배경을 바꿔 주세요.',lens_seconds_range:'전사·힌트 유지와 자동 넘김은 1~100초 정수로 입력해 주세요. 자동 넘김만 0으로 끌 수 있습니다.',context_range:'참조 범위는 0 또는 5~300초, 글자는 0 또는 200~8192, 토큰은 0 또는 50~4096으로 입력해 주세요.'});
  Object.assign(errorMessages,{microphone_device_missing:'입력 장치를 찾을 수 없습니다. 연결·입력 설정에서 장치를 다시 확인해 주세요.',microphone_device_changed:'저장된 입력 장치가 바뀌었습니다. 기본 입력으로 다시 시도해 주세요.',microphone_device_busy:'다른 앱이 마이크를 사용 중입니다. 해당 앱을 닫고 다시 시작해 주세요.',microphone_device_ended:'마이크 연결이 종료됐습니다. 다시 시작해 주세요.',microphone_start_failed:'마이크를 시작하지 못했습니다. 다시 연결 후 수음을 시작해 주세요.',microphone_permission_required:'마이크 권한을 확인한 뒤 수음을 다시 시작해 주세요.',microphone_permission_revoked:'마이크 권한이 해제됐습니다. 사이트 권한을 확인해 주세요.',microphone_permission_timeout:'마이크 권한 응답이 없습니다. 권한을 확인하고 다시 시작해 주세요.',paired_phone_required:'휴대폰 연결이 필요합니다. 연결 후 다시 시작해 주세요.',assist_not_found:'서버 세션이 초기화됐습니다. 다시 연결 후 수음을 시작해 주세요.',event_owner_required:'다른 기기가 이벤트 권한을 가지고 있습니다. 다시 연결로 권한을 확인해 주세요.',display_audio_disabled:'서버에서 음성 수음이 꺼져 있습니다. 다시 연결 후 확인해 주세요.',display_http:'서버 요청이 거부됐습니다. 다시 연결해 주세요.',invalid_output_client:'출력 화면 권한이 없습니다. 다시 연결해 주세요.'});
  Object.assign(errorMessages,{auto_voice_consent_required:'이번 세션의 수음 안내와 동의를 확인한 뒤 준비해 주세요.',auto_voice_phrases_required:'선택한 언어의 문구를 등록하고 설정을 저장해 주세요.',auto_voice_reprepare_required:'수음이 중지되거나 세션이 바뀌었습니다. 다시 동의하고 준비해 주세요.',stt_language_unsupported:'영어는 Soniox만 지원합니다. 전사 엔진과 대체 경로를 확인해 주세요.',invalid_stt_policy:'전사 엔진이나 대체 전사 값이 맞지 않습니다. 선택을 확인하고 다시 저장해 주세요.'});
  Object.assign(errorMessages,{asr_timeout:'음성을 받지 못했어요. 전사 서버 응답이 지연됐습니다.',asr_no_fallback:'음성을 받지 못했어요. 대체 전사 경로가 없습니다.',asr_fallback_unavailable:'음성을 받지 못했어요. 대체 전사로 연결하지 못했습니다.',asr_stream_failed:'음성을 받지 못했어요. 전사 연결이 끊겼습니다.',asr_stream_ended:'음성을 받지 못했어요. 전사 연결이 끊겼습니다.',asr_input_unavailable:'음성을 받지 못했어요. 수음 입력을 확인해 주세요.',asr_processing_failed:'음성을 받지 못했어요. 전사 처리를 확인해 주세요.'});
  Object.assign(errorMessages,{invalid_lens_settings:'표시 설정 값이 범위를 벗어났습니다. 입력을 확인해 주세요.',lens_settings_conflict:'다른 기기에서 먼저 저장했습니다. 화면을 새로 고친 뒤 다시 적용해 주세요.',lens_settings_stale:'다른 기기에서 설정이 먼저 바뀌었습니다. 화면을 새로 고친 뒤 다시 적용해 주세요.',settings_busy:'저장 중입니다. 끝난 뒤 다시 눌러 주세요.',pair_busy:'연결 중입니다. 끝난 뒤 다시 눌러 주세요.',clipboard_unavailable:'주소를 복사하지 못했습니다. ‘Meta AI에 전사 화면 등록’ 버튼을 쓰거나 브라우저의 클립보드 권한을 허용해 주세요.'});
  const lensFieldMessages={transcriptFontPx:'전사 글자 크기는 20~36px로 입력해 주세요.',hintFontPx:'힌트 글자 크기는 20~36px로 입력해 주세요.',transcriptMaxLines:'전사 줄 수는 3~8줄로 입력해 주세요.',hintPageLines:'힌트 페이지 줄 수는 4~13줄로 입력해 주세요.',hintTargetChars:'힌트 목표 글자는 240~1100자로 입력해 주세요.',preset:'프리셋을 다시 선택해 주세요.',transcriptTtlMs:errorMessages.lens_seconds_range,hintTtlMs:errorMessages.lens_seconds_range,autoPageMs:errorMessages.lens_seconds_range,triggerQuietMs:errorMessages.lens_seconds_range,cueCooldownMs:errorMessages.lens_seconds_range,forceAfterMs:errorMessages.lens_seconds_range,historyWindowMs:errorMessages.context_range,historyMaxChars:errorMessages.context_range,historyMaxTokens:errorMessages.context_range};
  function reportError(error){const code=error?.message||error?.code||'request_failed',match=/^([a-z_][a-z0-9_-]{0,63})(?::([A-Za-z0-9_.]{1,64}))?$/.exec(code),shown=match?match[1]:'request_failed';
    const field=/^[A-Za-z0-9_.]{1,64}$/.test(error?.field||'')?error.field:match?.[2]||'';
    $('error').textContent=(typeof error?.text==='string'&&error.text?error.text:shown==='invalid_lens_settings'?(lensFieldMessages[field]||(field.startsWith('autoVoiceTrigger.')?'자동 음성 설정 값을 확인해 주세요.':errorMessages.invalid_lens_settings)):(errorMessages[shown]||'연결 상태를 확인하고 다시 시도해 주세요.'))+' (코드: '+shown+')';}
  function debug(){
    const out=$('debug-state');if(!out)return;if(!diagnosticsEnabled){out.textContent='';return;}const s=client.state,v=voice?.state||{},d=s.testStatus||{};
    out.textContent=JSON.stringify({connection:s.connection,microphone:v.permission,capture:v.phase,audioContext:v.audioContext,inputLevel:v.level,frames:v.frames,bytes:v.bytes,
      sttPausedReason:v.sttPausedReason||null,droppedAudioMs:v.droppedAudioMs||0,captureEvents:v.events||[],lastFrameAt:v.lastFrameAt||null,lastSendAt:v.lastSendAt||null,transcript:d.transcript||{},transcription:s.audioState,path:d.asr||'not_observed',hintsEnabled:s.hintsEnabled,processing:d.processing,relay:d.relay||'not_observed',reconnects:s.reconnects,segments:v.segments||0,lastTranscriptReceivedAt:d.lastTranscriptReceivedAt,lastAudioReceivedAt:d.lastAudioReceivedAt,
      focus:d.focus||'not_observed',displayRuntime:d.displayRuntime||'not_observed',audio:d.audio||'not_observed',asrUsage:d.asrUsage||'not_observed',pipeline:d.pipeline||'not_observed',lensDisplay:d.lensDisplay||'not_observed',roundTripMs:s.roundTripMs,processingMs:d.processingMs,backgroundChars:d.backgroundChars,
      error:v.errorCode||s.error?.code||null,errorStage:v.errorStage||null},null,2);
  }
  const settingsKey='awx.display.settings.'+(testChannel||'live');let settings={},settingsApplied=false,segmentDirty=false,segmentHydrated=null,segmentIntentRevision=0;
  try{const saved=JSON.parse(localStorage.getItem(settingsKey)||'{}');if(saved&&typeof saved==='object'&&!Array.isArray(saved))settings=saved;}catch{}
  function pruneSettings(){if(settings.sttPolicy&&!validStt(settings.sttPolicy))delete settings.sttPolicy;if('segment' in settings&&!validSegment(settings.segment))delete settings.segment;if('lensDisplay' in settings&&!(settings.lensDisplay&&typeof settings.lensDisplay==='object'&&!Array.isArray(settings.lensDisplay)))delete settings.lensDisplay;}
  // 다른 탭이 서버에 인정받은 최신 캐시를 보존한다: 쓰기 직전 스토리지를 다시 읽어 그 스냅샷 위에 바뀐 키만 덮어쓴다.
  // 최신 스토리지에 없는 키는 다른 탭이 지운 상태다 — 이 탭의 오래된 메모리로 되살리지 않는다.
  function saveSetting(key,value){
    try{const saved=JSON.parse(localStorage.getItem(settingsKey)||'{}');if(saved&&typeof saved==='object'&&!Array.isArray(saved)){settings={...saved};pruneSettings();}}catch{}
    if(value===undefined)delete settings[key];else settings[key]=value;
    try{localStorage.setItem(settingsKey,JSON.stringify(settings));}catch{}
  }
  const sttEngine=$('stt-engine'),sttFallback=$('stt-fallback'),sttBackup=$('stt-backup'),sttApply=$('stt-apply');
  let sttDirty=false,sttServerSeen=false,sttSeenAssist='';
  function validStt(value){return value&&['auto','local','soniox','deepgram'].includes(value.engine)&&typeof value.fallbackAllowed==='boolean'&&Array.isArray(value.allowedFallbacks)&&value.allowedFallbacks.length<=2&&new Set(value.allowedFallbacks).size===value.allowedFallbacks.length&&value.allowedFallbacks.every(x=>['soniox','deepgram'].includes(x))&&(value.fallbackAllowed||!value.allowedFallbacks.length)&&(value.engine!=='local'||!value.fallbackAllowed&&!value.allowedFallbacks.length);}
  const validSegment=v=>v===0||(Number.isInteger(v)&&v>=5&&v<=60);
  pruneSettings();
  function refreshStt(){const disabled=!sttEngine.value||sttEngine.value==='local';sttFallback.disabled=disabled;if(disabled)sttFallback.checked=false;sttBackup.disabled=disabled||!sttFallback.checked;}
  function hydrateStt(policy){if(!sttEngine||!sttFallback||!sttBackup)return;sttEngine.value=policy?.engine||'';sttFallback.checked=!!policy?.fallbackAllowed;sttBackup.value=policy?.allowedFallbacks?.[0]||'';refreshStt();}
  function sameStt(a,b){return JSON.stringify([a?.engine,a?.fallbackAllowed,a?.allowedFallbacks])===JSON.stringify([b?.engine,b?.fallbackAllowed,b?.allowedFallbacks]);}
  function readSttDraft(){const allowed=sttFallback.checked&&!sttFallback.disabled,backup=sttBackup.value;return sttEngine.value?{engine:sttEngine.value,fallbackAllowed:allowed,allowedFallbacks:allowed&&backup?[backup]:[]}:null;}
  // 서버 sttPolicy가 다른 기기 정본: 유효하고 캐시와 다르면 수음 캐시는 항상 따라가고, 미적용 초안이 있으면 컨트롤만 유지한다.
  // 첫 유효 에코는 로드이므로 '다른 기기'가 아니라 불러옴 안내를 띄우고, 에코가 초안과 같으면 pending을 해제한다.
  // 명시적 null은 '다른 기기가 지움': 같은 assist에서 유효 정본을 한 번 본(seen) 뒤에만 캐시를 비운다. 최초 null/키 누락은 '미설정'이라 유지.
  function adoptServerStt(ld,assistId){if(sttSeenAssist!==(assistId||'')){sttSeenAssist=assistId||'';sttServerSeen=false;}if(!ld||!('sttPolicy' in ld))return;const policy=ld.sttPolicy,firstEcho=!sttServerSeen;
    if(!validStt(policy)){
      if(policy!==null||!sttServerSeen||sameStt(policy,settings.sttPolicy))return;
      saveSetting('sttPolicy',undefined);
      if(sttDirty){$('stt-status').textContent='다른 기기에서 전사 설정을 지웠습니다. 적용하지 않은 수정은 그대로 둡니다.';return;}
      hydrateStt(null);return;
    }
    sttServerSeen=true;if(sameStt(policy,settings.sttPolicy))return;saveSetting('sttPolicy',policy);if(sttDirty){if(sameStt(policy,readSttDraft())){sttDirty=false;hydrateStt(policy);return;}$('stt-status').textContent=firstEcho?'서버의 전사 설정을 불러왔습니다. 적용하지 않은 수정은 그대로 둡니다.':'다른 기기에서 전사 설정이 바뀌었습니다. 적용하지 않은 수정은 그대로 둡니다.';return;}hydrateStt(policy);}
  if(sttEngine&&sttFallback&&sttBackup&&sttApply){
    hydrateStt(settings.sttPolicy);
    sttEngine.onchange=()=>{sttDirty=true;refreshStt();};sttFallback.onchange=()=>{sttDirty=true;refreshStt();};sttBackup.onchange=()=>{sttDirty=true;};
    sttApply.onclick=act(async()=>{const allowed=sttFallback.checked&&!sttFallback.disabled,backup=sttBackup.value;
      const policy=sttEngine.value?{engine:sttEngine.value,fallbackAllowed:allowed,allowedFallbacks:allowed&&backup?[backup]:[]}:null;
      if(policy&&!validStt(policy))return;
      // 서버 에코가 다른 기기의 정본: POST 성공 뒤에만 캐시에 커밋한다. 미연결 적용은 저장도 '저장됨' 표시도 하지 않고 초안을 유지한다.
      if(!client.state.ready||!client.state.assistId){$('stt-status').textContent='아직 연결되지 않아 저장하지 않았습니다. 연결 후 다시 적용해 주세요.';return;}
      const echoed=(await client.lensSettings({sttPolicy:policy},false))?.testStatus?.lensDisplay?.sttPolicy;
      saveSetting('sttPolicy',echoed===null||validStt(echoed)?echoed??null:policy);
      $('stt-status').textContent='저장했습니다. 다음 수음 시작부터 적용되며 현재 수음과 재연결은 기존 선택을 유지합니다.';sttDirty=false;
    });
  }
  function showLensLink(link){
    if(!$('lens-address'))return;
    if(!link||!/^[a-f0-9]{64}$/.test(link.token||'')){
      $('lens-address').value='';$('lens-address').hidden=true;$('copy-lens').hidden=true;
      $('add-lens').hidden=true;$('add-lens').removeAttribute('href');
      $('display-url').href=new URL('meta/index.html',location.href).href;$('display-url').textContent='Meta 수신 화면을 브라우저로 확인';
      $('lens-link-note').textContent='처음에는 안경 연결 주소를 만들어 Meta AI에 등록하세요.';return;
    }
    const url=new URL('meta/index.html',location.href);url.hash='view='+link.token;
    $('display-url').href=url.href;$('display-url').textContent='저장된 안경 화면 열기';
    $('lens-address').value=url.href;$('lens-address').hidden=false;$('copy-lens').hidden=false;
    $('add-lens').href='fb-viewapp://web_app_deep_link?appName=AWX%20Caption&appUrl='+encodeURIComponent(url.href);
    $('add-lens').hidden=false;$('lens-link-note').textContent='안경에는 이 저장된 연결 주소를 등록하세요. 유효한 동안 같은 주소를 재사용합니다.';
  }
  let lensRestoreFlight=null,lensRestoreTimer=null,lensRestoreAttempts=0,lensReadyKey='',lensWasReady=false,lensRequested=false,lensShownAssist=null,lensRestoreGeneration=0,lensFlightGeneration=0,lensRetryAt=0;
  function restoreLensLink(){
    lensRequested=true;const generation=lensRestoreGeneration;
    const waitMs=lensRetryAt-Date.now();
    if(waitMs>0){
      clearTimeout(lensRestoreTimer);lensRestoreTimer=setTimeout(()=>{
        if(generation===lensRestoreGeneration&&client.state.connection==='READY'&&client.state.ready)void restoreLensLink();
      },waitMs);
      return Promise.resolve();
    }
    if(lensRestoreFlight){
      if(lensFlightGeneration===generation)return lensRestoreFlight;
      return lensRestoreFlight.then(()=>{
        const s=client.state;
        if(generation===lensRestoreGeneration&&s.connection==='READY'&&s.ready&&(!standalone||s.testStatus?.relay?.eventOwner==='THIS DEVICE'))return restoreLensLink();
      });
    }
    lensFlightGeneration=generation;
    clearTimeout(lensRestoreTimer);lensRestoreAttempts++;
    lensRestoreFlight=client.lensLink().then(link=>{if(generation!==lensRestoreGeneration)return;showLensLink(link);$('error').textContent='';}).catch(error=>{
      if(generation!==lensRestoreGeneration||error.message==='lens_link_stale')return;
      reportError(error);
      const transient=!error.status&&['display-timeout','Failed to fetch','network unavailable'].includes(error.message)||error instanceof TypeError||[409,429,500,502,503,504].includes(error.status);
      const retryAfterMs=Number.isFinite(error.retryAfterMs)&&error.retryAfterMs>0?error.retryAfterMs:0;
      if(transient&&retryAfterMs)lensRetryAt=Math.max(lensRetryAt,Date.now()+retryAfterMs);
      if(transient&&lensRestoreAttempts<3)lensRestoreTimer=setTimeout(()=>{
        if(generation===lensRestoreGeneration&&client.state.connection==='READY'&&client.state.ready)void restoreLensLink();
      },Math.max(2000*lensRestoreAttempts,lensRetryAt-Date.now()));
    }).finally(()=>{lensRestoreFlight=null;});
    return lensRestoreFlight;
  }
  function canCapture(s,manual=false){return (s.ready||(manual&&standalone&&s.connection==='PAUSED'&&s.reason==='OUTPUT_PAUSED'&&s.testStatus?.canClaimProducer===true&&s.testStatus?.relay?.activeEventOwner==='none'))&&s.audioAvailable&&(manual?s.testStatus?.canClaimProducer!==false:(standalone?s.testStatus?.relay?.eventOwner==='THIS DEVICE':!s.testStatus?.relay||s.testStatus.relay.eventOwner==='THIS DEVICE'))&&(standalone?s.role==='STANDALONE':s.linked&&s.role==='PHONE');}
  async function startManualCapture(continuation=false){
    if(captureStartPending)return false;
    const attempt=resumeAttempt;
    if(standalone){
      captureStartPending=true;render(client.state);
      try{await client.reconnect({preserveSession:true,activate:true,isCurrent:()=>attempt===resumeAttempt});}
      catch(error){if(attempt===resumeAttempt)reportError(error);return false;}
      finally{if(attempt===resumeAttempt){captureStartPending=false;render(client.state);}}
    }
    if(attempt!==resumeAttempt)return false;
    return voice.start(continuation);
  }
  let busyAction=null,busyDone=null,busyKind='save';
  function act(fn,stopCapture=false,kind='save'){const self=async event=>{event?.preventDefault();
    // Explicit capture interruption leaves the pending action's busy ownership intact.
    if(stopCapture){clearResumeIntent();autoPrepared=false;try{await fn();}catch(error){reportError(error);}return;}
    if(busy){const msg=busyKind==='pair'?errorMessages.pair_busy:errorMessages.settings_busy;$('error').textContent=msg;
      if(self!==busyAction&&busyDone)busyDone.finally(()=>{const e=$('error');if(!e.textContent||e.textContent===msg)e.textContent=msg;});
      return;}
    busy=true;busyAction=self;busyKind=kind;$('error').textContent='';
    busyDone=(async()=>{try{await fn();}catch(error){reportError(error);}finally{busy=false;busyAction=null;}})();
    try{await busyDone;}finally{busyDone=null;}};return self;}
  function showCaption(){$('caption-text').textContent=pages[page]||(voice?.isActive()?'다음 발화를 기다리고 있습니다. 말씀하시면 전사가 표시됩니다.':'폴드6에서 수음을 시작하면 대화가 표시됩니다.');$('caption-page').textContent=pages.length>1?(page+1)+'/'+pages.length:'';}
  function hydrateSegmentSelect(seconds){
    if(segmentDirty||!Number.isFinite(seconds)||seconds===segmentHydrated)return;
    segmentHydrated=seconds;
    const preset=['0','5','10','15'].includes(String(seconds))?String(seconds):'custom';
    $('segment-preset').value=preset;$('segment-custom').value=seconds;$('segment-custom').hidden=preset!=='custom';
  }
  // Viewed text only: bounded document memory, never browser/server persistence.
  const historyPanel=$('conversation-history'),historyList=$('conversation-history-list');
  let historyScope='',historyRows=[],historyVersion=0,historyPainted=-1;
  let historySnapshot=[],historyIndex=0,historyReading=false;
  const historyDetail=document.createElement('section'),historyTitle=document.createElement('p'),historyBody=document.createElement('p');
  const historyBack=document.createElement('button'),historyLive=document.createElement('button');
  historyDetail.id='conversation-history-detail';historyDetail.hidden=true;historyDetail.setAttribute('tabindex','0');
  Object.assign(historyDetail.style,{maxHeight:'65vh',overflow:'auto',whiteSpace:'pre-wrap'});
  historyBody.id='conversation-history-body';historyBack.type=historyLive.type='button';historyBack.className=historyLive.className='focusable';
  historyBack.textContent='목록으로';historyLive.textContent='실시간으로 돌아가기';historyLive.id='conversation-history-live';
  historyDetail.append(historyTitle,historyBody,historyBack);historyPanel?.append(historyDetail,historyLive);
  function historyStatus(){
    const refresh=$('conversation-history-refresh');if(!refresh)return;
    refresh.disabled=!historyRows.length||historyPainted===historyVersion;
    refresh.textContent=historyPainted===historyVersion?'새 기록 없음':'최근 기록 보기';
    $('conversation-history-count').textContent=historyRows.length+'개'+(historyRows.length&&historyPainted!==historyVersion?' · 새 기록 있음':'');
  }
  function historySelection(){
    for(const [i,article] of Array.from(historyList.children).entries()){
      article.dataset.selected=String(i===historyIndex);article.style.outline=i===historyIndex?'2px solid #a4bdcb':'';
    }
    historyList.children[historyIndex]?.scrollIntoView?.({block:'nearest'});
  }
  function historyToList(){
    historyReading=false;historyDetail.hidden=true;historyList.hidden=false;historySelection();historyList.focus();
  }
  function closeHistory(){
    historyPanel.open=false;historyReading=false;historyDetail.hidden=true;historyBody.textContent='';historyList.hidden=false;
    historyPanel.querySelector('summary')?.focus();
  }
  function readHistory(index){
    const row=historySnapshot[index];if(!row)return;
    historyIndex=index;historyReading=true;historyDetail.dataset.historyId=row.id;
    historyTitle.textContent=(row.kind==='caption'?'전사':'도움말')+' · '+(index+1)+'/'+historySnapshot.length;
    historyBody.textContent=row.text;historyList.hidden=true;historyDetail.hidden=false;historyDetail.scrollTop=0;historyDetail.focus();
  }
  function paintHistory(){
    if(!historyList)return;const top=historyList.scrollTop||0;historyList.replaceChildren();
    historySnapshot=historyRows.map(row=>({...row}));historyIndex=Math.max(0,Math.min(historyIndex,historySnapshot.length-1));
    for(const [index,row] of historySnapshot.entries()){
      const article=document.createElement('article'),label=document.createElement('button'),text=document.createElement('p');
      article.dataset.historyId=row.id;label.type='button';label.className='focusable';label.textContent=row.kind==='caption'?'전사':'도움말';label.onclick=()=>readHistory(index);
      text.textContent=row.text;article.append(label,text);historyList.append(article);
    }
    historyList.scrollTop=top;historyReading=false;historyDetail.hidden=true;historyList.hidden=false;historyPainted=historyVersion;historySelection();historyStatus();
  }
  function historyAction(action){
    if(!historyPanel?.open||!['SCROLL_UP','SCROLL_DOWN','SELECT','BACK'].includes(action))return false;
    if(document.hidden)return true;
    if(action==='BACK'){if(historyReading)historyToList();else closeHistory();return true;}
    if(action==='SELECT'){
      const active=document.activeElement;
      if(active===historyLive||active===historyBack||active===$('conversation-history-refresh'))active.click();
      else if(!historyReading)readHistory(historyIndex);
      return true;
    }
    const delta=action==='SCROLL_UP'?-1:1;
    if(historyReading)historyDetail.scrollTop=Math.max(0,(historyDetail.scrollTop||0)+delta*Math.max(120,historyDetail.clientHeight*0.75||0));
    else if(historySnapshot.length){historyIndex=Math.max(0,Math.min(historySnapshot.length-1,historyIndex+delta));historySelection();}
    return true;
  }
  historyBack.onclick=historyToList;historyLive.onclick=closeHistory;
  function rememberHistory(s){
    if(!historyPanel||!s.assistId||!Number.isSafeInteger(s.epoch))return;
    const scope=s.assistId+':'+s.epoch;
    if(scope!==historyScope){historyScope=scope;historyRows=[];historySnapshot=[];historyIndex=0;historyReading=false;historyDetail.hidden=true;historyBody.textContent='';delete historyDetail.dataset.historyId;historyList.hidden=false;historyVersion++;historyPainted=-1;historyList.replaceChildren();historyList.scrollTop=0;historyPanel.open=false;}
    for(const [kind,value] of [['caption',s.caption],['hint',s.hint]]){
      if(!value?.text)continue;
      const id=kind+':'+(kind==='caption'?value.utteranceId||'current':value.requestId||value.expiresAt||value.text),row=historyRows.find(x=>x.id===id);
      if(row){if(row.text===value.text)continue;row.text=value.text;}
      else historyRows.push({id,kind,text:value.text});
      historyVersion++;
      while(historyRows.length>40||historyRows.length>1&&historyRows.reduce((n,x)=>n+x.text.length,0)>64000)historyRows.shift();
    }
    // An open reader is a stable snapshot. Only an explicit open/refresh repaints it.
    historyStatus();
  }
  historyPanel?.addEventListener('toggle',()=>{if(historyPanel.open)paintHistory();});
  if($('conversation-history-refresh'))$('conversation-history-refresh').onclick=paintHistory;
  let g2Qr=null;
  function render(s){
    g2Qr?.sync();
    rememberHistory(s);
    fillAutoVoice(s);
    const focusFont=s.testStatus?.lensDisplay?.hintFontPx;
    if(standalone&&Number.isInteger(focusFont))$('nova-fold-answer')?.style.setProperty('--hint-font',focusFont+'px');
    focusControls?.update(s);voice.setFocusActive?.(!!s.focus?.active);
    const phone=s.role==='PHONE'||phoneMode;
    $('app').classList.toggle('phone',phone);$('phone-controls').hidden=!phone;
    $('pair').hidden=phone||s.linked;$('phone-mode').hidden=phone||s.linked;$('unlink').hidden=!s.linked&&!s.linkPending;
    $('pair').disabled=!s.ready;
    if($('connect-lens'))$('connect-lens').disabled=!s.ready;
    $('reconnect').hidden=!standalone&&!['DISCONNECTED','RECONNECTING','PAUSED'].includes(s.connection)&&!['WAITING','RECONNECTING'].includes(voice?.state.phase);
    $('hints').textContent=s.hintsEnabled?'필요할 때만 자동 힌트':'자동 힌트 꺼짐';$('hints').setAttribute('aria-pressed',String(!!s.hintsEnabled));
    $('hints').hidden=!!s.autoVoiceSettings?.modeEnabled;$('hints').disabled=!s.ready;$('microphone').disabled=captureStartPending||voice?.state.phase==='FINISHING'||!voice?.isActive()&&!canCapture(s,true);
    $('connection').textContent=({READY:'서버 연결됨',PREPARING:'서버 연결 중',RECONNECTING:'재연결 중',DISCONNECTED:'표시 연결 끊김',PAIRING:'승인 대기',PAUSED:'표시 일시 중지'})[s.connection]||s.connection;
    $('link-status').textContent=standalone?'Fold6 컨트롤 · 음성 전사와 힌트를 안경 전용 화면으로 전달합니다.':s.linked?(phone?'안경과 연결됨 · 시작을 눌러 폴드6 수음':'폴드6 연결됨 · 음성 유입 대기'):s.linkPending?'휴대폰 연결 승인 대기':'첫 연결: 안경의 번호를 폴드6에 입력하세요.';
    if(s.linkPending){$('pair-panel').hidden=false;$('approve').hidden=phone;$('pair-message').textContent='확인 번호 '+(s.confirmation||'확인 중')+' · '+(phone?'안경에서 같은 번호를 승인해 주세요.':'휴대폰에도 같은 번호가 보이면 승인하세요.');}
    else if(s.linked){$('pair-panel').hidden=true;clearTimeout(codeTimer);}
    const c=s.caption,key=c?[s.epoch,c.utteranceId,c.revision,c.isFinal].join(':'):'';
    if(key!==captionKey){captionKey=key;ackAttempts.clear();pages=c?(c.rolling?[c.text]:core.paginate(c.text.replace(/\s+/g,' '),54)):[];page=Math.max(0,pages.length-1);showCaption();}
    $('caption-label').textContent=c?(c.isFinal?'확정 발화':'듣는 중'):voice?.isActive()||(s.linked||standalone)&&['READY','STREAMING','CAPTURING','FINISHING'].includes(s.audioState)?'전사 대기':'마이크 대기';
    $('hint-text').hidden=!s.hint;$('hint-text').textContent=s.hint?'힌트 · '+s.hint.text:'';
    if(s.error)reportError(s.error);else if(!voice?.state.errorCode)$('error').textContent='';
    if((!phone||standalone)&&c&&key!==acked&&key!==pendingAck&&document.visibilityState==='visible'&&(ackAttempts.get(key)||0)<3){
      pendingAck=key;const version=s.version;
      requestAnimationFrame(()=>requestAnimationFrame(()=>{
        if(captionKey!==key||document.visibilityState!=='visible'){pendingAck=null;return;}
        client.acknowledge(version,'caption_rendered').then(()=>{acked=key;}).catch(()=>{const tries=(ackAttempts.get(key)||0)+1;ackAttempts.set(key,tries);if(tries>=3)acked=key;}).finally(()=>{pendingAck=null;});
      }));
    }
    if(standalone&&$('owner-status')){
      const relay=s.testStatus?.relay,owned=relay?.eventOwner==='THIS DEVICE';
      $('owner-status').hidden=!diagnosticsEnabled;
      $('owner-status').textContent=diagnosticsEnabled?'Event Owner: '+(relay?.eventOwner||'확인 중')+(relay&&!owned?' · 이 기기 READ ONLY':''):'';
      // Subscriber/poll/ACK evidence stops at software receipt; it proves no device binding or DOM visibility.
      const receiverObserved=s.ready&&s.connection==='READY'&&Number.isSafeInteger(relay?.subscribers)&&relay.subscribers>0;
      const sentObserved=receiverObserved&&owned&&Number.isSafeInteger(relay?.generation)&&relay.generation>0&&Number.isSafeInteger(relay?.ownershipChangedAt)&&relay.ownershipChangedAt>0&&Number.isSafeInteger(relay?.lastDisplayPushAt)&&relay.lastDisplayPushAt>=relay.ownershipChangedAt;
      const receivedObserved=sentObserved&&Number.isSafeInteger(relay?.lastEventId)&&relay.lastEventId>0&&relay.lastAckEventId===relay.lastEventId&&Number.isSafeInteger(relay?.lastDisplayAckAt)&&relay.lastDisplayAckAt>=relay.lastDisplayPushAt;
      const displayEvidence=(receiverObserved?'수신 화면 접속 관측':'수신 화면 접속 미확인')+' · 전송: '+(sentObserved?'응답 기록 있음':'미확인')+' · 수신: '+(receivedObserved?'현재 이벤트 확인':'미확인')+' · DOM 렌더: 미확인 · 실제 착용: 미관측';
      $('display-status').textContent=(diagnosticsEnabled?'Display: '+(receiverObserved?'CONNECTED ('+relay.subscribers+')':'접속 대기')+' · 수신 ACK: '+(relay?.lastAckEventId||'미확인')+' · ':'')+displayEvidence;
      $('broadcast').textContent=relay?.enabled===false?'Display 송출 꺼짐':'Display 송출 켜짐';$('broadcast').setAttribute('aria-pressed',String(relay?.enabled!==false));
      for(const id of ['broadcast','segment-apply','hints','context-file','clear-context','ld-reset','hc-reset'])$(id).disabled=!owned;
      // 표시·맥락 적용 버튼은 서버 저장(충돌은 서버가 버전으로 판정)이므로, 값을 바꾼 뒤에는 소유권이 없어도 활성화한다.
      $('ld-apply').disabled=!owned&&!lensFieldIds.some(id=>lensDirty.has(id));
      $('hc-apply').disabled=!owned&&!contextFieldIds.some(id=>lensDirty.has(id));
      $('segment-status').textContent=(relay?.segmentSeconds??0)===0?'연속 수음 · 발화가 끝나면 힌트 처리':relay.segmentSeconds+'초 단위 · 다음 수음부터 적용';
      if(s.ready)hydrateSegmentSelect(relay?.segmentSeconds);
      if(voice?.isActive()&&relay&&!owned)void voice.stop('다른 Fold6가 이벤트 권한을 가져갔습니다. 이 기기는 읽기 전용입니다.');
      const ld=s.testStatus?.lensDisplay;
      if(ld&&$('ld-status')){
        const scope=s.testStatus?.lensSettingsScope||'';
        const assistId=s.assistId||'';
        const ldVersion=s.testStatus?.lensSettingsVersion;
        lensEchoData=ld;
        if(!lensPrefsSeen||lensPrefsScope!==scope||lensPrefsAssistId!==assistId){
          if(lensPrefsScope&&lensPrefsScope!==scope||lensPrefsAssistId&&lensPrefsAssistId!==assistId||lensDraftAssistId&&assistId&&lensDraftAssistId!==assistId)lensDirty.clear();
          lensPrefsSeen=true;lensPrefsScope=scope;lensPrefsAssistId=assistId;lensDraftAssistId=assistId;
          fillLensInputs(ld);fillContextInputs(ld);
          lensHydratedVersion=Number.isSafeInteger(ldVersion)?ldVersion:null;
          adoptServerStt(ld,assistId);
        }else if(Number.isSafeInteger(ldVersion)&&(lensHydratedVersion==null||ldVersion>lensHydratedVersion)){
          lensHydratedVersion=ldVersion;
          fillLensInputs(ld);fillContextInputs(ld);adoptServerStt(ld,assistId);
        }
        $('ld-status').textContent='적용됨 · 전사 '+ld.transcriptFontPx+'px/'+ld.transcriptMaxLines+'줄·'+Math.round((ld.transcriptTtlMs??20000)/1000)+'초 · 힌트 '+ld.hintFontPx+'px/'+ld.hintPageLines+'줄·'+Math.round(ld.hintTtlMs/1000)+'초'+(ld.autoPageMs>0?'·자동 '+Math.round(ld.autoPageMs/1000)+'초':'·수동 넘김')+' · 조용 '+(ld.triggerQuietMs??2500)/1000+'초 · 쿨다운 '+(ld.cueCooldownMs??10000)/1000+'초 · 강제 '+(ld.forceAfterMs??180000)/1000+'초 · 목표 '+ld.hintTargetChars+'자';
        if($('hc-status')){
          const t=s.testStatus?.transcript||{},h=t.history||{},sel=t.lastContextSelection||{};
          $('hc-status').textContent='적용됨 · 이전 대화 '+(ld.historyEnabled!==false?'참고':'끔')+(ld.historyWindowMs>0?'·최근 '+Math.round(ld.historyWindowMs/1000)+'초':'·기본 범위')+(ld.historyMaxChars>0?'·최대 '+ld.historyMaxChars+'자':'')+(ld.historyMaxTokens>0?'·최대 '+ld.historyMaxTokens+'토큰':'')+(ld.topicResetEnabled===false?'':'·주제 전환 축소')+(sel.turns!=null?' · 직전 입력 '+sel.turns+'개/'+sel.chars+'자/'+sel.estTokens+'토큰':'')+(h.contextEpoch!=null?' · 맥락 '+h.contextEpoch:'');
        }
      }
    }
    if(sttApply)sttApply.disabled=!s.ready||!s.assistId||(standalone&&s.testStatus?.relay?.eventOwner!=='THIS DEVICE');
    for(const id of ['av-save','av-reset','av-hints','av-mode']){const el=$(id);if(el)el.disabled=!s.ready||!s.assistId||(standalone&&s.testStatus?.relay?.eventOwner!=='THIS DEVICE');}
    if(s.ready&&!settingsApplied&&(!standalone||s.testStatus?.relay?.eventOwner==='THIS DEVICE')){
      settingsApplied=true;
      void (async()=>{
        const relaySegment=s.testStatus?.relay?.segmentSeconds;
        if(s.assistId&&settings.confirmedAssistId===s.assistId){
          // 같은 서버 세션: 서버 에코가 정본 — 캐시를 재전송하지 않고 에코를 캐시에 반영한다.
          if(typeof s.hintsEnabled==='boolean')saveSetting('hints',s.hintsEnabled);
          if(validSegment(relaySegment))saveSetting('segment',relaySegment);
        }else{
          const segmentIntent=segmentIntentRevision;
          let firstError=null;
          if(!s.autoVoiceSettings?.modeEnabled&&typeof settings.hints==='boolean'&&settings.hints!==s.hintsEnabled)try{await client.hints(settings.hints);}catch(error){firstError=firstError||error;}
          if(standalone&&!segmentDirty&&segmentIntent===segmentIntentRevision&&validSegment(settings.segment)&&settings.segment!==relaySegment)try{await client.relaySettings(s.testStatus?.relay?.enabled!==false,settings.segment);}catch(error){firstError=firstError||error;}
          if(!firstError&&s.assistId)saveSetting('confirmedAssistId',s.assistId);
          if(firstError)throw firstError;
        }
        // Legacy owner-less lens cache is preserved locally for manual import only.
        // Server echoes are authoritative; reconnect never auto-posts cached lens preferences.
      })().catch(reportError);
    }
    if(s.assistId!==lensShownAssist){lensShownAssist=s.assistId;showLensLink(client.storedLensLink());}
    const lensReady=s.connection==='READY'&&s.ready&&(!standalone||s.testStatus?.relay?.eventOwner==='THIS DEVICE');
    const readyKey=s.assistId+':'+s.epoch;
    if(lensReady&&(!lensWasReady||readyKey!==lensReadyKey)){
      if(readyKey!==lensReadyKey)lensRetryAt=0;
      lensWasReady=true;lensReadyKey=readyKey;lensRestoreGeneration++;lensRestoreAttempts=0;clearTimeout(lensRestoreTimer);
      if(lensRequested)void restoreLensLink();
    }else if(!lensReady){lensWasReady=false;clearTimeout(lensRestoreTimer);}
    if(voice){debug();void resumeCaptureAfterReload(s);}
    if(voice?.isActive()&&!s.autoVoiceSettings?.modeEnabled&&s.role==='PHONE'&&!s.linked&&voice.state.phase==='LISTENING')voice.stop('안경 표시 연결이 끊겨 수음을 중지했습니다.',true);
  }
  const client=window.DisplayConversate.createClient({transcription:true,standalone,testChannel,onChange:render});
  g2Qr=window.DisplayG2Qr?.mount({doc:document,host:window,qr:window.G2AuthQr,origin:location.origin,read:()=>({link:client.storedLensLink(),assistId:client.state.assistId,ready:client.state.ready===true&&client.state.connection==='READY'})});
  focusControls=window.NovaFocusControls?.mount({host:window,document,client,onManualOpen:clearResumeIntent});
  voice=window.DisplayVoice.createCapture({client,continuous:true,autoVoiceConsent:()=>autoPrepared,sttPolicy:()=>settings.sttPolicy||null,segmentSeconds:()=>standalone?(client.state.testStatus?.relay?.segmentSeconds??0):0,deviceId:()=>$('input-device').value,onDeviceFallback:()=>{saveSetting('device',undefined);$('input-device').value='';$('input-label').textContent='저장된 입력 장치를 찾을 수 없어 시스템 기본 입력으로 시작했습니다.';},onChange(s){
    $('microphone').textContent=voice.isActive()?'즉시 수음 중지':resumePending?'폴드6 수음 재개':'폴드6 수음 시작';$('microphone').setAttribute('aria-pressed',String(voice.isActive()));
    $('microphone').disabled=captureStartPending||s.phase==='FINISHING'||!voice.isActive()&&!canCapture(client.state,true);
    $('finish').hidden=!voice.isActive();$('finish').disabled=!voice.isActive();
    $('microphone-status').textContent=s.permission==='denied'?'마이크 권한을 확인해 주세요.':({STARTING:'마이크 권한을 확인하고 있습니다.',LISTENING:'녹음 중 · 언제든 중지할 수 있습니다.',RECONNECTING:'연결을 다시 확인하고 있습니다.',FINISHING:'녹음을 중지하고 마지막 전사를 기다립니다.',OFF:'녹음 중지',ERROR:'수음이 중지됐습니다. 권한과 연결을 확인하고 다시 시작해 주세요.',STALLED:'수음이 중단됐습니다. 휴대폰을 확인해 주세요.'})[s.phase];
    if(standalone){$('microphone-status').textContent=s.message+(s.phase==='ERROR'&&/^[a-z_][a-z0-9_-]{0,63}$/.test(s.errorCode||'')?' (코드: '+s.errorCode+')':'');$('input-level').hidden=!voice.isActive();$('input-level').value=s.level;}
    if(!pages.length)showCaption();
    debug();
    if(s.deviceLabel)$('input-label').textContent='선택 장치: '+s.deviceLabel+' · 장치명은 내장 마이크 증명이 아닙니다. 가까이 말하기 비교로 확인하세요.';
    if(s.errorCode){if(s.permission==='denied')$('error').textContent='마이크 권한을 확인해 주세요.';else reportError({code:s.errorCode});}
  }});
  $('microphone').onclick=()=>{if(captureStartPending)return;const continuation=resumePending;clearResumeIntent();if(voice.isActive()){if(client.state.autoVoiceSettings?.modeEnabled)void stopAutoVoice();else voice.finish();}else if(client.state.autoVoiceSettings?.modeEnabled)$('av-prepare').click();else void startManualCapture(continuation);};
  if($('auto-voice-settings')&&document.createElement){
    $('av-add').onclick=()=>addAutoPhrase();
    $('av-aliases').onclick=()=>{addAutoPhrase({language:'ko',text:'노바'});addAutoPhrase({language:'en',text:'Nova'});};
    $('av-save').onclick=act(async()=>{const next=readAutoVoice(),old=client.state.autoVoiceSettings;
      if(!String($('av-lines').value).trim()||!String($('av-chars').value).trim()||!Number.isInteger(next.hintLines)||next.hintLines<3||next.hintLines>9||!Number.isInteger(next.hintChars)||next.hintChars<200||next.hintChars>500){$('error').textContent='힌트 줄 수는 3~9줄, 힌트 글자는 200~500자 사이 정수로 입력하세요.';return;}
      if(next.modeEnabled&&!next.phrases.some(x=>x.language===next.language))throw Error('auto_voice_phrases_required');
      if(old&&(next.modeEnabled!==old.modeEnabled||next.language!==old.language||next.preset!==old.preset||JSON.stringify(next.phrases)!==JSON.stringify(old.phrases)))await stopAutoVoice();
      try{await client.lensSettings({autoVoiceTrigger:next},false);}catch(error){client.setAutoVoicePresentation(client.state.autoVoiceSettings?.hintsEnabled!==false);throw error;}
      client.setAutoVoicePresentation(next.hintsEnabled);fillAutoVoice(client.state,next);
    });
    $('av-hints').onchange=act(async()=>{const enabled=$('av-hints').checked;
      try{await client.lensSettings({autoVoiceTrigger:{hintsEnabled:enabled}},false);}catch(error){const truth=client.state.autoVoiceSettings?.hintsEnabled!==false;$('av-hints').checked=truth;client.setAutoVoicePresentation(truth);throw error;}
      client.setAutoVoicePresentation(enabled);});
    $('av-mode').onchange=act(async()=>{if(!$('av-mode').checked){await stopAutoVoice();await client.lensSettings({autoVoiceTrigger:{modeEnabled:false}},false);}});
    $('av-reset').onclick=act(async()=>{const draft=readAutoVoice();await stopAutoVoice();await client.lensSettings({autoVoiceTrigger:{restoreDefaults:true}},false);fillAutoVoice(client.state,draft);});
    $('av-prepare').onclick=act(async()=>{
      const p=client.state.autoVoiceSettings;if(!p?.modeEnabled||!p.phrases?.some(x=>x.language===p.language))throw Error('auto_voice_phrases_required');
      if(!$('av-informed').checked||!$('av-consent').checked)throw Error('auto_voice_consent_required');
      const policy=settings.sttPolicy;if(p.language==='en'&&(policy?.engine!=='soniox'||policy.allowedFallbacks?.some(x=>x!=='soniox')))throw Error('stt_language_unsupported');
      autoPrepared=true;client.setAutoVoicePresentation(p.hintsEnabled);await startManualCapture();if(!voice.isActive())autoPrepared=false;
    });
    $('av-stop').onclick=()=>{void stopAutoVoice();};
    $('av-test').onclick=()=>{const p=readAutoVoice(),normalize=x=>String(x).normalize('NFC').trim().replace(/\s+/gu,' ').toLocaleLowerCase('und'),text=normalize($('av-test-input').value);
      const match=p.phrases.filter(x=>x.language===p.language&&normalize(x.text)&&text.includes(normalize(x.text))).sort((a,b)=>Array.from(normalize(b.text)).length-Array.from(normalize(a.text)).length)[0];
      $('av-test-result').textContent=match?'일치 · '+match.text:'일치하는 문구 없음';
    };
  }
  if($('context-file')){
    const loadContextFile=act(async()=>{
      const file=$('context-file').files?.[0];if(!file)return;
      try{
        if(file.size>32000||!file.name.toLowerCase().endsWith('.txt'))throw Error('context_limit');
        let bytes;try{bytes=await file.arrayBuffer();}catch{throw Error('context_file_unreadable');}
        let text;try{text=new TextDecoder('utf-8',{fatal:true}).decode(bytes);}catch{throw Error('context_limit');}
        if(text.length>8000)throw Error('context_limit');
        if(voice.isActive())await voice.finish();
        await client.background(text);$('context-status').textContent='배경 TXT 준비됨 · '+text.length+'자 · 힌트 켜기를 선택하면 사용합니다.';
      }finally{$('context-file').value='';}
    });
    $('context-file').onchange=event=>{if(busy)$('context-file').value='';return loadContextFile(event);};
    $('clear-context').onclick=act(async()=>{if(voice.isActive())await voice.finish();await client.background('');$('context-status').textContent='배경을 지웠습니다.';});
  }
  $('finish').onclick=act(()=>voice.finish(),true);
  showLensLink(client.storedLensLink());
  const preview=$('lens-preview'),previewFrame=$('lens-preview-frame'),previewViewport=$('lens-preview-viewport');
  const previewKey='awx.display.lensPreview.'+(testChannel||'live');let previewObserver=null;
  function scaleLensPreview(){
    if(!previewViewport||previewViewport.hidden)return;
    const size=Math.min(600,previewViewport.clientWidth);
    previewFrame.style.transform='scale('+(size/600)+')';previewViewport.style.height=size+'px';
  }
  function closeLensPreview(){
    if(!previewFrame)return;
    previewObserver?.disconnect();previewObserver=null;
    previewFrame.src='about:blank';previewViewport.hidden=true;
  }
  function lensPreviewToken(value){
    const input=(value||'').trim();if(/^[a-f0-9]{64}$/.test(input))return input;
    try{
      const view=new URLSearchParams(new URL(input,location.href).hash.slice(1)).get('view')||'';
      return /^[a-f0-9]{64}$/.test(view)?view:'';
    }catch{return '';}
  }
  function savedLensPreview(){
    try{const saved=JSON.parse(localStorage.getItem(previewKey)||'null');if(/^[a-f0-9]{64}$/.test(saved?.token||''))return saved.token;}catch{}
    return '';
  }
  function showSavedLensPreview(){
    const savedPreview=savedLensPreview();$('lens-preview-address').placeholder=savedPreview?'저장됨 · …'+savedPreview.slice(-6):'안경 연결 주소 또는 토큰';
    if(!preview.open)$('lens-preview-note').textContent=savedPreview?$('lens-preview-address').placeholder:'';
  }
  function forgetLensPreview(note){
    try{localStorage.removeItem(previewKey);}catch{}
    closeLensPreview();preview.open=false;$('lens-preview-address').value='';showSavedLensPreview();
    $('lens-preview-tab').hidden=true;$('lens-preview-tab').removeAttribute('href');$('lens-preview-note').textContent=note;
  }
  if(preview&&previewFrame&&previewViewport){
    showSavedLensPreview();
    previewFrame.onload=()=>{
      previewObserver?.disconnect();previewObserver=null;if(previewFrame.src==='about:blank')return;
      try{
        const doc=previewFrame.contentDocument,status=doc?.getElementById('status');if(!status)return;
        const check=()=>{if(previewFrame.contentDocument===doc&&/^Lens link (invalid|expired|denied)\./.test(status.textContent||''))forgetLensPreview('주소를 다시 붙여넣으세요');};
        if(typeof MutationObserver==='function'){previewObserver=new MutationObserver(check);previewObserver.observe(status,{childList:true,subtree:true,characterData:true});}check();
      }catch{}
    };
    $('lens-preview-open').onclick=()=>{
      const input=$('lens-preview-address').value.trim(),stored=client.storedLensLink()?.token||'';
      const candidate=input||(/^[a-f0-9]{64}$/.test(stored)?stored:savedLensPreview());
      const token=lensPreviewToken(candidate);let url;
      if(standalone&&testChannel){
        url=new URL('meta/index.html',location.href);url.search=new URLSearchParams({clientRole:'test',channel:testChannel,preview:'1'}).toString();
      }else{
        if(!/^[a-f0-9]{64}$/.test(token)){
          closeLensPreview();$('lens-preview-tab').hidden=true;$('lens-preview-tab').removeAttribute('href');
          $('lens-preview-note').textContent='먼저 안경 연결 주소 만들기를 누르세요';return;
        }
        url=new URL('meta/index.html',location.href);url.hash='view='+token+'&preview=1';
      }
      if(token){try{localStorage.setItem(previewKey,JSON.stringify({token,savedAt:Date.now()}));}catch{}showSavedLensPreview();}
      $('lens-preview-address').value='';$('lens-preview-note').textContent=token?'안경 화면 · …'+token.slice(-6):'테스트 안경 화면';
      $('lens-preview-tab').href=url.href;$('lens-preview-tab').hidden=false;
      preview.open=true;previewViewport.hidden=false;previewFrame.src=url.href;scaleLensPreview();
    };
    $('lens-preview-close').onclick=()=>{closeLensPreview();preview.open=false;};
    if($('lens-preview-clear'))$('lens-preview-clear').onclick=()=>forgetLensPreview('저장된 주소를 지웠습니다.');
    preview.addEventListener('toggle',()=>{if(!preview.open)closeLensPreview();});
    if(window.ResizeObserver)new window.ResizeObserver(scaleLensPreview).observe(previewViewport);
    window.addEventListener('resize',scaleLensPreview);window.addEventListener('pagehide',closeLensPreview);
  }
  if(typeof settings.device==='string'&&settings.device){$('input-device').add(new Option('저장된 입력 장치',settings.device));$('input-device').value=settings.device;}
  if(validSegment(settings.segment)){$('segment-preset').value=['0','5','10','15'].includes(String(settings.segment))?String(settings.segment):'custom';$('segment-custom').value=settings.segment;$('segment-custom').hidden=$('segment-preset').value!=='custom';}
  if($('connect-lens'))$('connect-lens').onclick=act(()=>{lensRestoreAttempts=0;return restoreLensLink();},false,'pair');
  if($('copy-lens'))$('copy-lens').onclick=async event=>{event?.preventDefault();try{if(typeof navigator.clipboard?.writeText!=='function')throw Error('clipboard_unavailable');await navigator.clipboard.writeText($('lens-address').value);$('lens-link-note').textContent='연결 주소를 복사했습니다. 안경에 이 주소를 등록하세요.';}catch{reportError(Error('clipboard_unavailable'));}};
  $('pair').onclick=act(async()=>{const p=await client.pairingCode();if(!/^\d{6}$/.test(p.code)||!Number.isFinite(p.validForMs))throw Error('invalid_pair_response');$('pair-panel').hidden=false;$('pair-form').hidden=true;$('pair-message').textContent='연결 번호 '+p.code+' · 폴드6에서 같은 주소를 열고 ‘휴대폰에서 수음’을 선택하세요. 2분 동안 유효합니다.';clearTimeout(codeTimer);codeTimer=setTimeout(()=>{$('pair-message').textContent='연결 번호가 만료됐습니다. 휴대폰 연결을 다시 선택하세요.';},Math.min(120000,p.validForMs));$('pair-close').focus();},false,'pair');
  $('phone-mode').onclick=()=>{phoneMode=true;render(client.state);$('pair-panel').hidden=false;$('pair-form').hidden=false;$('pair-message').textContent='안경의 연결 번호를 입력해 주세요.';$('pair-code').focus();};
  $('pair-form').onsubmit=act(async()=>{await client.join($('pair-code').value);$('pair-code').value='';$('pair-form').hidden=true;},false,'pair');
  $('approve').onclick=act(()=>client.approve(),false,'pair');
  $('pair-close').onclick=()=>{$('pair-panel').hidden=true;$('caption-card').focus();};
  $('unlink').onclick=act(async()=>{clearResumeIntent();await voice.stop();await client.unlink();phoneMode=false;client.pause();client.start();},false,'pair');
  $('hints').onclick=act(async()=>{const enabled=!client.state.hintsEnabled;await client.hints(enabled);saveSetting('hints',enabled);});
  $('stop').onclick=act(async()=>{await Promise.all([voice.stop(),focusControls?.active()?focusControls.close():undefined]);if(!standalone&&client.state.linked)await client.stopAudio();},true);
  $('reconnect').hidden=false;$('reconnect').onclick=act(async()=>{await voice.reconnect();},false,'pair');
  if(standalone&&$('broadcast')){
    if(testChannel)$('display-url').href='meta/index.html?clientRole=test&channel='+encodeURIComponent(testChannel);
    $('broadcast').onclick=act(()=>client.relaySettings(client.state.testStatus?.relay?.enabled===false,client.state.testStatus?.relay?.segmentSeconds??0));
    $('segment-preset').onchange=()=>{segmentIntentRevision++;segmentDirty=true;$('segment-custom').hidden=$('segment-preset').value!=='custom';};
    $('segment-custom').oninput=()=>{segmentIntentRevision++;segmentDirty=true;};
    $('segment-apply').onclick=act(()=>{const preset=$('segment-preset').value,raw=preset==='custom'?String($('segment-custom').value).trim():preset,seconds=Number(raw);if(preset==='custom'&&(!raw||!Number.isInteger(seconds)||seconds<5||seconds>60)){$('error').textContent='사용자 지정 구간은 5~60초 사이 정수로 입력하세요.';return;}return client.relaySettings(client.state.testStatus?.relay?.enabled!==false,seconds).then(()=>{segmentDirty=false;saveSetting('segment',seconds);});});
  }
  let lensPrefsSeen=false,lensPrefsScope='',lensPrefsAssistId='',lensDraftAssistId='',lensDraftRevision=0,lensHydratedVersion=null,lensEchoData=null;
  const lensFieldIds=['ld-cap-font','ld-hint-font','ld-cap-lines','ld-cap-ttl','ld-hint-lines','ld-hint-ttl','ld-auto-page','ld-quiet','ld-cooldown','ld-force','ld-hint-chars'];
  const contextFieldIds=['hc-history','hc-topic','hc-window','hc-chars','hc-tokens'];
  const lensGeometryIds=['ld-cap-font','ld-hint-font','ld-cap-lines','ld-hint-lines'],lensDirty=new Map(),lensHydrated=new Map();
  const lensFieldSpec=[['ld-cap-font',d=>d.transcriptFontPx??26],['ld-hint-font',d=>d.hintFontPx??26],['ld-cap-lines',d=>Math.max(3,d.transcriptMaxLines??4)],['ld-cap-ttl',d=>(d.transcriptTtlMs??20000)/1000],['ld-hint-lines',d=>d.hintPageLines??11],['ld-hint-ttl',d=>(d.hintTtlMs??20000)/1000],['ld-auto-page',d=>(d.autoPageMs??5000)/1000],['ld-quiet',d=>(d.triggerQuietMs??2500)/1000],['ld-cooldown',d=>(d.cueCooldownMs??10000)/1000],['ld-force',d=>(d.forceAfterMs??180000)/1000],['ld-hint-chars',d=>d.hintTargetChars??1000]];
  const contextFieldSpec=[['hc-history',d=>d.historyEnabled!==false,'checked'],['hc-topic',d=>d.topicResetEnabled!==false,'checked'],['hc-window',d=>(d.historyWindowMs??0)/1000],['hc-chars',d=>d.historyMaxChars??0],['hc-tokens',d=>d.historyMaxTokens??0]];
  const lensSpecMap=new Map([...lensFieldSpec,...contextFieldSpec].map(([id,echo,prop])=>[id,{echo,prop:prop||'value'}]));
  function markLensDraft(id){
    if(id==='ld-hint-font-range')id='ld-hint-font';
    const assistId=client.state?.assistId||'';
    if(lensDraftAssistId&&assistId&&lensDraftAssistId!==assistId)lensDirty.clear();
    lensDraftAssistId=assistId||lensDraftAssistId;lensDirty.set(id,++lensDraftRevision);
  }
  for(const id of [...lensFieldIds,...contextFieldIds,'ld-hint-font-range','ld-preset']){
    const input=$(id);input?.addEventListener?.('input',()=>markLensDraft(id));input?.addEventListener?.('change',()=>markLensDraft(id));
  }
  function lensDraftSnapshot(ids){return {assistId:client.state?.assistId||'',scope:lensPrefsScope,revisions:ids.map(id=>[id,lensDirty.get(id)])};}
  function acknowledgeLensDraft(snapshot){
    if(snapshot.assistId&&snapshot.assistId!==(client.state?.assistId||'')||snapshot.scope&&lensPrefsScope&&snapshot.scope!==lensPrefsScope)return false;
    for(const [id,revision] of snapshot.revisions)if(lensDirty.get(id)===revision)lensDirty.delete(id);
    return true;
  }
  function hydrateLensInput(id,value,property='value'){const input=$(id);if(input&&!lensDirty.has(id)){input[property]=value;lensHydrated.set(id,String(value));}}
  // 이전 에코 수화값 그대로인 비편집 필드는 최신 에코가 앞섰을 때 재전송하지 않는다(동시 페이지 덮어쓰기 방지).
  function lensStale(id){const h=lensHydrated.get(id),s=lensSpecMap.get(id),input=s&&$(id);return h!==undefined&&!lensDirty.has(id)&&!!input&&String(input[s.prop])===h&&!!lensEchoData&&String(s.echo(lensEchoData))!==h;}
  function lensUnchanged(ids){return ids.every(id=>{const h=lensHydrated.get(id),s=lensSpecMap.get(id),input=s&&$(id);return !lensDirty.has(id)&&h!==undefined&&!!input&&String(input[s.prop])===h;});}
  function lensError(field){const e=Error('invalid_lens_settings');if(field)e.field=field;return e;}
  function lensVal(id,field){const raw=String($(id).value??'').trim();if(!raw||!/^[0-9]+$/.test(raw))throw lensError(field);const v=Number(raw);if(!Number.isSafeInteger(v))throw lensError(field);return v;}
  function lensRangeVal(id,field,min,max){const v=lensVal(id,field);if(v<min||v>max)throw lensError(field);return v;}
  function fontPreview(){const value=String($('ld-hint-font')?.value??'');if(!/^[0-9]+$/.test(value)||Number(value)<20||Number(value)>36)return;
    if($('ld-hint-font-range'))$('ld-hint-font-range').value=value;if($('ld-font-preview'))$('ld-font-preview').style.fontSize=value+'px';}
  if($('ld-hint-font'))$('ld-hint-font').oninput=fontPreview;
  if($('ld-hint-font-range'))$('ld-hint-font-range').oninput=()=>{$('ld-hint-font').value=$('ld-hint-font-range').value;fontPreview();};
  function lensSeconds(id,allowOff,min,max){const raw=(($(id)&&$(id).value)||'').trim();if(!raw)return null;const v=Number(raw);const lo=min??0,hi=max??100;if(!Number.isFinite(v)||v<lo||v>hi||(!allowOff&&v===0))throw Error('lens_seconds_range');if(id!=='ld-quiet'&&!Number.isInteger(v))throw Error('lens_seconds_range');return v;}
  function readLensPatch(){
    const rd=(id,fn)=>lensStale(id)?null:fn();
    const p={},font=rd('ld-cap-font',()=>lensRangeVal('ld-cap-font','transcriptFontPx',20,36)),hint=rd('ld-hint-font',()=>lensRangeVal('ld-hint-font','hintFontPx',20,36)),cap=rd('ld-cap-lines',()=>lensRangeVal('ld-cap-lines','transcriptMaxLines',3,8)),lines=rd('ld-hint-lines',()=>lensRangeVal('ld-hint-lines','hintPageLines',4,13)),capTtl=rd('ld-cap-ttl',()=>lensSeconds('ld-cap-ttl')),ttl=rd('ld-hint-ttl',()=>lensSeconds('ld-hint-ttl')),auto=rd('ld-auto-page',()=>lensSeconds('ld-auto-page',true)),chars=rd('ld-hint-chars',()=>lensRangeVal('ld-hint-chars','hintTargetChars',240,1100));
    const quiet=rd('ld-quiet',()=>lensSeconds('ld-quiet',false,0.5,30)),cool=rd('ld-cooldown',()=>lensSeconds('ld-cooldown',false,1,120)),force=rd('ld-force',()=>lensSeconds('ld-force',false,1,600));
    if(font!=null)p.transcriptFontPx=font;if(hint!=null)p.hintFontPx=hint;if(cap!=null)p.transcriptMaxLines=cap;if(lines!=null)p.hintPageLines=lines;
    if(capTtl!=null)p.transcriptTtlMs=capTtl*1000;if(ttl!=null)p.hintTtlMs=ttl*1000;if(auto!=null)p.autoPageMs=auto*1000;if(chars!=null)p.hintTargetChars=chars;
    if(quiet!=null)p.triggerQuietMs=Math.round(quiet*1000);if(cool!=null)p.cueCooldownMs=cool*1000;if(force!=null)p.forceAfterMs=force*1000;
    return p;
  }
  function fillLensInputs(d){
    if(!$('ld-apply')||!d)return;
    for(const [id,echo] of lensFieldSpec)hydrateLensInput(id,echo(d));
    const preset=$('ld-preset');
    if(preset&&!lensDirty.has('ld-preset')){
      const values=[d.transcriptFontPx,d.hintFontPx,d.transcriptMaxLines,d.hintPageLines];
      const presets=[['DEFAULT',26,26,4,11],['READ_EASY',30,30,8,8],['DENSE',22,22,8,13]];
      const matches=values.every(Number.isSafeInteger)
        ?presets.filter(row=>values.every((value,index)=>value===row[index+1])):[];
      preset.value=matches.length===1?matches[0][0]:'';
    }
    if($('ld-preset')&&!lensDirty.has('ld-preset')&&lensGeometryIds.some(id=>lensDirty.has(id)))$('ld-preset').value='';
    fontPreview();
  }
  function readContextPatch(){
    const rd=(id,fn)=>lensStale(id)?null:fn();
    const p={},hist=rd('hc-history',()=>$('hc-history').checked),topic=rd('hc-topic',()=>$('hc-topic').checked);
    if(hist!=null)p.historyEnabled=hist;if(topic!=null)p.topicResetEnabled=topic;
    const window=rd('hc-window',()=>lensVal('hc-window','historyWindowMs')),chars=rd('hc-chars',()=>lensVal('hc-chars','historyMaxChars')),tokens=rd('hc-tokens',()=>lensVal('hc-tokens','historyMaxTokens'));
    if(window!=null){if(window!==0&&(window<5||window>300))throw Error('context_range');p.historyWindowMs=window*1000;}
    if(chars!=null){if(chars!==0&&(chars<200||chars>8192))throw Error('context_range');p.historyMaxChars=chars;}
    if(tokens!=null){if(tokens!==0&&(tokens<50||tokens>4096))throw Error('context_range');p.historyMaxTokens=tokens;}
    return p;
  }
  function fillContextInputs(d){
    if(!$('hc-apply')||!d)return;
    for(const [id,echo,prop] of contextFieldSpec)hydrateLensInput(id,echo(d),prop||'value');
  }
  if($('ld-apply')){
    $('ld-apply').onclick=act(async()=>{if(lensUnchanged(lensFieldIds))return;const patch=readLensPatch(),draft=lensDraftSnapshot(lensFieldIds),res=await client.lensSettings(patch,false);const applied=res?.testStatus?.lensDisplay;if(applied&&acknowledgeLensDraft(draft)){fillLensInputs(applied);saveSetting('lensDisplay',{...(settings.lensDisplay||{}),...applied});fontPreview();}});
    if($('ld-hint-font-reset'))$('ld-hint-font-reset').onclick=act(async()=>{const draft=lensDraftSnapshot(['ld-hint-font']),res=await client.lensSettings({hintFontPx:26},false);const applied=res?.testStatus?.lensDisplay;if(applied&&acknowledgeLensDraft(draft)){fillLensInputs(applied);saveSetting('lensDisplay',{...(settings.lensDisplay||{}),...applied});fontPreview();}});
    $('ld-reset').onclick=act(async()=>{const draft=lensDraftSnapshot([...lensFieldIds,...contextFieldIds,'ld-preset']),res=await client.lensSettings(null,true);if(acknowledgeLensDraft(draft)){saveSetting('lensDisplay',undefined);lensPrefsSeen=false;const applied=res?.testStatus?.lensDisplay;if(applied){fillLensInputs(applied);fillContextInputs(applied);}}});
    if($('ld-preset-apply'))$('ld-preset-apply').onclick=act(async()=>{
      const preset=$('ld-preset')?.value;if(!preset)return;
      const draft=lensDraftSnapshot(['ld-preset',...lensGeometryIds]),res=await client.lensSettings({preset},false);
      const applied=res?.testStatus?.lensDisplay;
      if(applied&&typeof applied==='object'){if(acknowledgeLensDraft(draft)){fillLensInputs(applied);saveSetting('lensDisplay',{...(settings.lensDisplay||{}),...applied,preset});}}
      else saveSetting('lensDisplay',{...(settings.lensDisplay||{}),preset});
    });
  }
  if($('hc-apply')){
    $('hc-apply').onclick=act(async()=>{if(lensUnchanged(contextFieldIds))return;const patch=readContextPatch(),draft=lensDraftSnapshot(contextFieldIds),res=await client.lensSettings(patch,false);if(acknowledgeLensDraft(draft)){const applied=res?.testStatus?.lensDisplay;if(applied){fillContextInputs(applied);saveSetting('lensDisplay',{...(settings.lensDisplay||{}),...Object.fromEntries(['historyEnabled','topicResetEnabled','historyWindowMs','historyMaxChars','historyMaxTokens'].filter(k=>k in applied).map(k=>[k,applied[k]]))});}}});
    $('hc-reset').onclick=act(async()=>{await client.contextReset();$('hc-status').textContent='새 맥락 시작 · 이전 대화는 다음 힌트에 들어가지 않습니다. 수음과 전사는 계속됩니다.';});
  }
  $('refresh-devices').onclick=act(async()=>{if(!navigator.mediaDevices?.enumerateDevices)throw Error('microphone_device_missing');const items=await navigator.mediaDevices.enumerateDevices();const selected=$('input-device').value;$('input-device').replaceChildren(new Option('시스템 기본 입력',''));let n=0;for(const d of items)if(d.kind==='audioinput'&&d.deviceId)$('input-device').add(new Option(d.label||'입력 장치 '+(++n),d.deviceId));$('input-device').value=selected;});
  $('input-device').onchange=()=>{saveSetting('device',$('input-device').value);if(voice.isActive())voice.stop('장치를 바꿨습니다. 선택한 장치로 수음을 다시 시작하세요.');};
  navigator.mediaDevices?.addEventListener?.('devicechange',()=>{void voice.deviceChanged();});
  const remoteInput=window.AwRemoteInput?.init?.({document,location,keyboard:false,
    onAction:(action)=>{
      if(historyAction(action))return;
      if(action==='BACK'){if(focusControls?.active()){void focusControls.close();return;}$('pair-panel').hidden=true;$('stop').click();return;}
      if(action==='SELECT'){const el=document.activeElement;if(el===$('caption-card')&&pages.length){page=Math.min(pages.length-1,page+1);showCaption();}else if(el?.click&&el!==document.body)el.click();return;}
      if(action==='SCROLL_UP'||action==='SCROLL_DOWN'){const scope=focusControls?.active()?$('nova-fold'):$('pair-panel').hidden?document:$('pair-panel');const controls=[...scope.querySelectorAll('.focusable')].filter(e=>!e.disabled&&e.getClientRects().length);const i=controls.indexOf(document.activeElement),step=action==='SCROLL_UP'?-1:1;controls[(i+step+controls.length)%controls.length]?.focus();return;}
    }});
  document.addEventListener('keydown',event=>{
    if(event.target.closest?.('#conversation-history'))return;
    const inField=['INPUT','SELECT','TEXTAREA'].includes(event.target.tagName);
    // 입력 필드 타이핑 키는 중재하지 않는다(원래 동작 유지). Escape는 필드에서도 패널 닫기.
    const r=(inField&&event.key!=='Escape')?undefined:remoteInput?.ingest({source:'HID',type:'key',value:event.key});
    if(r&&r.accepted===false&&r.reason!=='unknown-event'){event.preventDefault();return;} // 중복·우선순위 억제
    if(r&&r.accepted===true&&r.action){event.preventDefault();return;} // onAction이 처리
    if(['INPUT','SELECT','TEXTAREA'].includes(event.target.tagName))return;
    if(event.target===$('caption-card')&&['ArrowLeft','ArrowRight'].includes(event.key)&&pages.length){event.preventDefault();page=Math.min(pages.length-1,Math.max(0,page+(event.key==='ArrowRight'?1:-1)));showCaption();return;}
    if(event.key==='ArrowLeft'||event.key==='ArrowRight'){event.preventDefault();const scope=$('pair-panel').hidden?document:$('pair-panel');const controls=[...scope.querySelectorAll('.focusable')].filter(e=>!e.disabled&&e.getClientRects().length);const i=controls.indexOf(document.activeElement),step=event.key==='ArrowLeft'?-1:1;controls[(i+step+controls.length)%controls.length]?.focus();}
  });
  document.addEventListener('visibilitychange',()=>{
    if(document.hidden){if(!standalone&&client.state.role!=='PHONE')client.pause();if(voice.isActive())$('microphone-status').textContent='수음 중에는 휴대폰 화면을 유지해 주세요. 일시 중단되면 입력을 기다렸다가 이어갑니다.';}
    else{client.pause();client.start();voice.setFocusActive?.(!!client.state.focus?.active);if(voice.isActive())void voice.resume();}
  });
  window.addEventListener('online',()=>{void voice.reconnect();});
  // Only a fresh document can resume manual capture; bfcache restores the connection alone.
  window.addEventListener('pagehide',()=>{saveResumeIntent();resumeAllowed=false;resumeAttempt++;lensRestoreGeneration++;voice.setFocusActive?.(false);voice.stop();client.dispose();clearTimeout(codeTimer);clearTimeout(lensRestoreTimer);});
  window.addEventListener('pageshow',event=>{if(event.persisted){resumeAllowed=false;client.start();}});
  $('caption-card').focus();client.start();
})();
