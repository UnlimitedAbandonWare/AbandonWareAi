(function(root,factory){if(typeof module==='object'&&module.exports)module.exports=factory();else root.NovaFocusControls=factory();})(typeof globalThis!=='undefined'?globalThis:this,function(){
  'use strict';
  // Ephemeral only. Legacy IndexedDB data is preserved but never read or replayed.
  function createCache(host){
    let current='',row=null,timer=null,expires=0;
    const now=()=>host.Date?.now?.()??Date.now();
    function clear(){if(timer!==null)host.clearTimeout?.(timer);timer=null;row=null;current='';expires=0;}
    async function access(scope,change){
      if(!/^[a-f0-9]{64}$/.test(scope||''))return null;
      if(current!==scope||now()>=expires)clear();
      if(!row){current=scope;row={pages:{},outbox:[]};}
      if(change)change(row);
      expires=now()+300000;
      if(timer!==null)host.clearTimeout?.(timer);
      timer=host.setTimeout?.(clear,300000)??null;
      return JSON.parse(JSON.stringify(row));
    }
    return {read:scope=>access(scope),change:(scope,fn)=>access(scope,fn),clear};
  }
  function mount({host=globalThis,document=host.document,client,onManualOpen=()=>{},cache=createCache(host)}){
    function cameraAliasesFromText(text,settings){
      const raw=text.trim(),aliases=raw?raw.split(/\r?\n/).map(s=>s.trim().normalize('NFC')):[];
      const key=s=>String(s??'').trim().normalize('NFC').toLowerCase(),keys=aliases.map(key);
      const commands=[settings.wakeWord,settings.cameraWakeWord??'\uB370\uBE48',settings.exitWord??'\uD074\uB9B0',settings.lunaWord??'\uB8E8\uB098'].map(key);
      if(aliases.length>8||new Set(keys).size!==keys.length||aliases.some((s,i)=>!s||[...s].length>16||/[\u0000-\u001f\u007f-\u009f]/.test(s)||commands.includes(keys[i])))throw Error('invalid_nova_camera_aliases');
      return aliases;
    }
    // 텍스트 호출 별칭 — 사진 별칭과 같은 규칙이며 다른 호출어·사진 별칭과도 겹칠 수 없다.
    function wakeAliasesFromText(text,settings){
      const raw=text.trim(),aliases=raw?raw.split(/\r?\n/).map(s=>s.trim().normalize('NFC')):[];
      const key=s=>String(s??'').trim().normalize('NFC').toLowerCase(),keys=aliases.map(key);
      const commands=[settings.wakeWord,settings.cameraWakeWord??'데빈',settings.exitWord??'클린',settings.lunaWord??'루나',...(settings.cameraAliases||[])].map(key);
      if(aliases.length>8||new Set(keys).size!==keys.length||aliases.some((s,i)=>!s||[...s].length>16||/[\u0000-\u001f\u007f-\u009f]/.test(s)||commands.includes(keys[i])))throw Error('invalid_nova_wake_aliases');
      return aliases;
    }
    const $=id=>document.getElementById(id),panel=$('nova-fold');
    if(!panel||!host.NovaFocus)return null;
    const lens=host.NovaDisplayLens?.mount({host,document,client});
    let loaded='',loading=false,stored=null,settingsBusy=false,settingsEdits=0,cursor=null,historyJob=null,pendingInput=null,inputJob=null;
    let settingsReadId=0,activeSettingsRead=0,settingsPaintedEdits=0,settingsDraftScope='',settingsOwnedReady=false;
    const dirtySettingsIds=new Set();
    let lunaStructuredScripts=[],lunaSerializedText='';
    let cacheScope='',scopeEpoch=0,reconcileBusy=false,disposed=false,settingsAttempts=0,wasActive=false,memoryDraft=null,memoryBusy=false,transportScope='',gestureHandled='',gestureLocalBlocked=false,gestureEpoch=0,gestureJob=null;
    // OFF 의도는 서버 저장 성공과 무관하게 이 기기의 촬영을 즉시 차단한다. ON은 저장 성공 뒤에만 해제된다.
    let snapshotLocalBlocked=false,cameraLocalBlocked=false,snapshotEpoch=0,catalogLoaded=false,catalogBusy=false,catalogRows=[],catalogGeneration=0,catalogAbort=null;
    let fallbackPreference=false; // Stored general-mode preference; strict mode shows effective OFF.
    let manualOpenJob=null;
    const modelInputs=['nf-answer-model','nf-answer-backup-1','nf-answer-backup-2','nf-answer-backup-3'];
    const captureJobs=new Map();
    let snapshotNotice=null,captureActivation='',sessionCameraMode=false;
    const snapshotter=host.DisplaySnapshot?host.DisplaySnapshot.createSnapshotter({navigator:host.navigator,document}):null;
    // 워치 카메라 모드 — 카메라가 하나뿐인 장치(회전 카메라 워치)에서 후면 검증 없이 한 장을 보낸다.
    // 프로필은 이 기기 localStorage에만 저장한다 — 서버 공유 설정에 넣으면 폰의 rear-strict가 깨진다.
    const camProfileKey='awx.display.camProfile';
    // 촬영 장치 기본은 항상 폴드6 후면(FOLD_REAR). 저장값이 없거나 알 수 없는 값이면 기본으로 되돌린다.
    const SNAP_SOURCE_VALUES=new Set(['FOLD_REAR','DUAL','META_GLASSES']);
    const normSnapSource=v=>SNAP_SOURCE_VALUES.has(v)?v:'FOLD_REAR';
    let cameraProfile=host.DisplaySnapshot?.resolveCameraProfile?.({search:host.location?.search||'',read:key=>{try{return host.localStorage?.getItem?.(key)||null;}catch{return null;}}})||'rear-strict';
    const watchMode=cameraProfile==='single-any';
    let wakeLock=null,wakeLockState='off',watchClockTimer=null;
    const watchBar=watchMode?(()=>{
      const bar=document.createElement('section');bar.id='awx-watch-status';bar.setAttribute('role','status');
      for(const [id,cls] of [['awx-watch-clock','awx-watch-clock'],['awx-watch-conn','awx-watch-line'],['awx-watch-shot','awx-watch-line'],['awx-watch-guide','awx-watch-line awx-watch-guide'],['awx-watch-compat','awx-watch-line awx-watch-compat']]){
        const p=document.createElement('p');p.id=id;p.className=cls;bar.append(p);
      }
      document.body?.append(bar);
      const clock=bar.querySelector('#awx-watch-clock');
      const tick=()=>{const d=new (host.Date||Date)();clock.textContent=[d.getHours(),d.getMinutes(),d.getSeconds()].map(v=>String(v).padStart(2,'0')).join(':');};
      tick();watchClockTimer=host.setInterval?.(tick,1000)??null;
      try{document.documentElement.classList.add('awx-watch-cam');}catch{}
      return {conn:bar.querySelector('#awx-watch-conn'),shot:bar.querySelector('#awx-watch-shot'),guide:bar.querySelector('#awx-watch-guide'),compat:bar.querySelector('#awx-watch-compat'),el:bar};
    })():null;
    function watchDiag(event,detail){try{host.console?.debug?.('[AWX][watch-cam]',event,{profile:cameraProfile,wakeLock:wakeLockState,...(detail||{})});}catch{}}
    function watchConn(text){if(watchBar)watchBar.conn.textContent=text||'';}
    function watchGuide(text){if(watchBar)watchBar.guide.textContent=text||'';}
    async function requestWakeLock(){
      if(!watchMode)return;
      const r=await (host.DisplaySnapshot?.requestWatchWakeLock?.({nav:host.navigator})||Promise.resolve({state:'unsupported',lock:null}));
      wakeLock=r.lock;wakeLockState=r.state;watchDiag('wake_lock',{state:r.state});updateCompatLine();
      if(wakeLock)wakeLock.addEventListener?.('release',()=>{wakeLock=null;if(wakeLockState==='held')wakeLockState='released';watchDiag('wake_lock',{state:'released'});updateCompatLine();});
    }
    async function watchPermissionGuide(){
      try{
        const p=await host.navigator?.permissions?.query?.({name:'camera'});
        if(!p)return;
        watchGuide(p.state==='granted'?'':messages.watch_camera_grant);
        p.addEventListener?.('change',()=>watchGuide(p.state==='granted'?'':messages.watch_camera_grant));
      }catch{/* permissions 미지원 — 첫 촬영 실패 문구가 안내를 대신한다 */}
    }
    function watchErrorGuide(code){
      if(!watchMode)return '';
      if(code==='camera_rear_unverified')return ' '+messages.watch_camera_unverified;
      if(code==='permission_denied')return ' '+messages.watch_camera_denied;
      if(code==='camera_unavailable')return ' '+messages.watch_camera_notfound;
      return '';
    }
    // WP1 호환 진단 — 첫 진입 시 Chrome 버전·카메라·화면유지를 한 줄로 표시한다(서버 전송 없음).
    const compatReport=host.DisplayCompat?.probe?.({nav:host.navigator,win:host})||null;
    function updateCompatLine(){if(!watchBar||!compatReport)return;watchBar.compat.textContent=host.DisplayCompat?.line?.(compatReport,{wakeState:wakeLockState==='off'?(compatReport.checks?.wakeLock?'지원':'없음'):wakeLockState})||'';}
    if(watchMode){watchConn('워치 카메라 대기');updateCompatLine();watchDiag('compat',compatReport?{chrome:compatReport.chromeMajor,android:compatReport.androidMajor,missing:compatReport.missing}:null);
      // wakeLock 거부/미지원이면 compat 줄에 경고가 남고, 화면 탭으로 재요청한다(꼼수 금지).
      watchBar.el?.addEventListener?.('click',()=>{if(!wakeLock)void requestWakeLock();});
      void watchPermissionGuide();void requestWakeLock();}
    else void (async()=>{ // 자동 감지는 추천만 — 적용 여부는 사용자가 토글로 정한다.
      const edge=Math.min(host.screen?.width||0,host.screen?.height||0)||Math.min(host.innerWidth||0,host.innerHeight||0);
      if(await host.DisplaySnapshot?.watchCameraLikely?.({nav:host.navigator,shortEdge:edge})){
        const hint=$('nf-watch-camera-hint');if(hint)hint.textContent='카메라가 하나뿐인 작은 화면입니다. 워치라면 워치 카메라 모드를 켜세요.';
      }
    })();
    const watchToggle=$('nf-watch-camera');if(watchToggle)watchToggle.checked=watchMode;
    $('nova-question').disabled=true;
    const projection=host.NovaFocus.createProjection({host,document,target:'fold',panel,status:$('nova-fold-status'),draft:$('nova-fold-draft'),question:$('nova-fold-question'),answer:$('nova-fold-answer'),receipt:host.NovaFocus.receiptSender(host),reasonText:reason=>Object.prototype.hasOwnProperty.call(messages,reason)?messages[reason]:host.NovaFocus.closeReasonText?.(reason),keepClosed:()=>$('device-debug')?.open===true,diagnostic:(event,detail)=>host.console?.debug?.('[AWX][nova-focus]',event,{...detail,epoch:client.state?.epoch||0,connection:client.state?.connection||'UNKNOWN'})});
    const fields={waitForUtteranceEnd:'nf-wait-utterance-end',followupContextEnabled:'nf-followup-context',enabled:'nf-enabled',recallEnabled:'nf-recall',rememberFactsEnabled:'nf-remember',wakeWord:'nf-wake',cameraWakeWord:'nf-camera-wake',exitWord:'nf-exit',gestureTriggerEnabled:'nf-gesture-trigger',lunaEnabled:'nf-luna-enabled',lunaWord:'nf-luna-word',utteranceQuietMs:'nf-quiet',followupIdleMs:'nf-idle',wakeListenTimeoutMs:'nf-listen',answerLengthChars:'nf-answer-length',quickAnswerEnabled:'nf-quick',answerInstruction:'nf-answer-instruction'};
    const flags=new Set(['waitForUtteranceEnd','followupContextEnabled','enabled','recallEnabled','rememberFactsEnabled','quickAnswerEnabled','gestureTriggerEnabled','lunaEnabled']);
    const length=$('nf-answer-length'),lengthPreset=$('nf-answer-length-preset');
    function syncLengthPreset(){if(lengthPreset)lengthPreset.value=['320','400','480'].includes(String(length?.value))?String(length.value):'';}
    if(length)length.oninput=syncLengthPreset;
    if(lengthPreset)lengthPreset.onchange=()=>{if(lengthPreset.value&&length)length.value=lengthPreset.value;};
    if($('nf-answer-length-reset'))$('nf-answer-length-reset').onclick=()=>{if(length){length.value=400;dirtySettingsIds.add('nf-answer-length');settingsEdits++;}syncLengthPreset();};
    const INTERVIEW_INSTRUCTION='너는 면접 중인 사용자를 돕는 안경 보조다. 들린 면접 질문에 대해 사용자가 그대로 말할 수 있는 1인칭 답변을 짧은 문장 2~4개로 준다. 존댓말, 핵심 먼저, 숫자·경험 예시 1개. 확실하지 않은 사실은 지어내지 않는다.';
    const answerPreset=$('nf-answer-preset'),answerInstruction=$('nf-answer-instruction'),instructionCount=$('nf-answer-instruction-count');
    let customInstructionDraft='',customInstructionKnown=false,lastAnswerPreset=answerPreset?.value||'GENERAL';
    function syncInstructionCount(){if(instructionCount&&answerInstruction)instructionCount.textContent=[...answerInstruction.value].length+'/1200';}
    if(answerPreset)answerPreset.onchange=()=>{
      if(answerInstruction&&lastAnswerPreset==='CUSTOM'){customInstructionDraft=answerInstruction.value;customInstructionKnown=true;}
      if(answerInstruction&&answerPreset.value==='INTERVIEW')answerInstruction.value=INTERVIEW_INSTRUCTION;
      else if(answerInstruction&&answerPreset.value==='GENERAL')answerInstruction.value='';
      else if(answerInstruction&&answerPreset.value==='CUSTOM'&&customInstructionKnown)answerInstruction.value=customInstructionDraft;
      lastAnswerPreset=answerPreset.value;dirtySettingsIds.add('nf-answer-preset');dirtySettingsIds.add('nf-answer-instruction');settingsEdits++;syncInstructionCount();
    };
    if(answerInstruction)answerInstruction.oninput=()=>{
      if(answerPreset&&answerPreset.value!=='CUSTOM'&&answerInstruction.value!==(answerPreset.value==='INTERVIEW'?INTERVIEW_INSTRUCTION:''))answerPreset.value='CUSTOM';
      if(answerPreset?.value==='CUSTOM'){customInstructionDraft=answerInstruction.value;customInstructionKnown=true;}
      lastAnswerPreset=answerPreset?.value||'GENERAL';dirtySettingsIds.add('nf-answer-instruction');dirtySettingsIds.add('nf-answer-preset');settingsEdits++;syncInstructionCount();
    };
    if($('nf-answer-instruction-reset'))$('nf-answer-instruction-reset').onclick=()=>{if(answerPreset)answerPreset.value='GENERAL';if(answerInstruction)answerInstruction.value='';customInstructionDraft='';customInstructionKnown=true;lastAnswerPreset='GENERAL';dirtySettingsIds.add('nf-answer-preset');dirtySettingsIds.add('nf-answer-instruction');syncInstructionCount();settingsEdits++;};
    const presentation={sequentialTextEnabled:'nf-sequential',charIntervalMs:'nf-speed',maxVisibleLines:'nf-lines',autoFadeEnabled:'nf-fade-on',tailHoldMs:'nf-hold',fadeMs:'nf-fade'};
    const settingsInputIds=[...Object.values(fields),...Object.values(presentation),...modelInputs,'nf-answer-length-preset','nf-answer-preset','nf-reasoning','nf-web-search','nf-camera-aliases','nf-wake-aliases','nf-luna-scripts','nf-snapshot-enabled','nf-snapshot-source','nf-camera-allowed','nf-watch-camera','nf-answer-target','nf-answer-fallback','nf-recent-enabled','nf-recent-age','nf-recent-count','nf-recent-budget','nf-memory-mode','nf-graph-mode','nf-max-evidence','nf-embed-prefer','nf-web-unknown','nf-tcorr-enabled','nf-tcorr-model','nf-tcorr-timeout','nf-tcorr-mode'];
    const messages={focus_settings_conflict:'다른 기기에서 설정이 바뀌었습니다. 서버 설정을 다시 불러와 주세요.',focus_busy:'앞선 질문을 처리하고 있습니다. 잠시 후 다시 시도해 주세요.',focus_unavailable:'노바 응답 경로가 아직 준비되지 않았습니다.',focus_answer_unavailable:'응답을 확인하지 못했습니다. 기록에서 상태를 확인해 주세요.',focus_session_stale:'연결이 바뀌었습니다. 다시 연결된 뒤 시도해 주세요.',event_owner_required:'현재 수음을 보내는 기기에서 사용해 주세요.',display_rate_limited:'잠시 후 다시 시도해 주세요.'};
    Object.assign(messages,host.NovaFocus.CLOSE_REASONS||{});
    messages.invalid_nova_quiet_ms='새 무음 시간은 3~5초 중에서 선택해 주세요. 이전 저장값은 그대로 유지할 수 있습니다.';
    messages.focus_model_selection_invalid='기본 모델과 대체 모델을 중복 없이 선택해 주세요.';
    messages.focus_next_question_full='대기 질문이 가득 찼습니다. 답변 뒤 다시 말씀해 주세요.';
    messages.focus_question_already_queued='이미 접수된 질문은 대기 순서대로 처리합니다.';
    messages.focus_request_already_accepted='이미 접수된 질문입니다. 대화 기록에서 상태와 답변을 확인해 주세요.';
    messages.focus_request_conflict='이미 사용한 질문 번호입니다. 내용을 확인한 뒤 새 질문으로 보내 주세요.';
    messages.focus_input_limit='질문이 너무 길어 제출하지 못했습니다. 짧게 다시 말씀해 주세요.';
    messages.presentation_unconfirmed='표시 확인을 기다리고 있습니다. 마지막 답변을 보관하며 다음 질문을 받을 수 있습니다.';
    messages.focus_outbox_pending='접수 여부가 확인되지 않은 질문이 이 창에 남아 있습니다. 내용을 확인한 뒤 직접 다시 보내 주세요.';
    messages.focus_outbox_full='아직 접수를 확인하지 못한 질문이 있습니다. 연결 후 대화 기록을 확인해 주세요.';
    messages.snapshot_unsupported='이 브라우저에서 카메라 촬영을 시작할 수 없습니다.';
    messages.focus_grounding_publication_held='검색 답변의 출처 표시를 확인할 수 없어 답변을 보류했습니다.';
    Object.assign(messages,{
      focus_search_off:'웹 검색이 꺼져 있습니다. 검색을 허용하거나 일반 자동 모드로 전환한 뒤 저장해 주세요.',
      focus_search_quick:'빠른 답변에서는 검색하지 않습니다. 빠른 답변을 끄거나 일반 자동 모드로 전환해 주세요.',
      focus_search_image_unsupported:'현재 사진 질문은 전용 검색을 지원하지 않습니다. 사진 설정 또는 실행 경로를 변경해 주세요.',
      focus_search_model_required:'전용 모드에 사용할 Gemini 모델을 직접 선택해 주세요.',
      focus_search_unsupported:'선택 모델의 native Google 검색 지원을 확인하지 못했습니다. 모델 또는 실행 경로를 변경해 주세요.',
      focus_search_not_observed:'검색이 실행된 것을 확인하지 못했습니다. 일반 자동 모드로 전환할 수 있습니다.',
      focus_search_attribution_unavailable:'검색 결과의 출처 표시를 확인하지 못했습니다. 일반 자동 모드로 전환할 수 있습니다.',
      focus_search_model_mismatch:'선택한 모델과 응답의 연결을 확인하지 못했습니다. 실행 경로를 확인해 주세요.',
      focus_search_provider_unauthorized:'선택 Gemini의 접근 권한을 확인하지 못했습니다.',
      focus_search_quota_exceeded:'선택 Gemini의 사용 한도에 도달했습니다.',focus_search_rate_limited:'선택 Gemini의 요청 한도에 도달했습니다.',
      focus_search_backend_timeout:'선택 Gemini의 응답 시간이 지났습니다.',focus_search_backend_unavailable:'선택 Gemini 서비스를 사용할 수 없습니다.',
      focus_search_model_unavailable:'선택 Gemini 모델을 사용할 수 없습니다.',focus_search_provider_not_configured:'선택 Gemini 연결이 준비되지 않았습니다.',
      focus_search_protocol_unsupported:'선택 연결에서 native Google 검색을 사용할 수 없습니다.',focus_search_request_cancelled:'전용 검색 요청이 취소됐습니다.'
    });
    messages.focus_cache_unavailable='임시 질문 상태를 준비하지 못했습니다. 연결을 다시 확인해 주세요.';
    messages.snapshot_timeout='촬영 시간이 지났습니다. 사진을 다시 촬영해 주세요.';
    messages.snapshot_failed='사진을 확보하지 못했습니다. 다시 촬영해 주세요.';
    messages.snapshot_unusable='사진을 판별할 수 없습니다. 다시 촬영한 뒤 물어 보세요.';
    messages.device_unavailable='선택한 촬영 장치가 연결되지 않았습니다. 연결 후 다시 촬영해 주세요.';
    messages.permission_denied='카메라 권한이 없습니다. 권한을 허용한 뒤 다시 촬영해 주세요.';
    messages.camera_unavailable='카메라를 사용할 수 없습니다. 연결을 확인한 뒤 다시 촬영해 주세요.';
    messages.camera_request_timeout='카메라 요청에 응답이 없습니다. 권한 선택과 장치 연결을 확인한 뒤 다시 촬영해 주세요.';
    messages.camera_device_failed='카메라 장치를 열지 못했습니다. 연결을 확인한 뒤 다시 촬영해 주세요.';
    messages.luna_no_scripts='등록된 대본이 없습니다. 설정에서 대본을 추가하세요.';
    messages.invalid_nova_camera_aliases='사진 호출 별칭은 8개 이하, 각 16자 이하이며 다른 호출어와 겹칠 수 없습니다.';
    messages.invalid_nova_wake_aliases='노바 호출 별칭은 8개 이하, 각 16자 이하이며 다른 호출어와 겹칠 수 없습니다.';
    messages.camera_timeout='카메라가 응답하지 않습니다. 다시 촬영해 주세요.';
    messages.camera_frame_timeout='카메라 영상을 받지 못했습니다. 다시 촬영해 주세요.';
    messages.camera_black_frame='유효한 사진을 확보하지 못했습니다. 다시 촬영해 주세요.';
    messages.camera_rear_unverified='후면 카메라를 확인하지 못했습니다. 다시 촬영해 주세요.';
    messages.cancelled='촬영이 취소됐습니다.';
    messages.capture_busy='이전 촬영을 마무리하는 중입니다.';
    messages.getusermedia_not_supported='이 브라우저에서 카메라를 사용할 수 없습니다.';
    messages.watch_camera_grant='카메라 허용 → "사이트 방문 중 허용"을 고르세요.';
    messages.watch_camera_denied='카메라 권한이 없습니다. 크롬 주소창 자물쇠 → 권한 → 카메라를 허용한 뒤 다시 시도하세요.';
    messages.watch_camera_notfound='카메라를 찾지 못했습니다. 회전 카메라가 정상인지 확인하고 페이지를 새로 고치세요.';
    messages.watch_camera_unverified='이 장치의 카메라 방향을 확인하지 못했습니다. 설정에서 워치 카메라 모드를 켜세요.';
    messages.focus_snapshot_conflict='촬영 결과가 현재 질문과 맞지 않아 폐기했습니다.';
    messages.snapshot_stale='이전 촬영 결과는 사용하지 않았습니다.';
    messages.correction_paused='문장 교정 일시 중지(오류) · 원문 그대로 보냅니다.';
    // Jev 사유 문구는 전용 표다 — messages.permission_denied는 카메라 권한 문구로 이미 쓰인다.
    const jevReasonText={auth_invalid:'키 만료·무효 · 키 교체 필요',key_invalid_or_expired:'키 만료·무효 · 키 교체 필요', // jev-vocab: legacy-alias
      auth_blocked:'인증 차단 · 키 교체 후 서버 재시작 필요',plan_gate:'요금제 제한(Pro 전용 기능 요청) · 기존 판단 사용',
      permission_denied:'Jev 접근 거부(권한·지역) · 기존 판단 사용',forbidden:'Jev 접근 거부(권한·지역) · 기존 판단 사용', // jev-vocab: legacy-alias
      budget_skip:'예산 제한(무료 기간·유료 허용·일일 상한) · 호출 안 함',rate_limited:'요청 한도 초과 · 잠시 후 재시도',
      upstream_error:'Jev 서버 오류 · 기존 판단 사용'};
    function jevReasonLabel(code){const key=String(code||'');const text=jevReasonText[key];return text?text+' ('+key+')':(key?'대기('+key+')':'대기');}
    function notice(error){const text=messages[error?.message]||'연결과 입력 범위를 확인해 주세요.';$('nf-status').textContent=text;const alert=$('error');if(alert)alert.textContent=text;const focusNotice=$('nova-fold-status');if(focusNotice&&wasActive)focusNotice.textContent=text;}
    function modelStatus(){
      const selectedReasoningModel=$('nf-answer-model')?.value||'';
      const reasoningRow=catalogRows.find(row=>row.id===selectedReasoningModel);
      const reasoningSupported=reasoningRow?.metadata?.focusReasoningSupported===true;
      if($('nf-reasoning'))$('nf-reasoning').disabled=!reasoningSupported;
      if($('nf-reasoning-status'))$('nf-reasoning-status').textContent=reasoningSupported?
        'Fast → low · Standard → medium · Deep → high. 다음 질문부터 적용됩니다.':
        '이 모델의 추론 깊이 지원을 확인하지 못했습니다. 저장한 선호는 유지하며 미지원 옵션은 전송하지 않습니다.';
      const output=$('nf-model-status');if(!output)return;
      const selected=$('nf-answer-model')?.value,row=catalogRows.find(value=>value.id===selected);
      const selectionLabel=row?(modelRowName(row)||row.modelId||selected)+' · '+(row.modelId||'actual_model_id_missing')+' (경로 '+selected+')':selected;
      const exclusive=$('nf-answer-target')?.value==='GEMINI_WEBSEARCH_ONLY';
      for(const id of modelInputs.slice(1))if($(id))$(id).disabled=exclusive;
      if($('nf-answer-fallback')){$('nf-answer-fallback').disabled=false;$('nf-answer-fallback').checked=!exclusive&&fallbackPreference;}
      if(exclusive){output.textContent=!selected?messages.focus_search_model_required:selectableModel(row)&&row?.metadata?.googleSearchSupported===true?
        '선택 Gemini의 native 검색 지원이 확인됐습니다. 실제 검색·인용·표시는 응답마다 확인합니다.':
        messages.focus_search_unsupported+' ('+(row?.metadata?.googleSearchReason||'capability_unknown')+')';output.textContent+=' 모델 자동 전환 OFF · ON을 선택하면 선택 모델 우선 모드로 전환합니다.';if(selected)output.textContent+=' 선택: '+selectionLabel;return;}
      output.textContent=!selected?'자동 선택은 기존 서버 정책을 따릅니다.':row&&!selectableModel(row)?
        '서버 목록에서 현재 선택 불가입니다. 저장된 선택은 유지합니다. 다른 모델을 선택하세요.':selectableModel(row)?
        '선택 가능한 서버 목록에 있습니다. 실제 실행·세부 지원 기능은 별도 확인이 필요합니다.':
        '저장된 선택의 현재 사용 가능 여부가 미확인입니다. 선택은 유지합니다.';
      output.textContent+=fallbackPreference?' 선택 모델 우선 · 모델 자동 전환 ON (허용 목록만).':' 모델 자동 전환 OFF.';
      if(selected)output.textContent+=' 선택: '+selectionLabel;
    }
    function modelRowName(row){
      const provided=row?.displayName??row?.name??row?.metadata?.displayName;
      if(provided!==undefined&&provided!==null&&(typeof provided!=='string'||!provided.trim()))return '';
      const provider=typeof row?.provider==='string'?row.provider.trim():'',model=typeof row?.modelId==='string'?row.modelId.trim():'';
      const geminiNames={'gemini-3.8-flash':'Gemini 3.8 Flash','gemini-3.5-flash-lite':'Gemini 3.5 Flash-Lite'};
      if(provider.toLowerCase()==='gemini'&&geminiNames[model])return geminiNames[model];
      if(provided!==undefined&&provided!==null)return provided.trim();
      return provider&&model?provider+' · '+model:'';
    }
    function modelRowReason(row){
      if(!row)return 'catalog_model_missing';
      const id=typeof row.id==='string'?row.id.trim():'',model=typeof row.modelId==='string'?row.modelId.trim():'';
      const valid=value=>/^[a-zA-Z0-9][a-zA-Z0-9._/:+-]{0,179}$/.test(value);
      if(!valid(model)||model.startsWith('llmrouter.')||model.startsWith('catalog:'))return 'actual_model_id_missing';
      if(!modelRowName(row)||typeof row.provider!=='string'||!row.provider.trim())return 'display_name_missing';
      if(!valid(id)||id.startsWith('catalog:')||(id.startsWith('llmrouter.')&&id!=='llmrouter.'+row.endpointId))return 'route_alias_mismatch';
      const reason=typeof row.reason==='string'&&/^[a-z][a-z0-9_]*$/.test(row.reason)?row.reason:'';
      if(row.selectable!==true||['disabled','unavailable'].includes(String(row.status||'').toLowerCase())||reason)return reason||'model_unavailable';
      return '';
    }
    function selectableModel(row){
      if(modelRowReason(row))return null;
      return {...row,id:row.id.trim(),modelId:row.modelId.trim(),label:modelRowName(row)};
    }
    function modelOptions(rows,selections){
      const available=rows.map(selectableModel).filter(Boolean);
      for(const id of modelInputs){const input=$(id);if(!input)continue;const selected=selections?.[id]??input.value??'';
        input.replaceChildren();const add=(value,label,disabled=false)=>{const option=document.createElement('option');option.value=value;option.textContent=label;option.disabled=disabled;input.append(option);};
        add('',id==='nf-answer-model'?'자동 선택':'대체 모델 없음');
        for(const row of available)add(row.id,row.label.includes(row.modelId)?row.label:row.label+' · '+row.modelId);
        if(selected&&!available.some(row=>row.id===selected)){
          const row=rows.find(row=>row.id===selected),reason=modelRowReason(row);
          add(selected,'저장된 선택 · '+selected+' ('+(row?'현재 선택 불가':'현재 사용 가능 여부 미확인')+' · '+reason+')',true);
        }
        input.value=selected;
      }
      correctionModelOptions(catalogRows,$('nf-tcorr-model')?.value||'');
      modelStatus();
    }
    // 교정 모델 목록은 같은 카탈로그에서 Gemini 계열만 고른다. 값은 실제 modelId(예: gemini-3.8-flash).
    function correctionModelOptions(rows,selected){
      const input=$('nf-tcorr-model');if(!input)return;
      const available=rows.map(selectableModel).filter(row=>row&&String(row.provider).toLowerCase()==='gemini');
      input.replaceChildren();
      const add=(value,label,disabled=false)=>{const option=document.createElement('option');option.value=value;option.textContent=label;option.disabled=disabled;input.append(option);};
      add('','자동 (서버 기본 교정 모델)');
      for(const row of available)add(row.modelId,row.label.includes(row.modelId)?row.label:row.label+' · '+row.modelId);
      if(selected&&!available.some(row=>row.modelId===selected)){
        const row=rows.find(value=>value&&value.modelId===selected),reason=row?modelRowReason(row):'catalog_model_missing';
        add(selected,'저장된 선택 · '+selected+' ('+(row?'현재 선택 불가':'현재 사용 가능 여부 미확인')+' · '+reason+')',true);
      }
      input.value=selected||'';
      correctionStatus();
    }
    function correctionStatus(){
      const input=$('nf-tcorr-model'),mode=$('nf-tcorr-mode');if(!input)return;
      const row=catalogRows.find(value=>value&&value.modelId===input.value);
      const supported=!input.value||row?.metadata?.focusReasoningSupported===true;
      if(mode)mode.disabled=!supported;
      const st=$('nf-tcorr-status');
      if(st)st.textContent=supported?'문장 교정은 확정 발화에만 적용됩니다. 실패하거나 시간이 지나면 원문 그대로 보냅니다.':'선택한 모델은 추론 깊이를 지원하지 않아 교정 추론 선택이 비활성화됩니다.';
    }
    if($('nf-tcorr-model'))$('nf-tcorr-model').onchange=correctionStatus;
    if($('nf-answer-model'))$('nf-answer-model').onchange=modelStatus;
    if($('nf-answer-target'))$('nf-answer-target').onchange=modelStatus;
    if($('nf-answer-fallback'))$('nf-answer-fallback').onchange=()=>{
      fallbackPreference=$('nf-answer-fallback').checked;
      if(fallbackPreference&&$('nf-answer-target').value==='GEMINI_WEBSEARCH_ONLY')$('nf-answer-target').value='AUTO';
      dirtySettingsIds.add('nf-answer-fallback');dirtySettingsIds.add('nf-answer-target');settingsEdits++;modelStatus();$('nf-status').textContent='모델 전환 설정을 저장하면 다음 질문부터 적용합니다.';
    };
    if($('nf-general-mode'))$('nf-general-mode').onclick=()=>{$('nf-answer-target').value='AUTO';dirtySettingsIds.add('nf-answer-target');settingsEdits++;modelStatus();$('nf-status').textContent='일반 자동 모드로 전환할 설정입니다. 저장 후 다음 질문부터 적용합니다.';};
    // 메인 모델 프리셋: 카탈로그에서 선택 가능한 경로만 사용한다. 클릭은 편집값만 바꾸고 저장 전 전송은 없다.
    const presetSay=text=>{const e=$('nf-preset-status');if(e)e.textContent=text;};
    function presetModel(res){
      for(const re of res){const hit=catalogRows.map(selectableModel).find(row=>row&&re.test(row.id));if(hit)return hit.id;}
      return null;
    }
    function presetApply(target,model,webSearch,text){
      if(model===null){presetSay("선택 가능한 모델이 없습니다. 기존 선택을 유지합니다.");return;}
      if($('nf-answer-target'))$('nf-answer-target').value=target;
      if($('nf-answer-model')){const selections={};for(const id of modelInputs)selections[id]=id==='nf-answer-model'?model:($(id)?.value||'');modelOptions(catalogRows,selections);}
      if(webSearch!==null&&$('nf-web-search'))$('nf-web-search').value=webSearch;
      dirtySettingsIds.add('nf-answer-target');dirtySettingsIds.add('nf-answer-model');if(webSearch!==null)dirtySettingsIds.add('nf-web-search');settingsEdits++;modelStatus();presetSay(text);
    }
    if($('nf-preset-luna'))$('nf-preset-luna').onclick=()=>presetApply('API_ONLY',presetModel([/^chatgpt-oauth:gpt-5\.6-luna$/i,/^chatgpt-oauth:.*luna/i]),'false','루나(Luna) 모델이 선택되었습니다. 설정을 저장하면 다음 질문부터 적용됩니다.');
    if($('nf-preset-gemini'))$('nf-preset-gemini').onclick=()=>presetApply('GEMINI_WEBSEARCH_ONLY',(catalogRows.map(selectableModel).filter(row=>row&&row.provider.toLowerCase()==='gemini'&&row.modelId==='gemini-3.8-flash'&&row.metadata?.googleSearchSupported===true).sort((a,b)=>Number(b.endpointId==='gemini-pro')-Number(a.endpointId==='gemini-pro'))[0]?.id??null),'true','제미나이(Gemini) 웹검색 전용 모델이 선택되었습니다. 설정을 저장하면 다음 질문부터 적용됩니다.');
    if($('nf-preset-auto'))$('nf-preset-auto').onclick=()=>presetApply('AUTO','',null,'자동 모드로 전환할 설정입니다. 저장하면 다음 질문부터 적용됩니다.');
    async function loadModels(){
      if(catalogLoaded||catalogBusy||!host.fetch||!$('nf-answer-model'))return;catalogBusy=true;
      const generation=catalogGeneration,abort=new AbortController();catalogAbort=abort;const timer=host.setTimeout?.(()=>abort.abort(),4000);
      try{const response=await host.fetch('/api/chat/models',{credentials:'same-origin',cache:'no-store',signal:abort.signal});
        if(!response.ok)throw Error('model_catalog_unavailable');const rows=await response.json();
        if(!Array.isArray(rows)||rows.length>128)throw Error('model_catalog_contract');
        if(disposed||generation!==catalogGeneration)return;catalogRows=rows.filter(row=>row&&typeof row.id==='string'&&/^[a-zA-Z0-9][a-zA-Z0-9._/:+-]{0,179}$/.test(row.id));modelOptions(catalogRows);
        catalogLoaded=true;
      }catch{if(!disposed&&generation===catalogGeneration&&$('nf-model-status'))$('nf-model-status').textContent='모델 목록을 확인하지 못했습니다. 저장된 선택은 유지합니다.';}
      finally{host.clearTimeout?.(timer);if(generation===catalogGeneration){catalogBusy=false;catalogAbort=null;}}
    }
    function paintSettings(value,preserveEdits=false){
      const keepIds=preserveEdits?(dirtySettingsIds.size?[...dirtySettingsIds]:settingsInputIds):[];
      const draft=new Map(keepIds.flatMap(id=>{const e=$(id);return e?[[id,{value:e.value,checked:e.checked}]]:[];}));
      const preserveCustom=draft.has('nf-answer-preset')||draft.has('nf-answer-instruction');
      const savedFallbackPreference=fallbackPreference;
      value={...value,settings:{...value.settings,waitForUtteranceEnd:value.settings?.waitForUtteranceEnd??true,followupContextEnabled:value.settings?.followupContextEnabled??true,answerLengthChars:value.settings?.answerLengthChars??400,quickAnswerEnabled:value.settings?.quickAnswerEnabled??false,reasoningPreset:value.settings?.reasoningPreset??'STANDARD',answerPreset:value.settings?.answerPreset??null,answerInstruction:value.settings?.answerInstruction??'',cameraWakeWord:value.settings?.cameraWakeWord??'데빈',exitWord:value.settings?.exitWord??'클린',gestureTriggerEnabled:value.settings?.gestureTriggerEnabled??false,lunaEnabled:value.settings?.lunaEnabled??false,lunaWord:value.settings?.lunaWord??'루나'}};
      if($('nf-camera-aliases'))$('nf-camera-aliases').value=(value.settings.cameraAliases||[]).join('\n');
      if($('nf-wake-aliases'))$('nf-wake-aliases').value=(value.settings.wakeAliases||[]).join('\n');
      if($('nf-luna-scripts')&&!draft.has('nf-luna-scripts')){
        lunaStructuredScripts=Array.isArray(value.settings.lunaScripts)?value.settings.lunaScripts.map(s=>({...s})):[];
        lunaSerializedText=lunaStructuredScripts.map(s=>s.title+'|'+s.text).join('\n\n');$('nf-luna-scripts').value=lunaSerializedText;
      }
      if($('nf-reasoning'))$('nf-reasoning').value=value.settings.reasoningPreset;
      stored=value;gestureLocalBlocked=value.settings.gestureTriggerEnabled!==true;if(gestureLocalBlocked)cancelGesture();
      const quiet=$('nf-quiet');
      if(quiet?.tagName==='SELECT'&&document.createElement){
        const presets=[3000,4000,5000],values=presets.includes(value.settings.utteranceQuietMs)?presets:[value.settings.utteranceQuietMs,...presets];
        quiet.replaceChildren(...values.map(ms=>{const option=document.createElement('option');option.value=String(ms);option.textContent=(ms/1000)+'초'+(!presets.includes(ms)?' (기존 저장값 유지)':ms===4000?' (권장 후보)':'');return option;}));
      }
      for(const [key,id] of Object.entries(fields)){const e=$(id);if(!e)continue;if(flags.has(key))e.checked=!!value.settings[key];else e.value=value.settings[key];}
      syncLengthPreset();
      if($('nf-answer-preset'))$('nf-answer-preset').value=['GENERAL','INTERVIEW','CUSTOM'].includes(value.settings.answerPreset)?value.settings.answerPreset:(value.settings.answerInstruction?'CUSTOM':'GENERAL');
      syncInstructionCount();
      if($('nf-web-search'))$('nf-web-search').value=value.settings.webSearchEnabled==null?'':String(value.settings.webSearchEnabled);
      for(const [key,id] of Object.entries(presentation)){const e=$(id);if(e.type==='checkbox')e.checked=!!value.settings.presentation[key];else e.value=key==='tailHoldMs'?value.settings.presentation[key]/1000:value.settings.presentation[key];}
      const snap=value.settings.snapshot||{enabled:false,source:'FOLD_REAR'};
      const snapEnabled=$('nf-snapshot-enabled'),snapSource=$('nf-snapshot-source'),camAllowed=$('nf-camera-allowed');
      if(snapEnabled)snapEnabled.checked=!!snap.enabled;if(snapSource)snapSource.value=normSnapSource(snap.source);
      if(camAllowed)camAllowed.checked=snap.cameraAllowed!==false;
      const selection=value.settings.answerSelection||{mode:'AUTO',modelId:''},routing=selection.routing||{executionTarget:'AUTO',fallbackAllowed:false,allowedFallbackIds:[]};
      if($('nf-answer-model')){const selections={'nf-answer-model':selection.mode==='FIXED'?selection.modelId:''};
        for(let i=1;i<=3;i++)selections['nf-answer-backup-'+i]=routing.allowedFallbackIds?.[i-1]||'';
        for(const id of modelInputs)if(draft.has(id))selections[id]=draft.get(id).value;
        fallbackPreference=!!routing.fallbackAllowed;
        modelOptions(catalogRows,selections);$('nf-answer-target').value=routing.executionTarget;$('nf-answer-fallback').checked=fallbackPreference;
        modelStatus();
      }
      const recent=value.settings.recentContext||{enabled:true,maxAgeSeconds:180,maxUtterances:12,tokenBudget:2000};
      if($('nf-recent-enabled')){ $('nf-recent-enabled').checked=!!recent.enabled;$('nf-recent-age').value=recent.maxAgeSeconds;$('nf-recent-count').value=recent.maxUtterances;$('nf-recent-budget').value=recent.tokenBudget;}
      const tcorr=value.settings.transcriptCorrection||{enabled:false,model:null,timeoutMs:2000,mode:'NORMAL'};
      if($('nf-tcorr-enabled'))$('nf-tcorr-enabled').checked=!!tcorr.enabled;
      correctionModelOptions(catalogRows,tcorr.model||'');
      if($('nf-tcorr-timeout'))$('nf-tcorr-timeout').value=Math.max(500,Math.min(8000,Number(tcorr.timeoutMs)||2000));
      if($('nf-tcorr-mode'))$('nf-tcorr-mode').value=['FAST','NORMAL'].includes(tcorr.mode)?tcorr.mode:'NORMAL';
      const mem=value.settings.memory||{};
      if($('nf-memory-mode')){$('nf-memory-mode').value=mem.mode??'';$('nf-graph-mode').value=mem.graphMode||'OFF';$('nf-max-evidence').value=mem.maxEvidence??4;$('nf-embed-prefer').value=mem.embeddingPrefer||'CLOUD_THEN_LOCAL';$('nf-web-unknown').value=mem.webOnUnknown==null?'':String(!!mem.webOnUnknown);}
      // Jev 모드는 서버 소유 표시값이다. 저장 응답(settings)에는 없으므로 없으면 이전 표시를 유지한다.
      const jev=value.jev;
      if(jev&&typeof jev==='object'){
        const jevMode=['off','shadow','on'].includes(String(jev.mode).toLowerCase())?String(jev.mode).toLowerCase():'off';
        const jevSelect=$('nf-jev'),jevStatus=$('nf-jev-status');
        if(jevSelect){jevSelect.value=jevMode.toUpperCase();for(const option of jevSelect.options)option.disabled=option.value!==jevSelect.value;jevSelect.disabled=true;}
        if(jevStatus)jevStatus.textContent=jev.configured!==true?'Jev 키 미설정 · 기존 검색 판단을 사용합니다.'
          :jevMode==='off'?'Jev: OFF · 기존 검색 판단을 사용합니다.'
          :jevMode==='shadow'?'Jev: SHADOW · 판단은 기록에만 남기고 기존 검색 판단을 사용합니다.'
          :jev.callsAllowed===true?'Jev: ON · Jev 판단을 검색 경로에 반영합니다.'
          :'Jev: ON · '+jevReasonLabel(jev.reason)+' · 기존 검색 판단을 사용합니다.';
        // surface별 표시는 읽기 전용이다. global off·계약 누락은 숨김, 모르는 값은 OFF로 렌더한다.
        const jevSurfaces=$('nf-jev-surfaces'),jevModes=jev.surfaceModes&&typeof jev.surfaceModes==='object'?jev.surfaceModes:null;
        if(jevSurfaces){
          if(jevMode!=='off'&&jevModes){
            const label=v=>['off','shadow','on'].includes(String(v).toLowerCase())?String(v).toUpperCase():'OFF';
            jevSurfaces.textContent='답변(Focus): '+label(jevModes.focus)+' · 힌트(Cue): '+label(jevModes.cue);jevSurfaces.hidden=false;
          }else{jevSurfaces.hidden=true;jevSurfaces.textContent='';}
        }
      }
      for(const [id,saved] of draft){const e=$(id);if(e){e.value=saved.value;e.checked=saved.checked;}}
      if(draft.has('nf-answer-fallback')||draft.has('nf-answer-target'))fallbackPreference=savedFallbackPreference;
      if(!preserveCustom){lastAnswerPreset=answerPreset?.value||'GENERAL';if(lastAnswerPreset==='CUSTOM'&&answerInstruction){customInstructionDraft=answerInstruction.value;customInstructionKnown=true;}}
      if(!preserveEdits){settingsPaintedEdits=settingsEdits;dirtySettingsIds.clear();}
      syncLengthPreset();syncInstructionCount();modelStatus();renderCameraAliases();
      if(draft.has('nf-gesture-trigger')&&$('nf-gesture-trigger')?.checked!==true){gestureLocalBlocked=true;cancelGesture();}
      void loadModels();
      $('nf-status').textContent='저장된 설정을 불러왔습니다.';$('nf-save').disabled=false;
    }
    async function loadSettings(){
      if(!settingsOwnedReady||loading||settingsAttempts>=3)return;loading=true;settingsAttempts++;
      const epoch=scopeEpoch,readId=++settingsReadId,readEdits=settingsEdits,readSettingsVersion=stored?.settingsVersion;activeSettingsRead=readId;
      try{const value=await client.focusRequest('settings/read');if(epoch!==scopeEpoch||readId!==activeSettingsRead||disposed)return;if(!Number.isSafeInteger(value.settingsVersion)||!value.settings?.presentation)throw Error('focus_contract');if(stored&&stored.settingsVersion!==readSettingsVersion&&value.settingsVersion<stored.settingsVersion)return;paintSettings(value,settingsEdits!==readEdits||settingsEdits!==settingsPaintedEdits);
        cacheScope=/^[a-f0-9]{64}$/.test(value.cacheScope||'')?value.cacheScope:'';$('nova-question').disabled=!cacheScope;await reconcile(true);}
      catch(error){if(epoch===scopeEpoch&&readId===activeSettingsRead&&!disposed)notice(error);}finally{if(readId===activeSettingsRead)loading=false;}
    }
    async function reconcile(restore=false){
      if(reconcileBusy||!cacheScope)return;
      reconcileBusy=true;const scope=cacheScope,epoch=scopeEpoch;
      try{
        const row=await cache.read(scope);if(!row||epoch!==scopeEpoch||disposed)return;
        const remaining=[];
        for(const input of row.outbox){
          if(epoch!==scopeEpoch||disposed)return;
          try{const status=await client.focusRequest('input/status',input);if(status.accepted!==true)remaining.push(input);}
          catch{remaining.push(input);}
        }
        if(epoch!==scopeEpoch||disposed)return;
        const checked=new Set(row.outbox.map(input=>input.requestId)),kept=new Set(remaining.map(input=>input.requestId));
        await cache.change(scope,value=>{value.outbox=value.outbox.filter(input=>!checked.has(input.requestId)||kept.has(input.requestId));});
        if(restore&&epoch===scopeEpoch&&!disposed&&remaining.length&&!$('nova-question').value){
          pendingInput=remaining[0];$('nova-question').value=pendingInput.text;notice({message:'focus_outbox_pending'});
        }
      }catch{/* Server history remains authoritative when browser storage is unavailable. */}
      finally{reconcileBusy=false;}
    }
    function clearContent(){cache.clear?.();pendingInput=null;inputJob=null;historyJob=null;$('nova-question').value='';$('nova-question').disabled=!cacheScope;$('nova-history-list').replaceChildren();$('nova-history').hidden=true;}
    /** 진행 중 촬영 작업을 취소하고 소유 트랙·전송을 즉시 중단한다. 마이크/음성 경로는 건드리지 않는다. */
    // A failed capture belongs to its fallback answer, never the following turn or activation.
    function clearSnapshotNotice(){
      snapshotNotice=null;const status=$('nova-snapshot-status');if(status)status.textContent='';if(watchBar)watchBar.shot.textContent='';
    }
    function updateSnapshotNotice(focus){
      const note=snapshotNotice;if(!note)return;
      if(!focus?.active||focus.serverInstanceId!==note.server||focus.activationId!==note.activation){clearSnapshotNotice();return;}
      if(typeof focus.requestId==='string'&&focus.requestId!==note.requestId){clearSnapshotNotice();return;}
      const turn=focus.turnId||'',version=focus.answerVersion;
      // Legacy views have no requestId; a recovered fallback has restored the previous answer.
      if(focus.phase==='WAITING'&&version===note.version&&turn===note.priorTurn){clearSnapshotNotice();return;}
      // Retained previous answers and the first fallback answer may share a poll boundary.
      if((note.turn&&turn&&turn!==note.turn)||(note.version!==null&&Number.isSafeInteger(version)&&version>note.version+1)){clearSnapshotNotice();return;}
      if(!note.turn&&turn&&turn!==note.priorTurn)note.turn=turn;
    }
    function cancelCaptureJobs({preserveMode=false}={}){
      if(!preserveMode)sessionCameraMode=false;snapshotEpoch++;
      for(const job of captureJobs.values()){job.cancelled=true;try{job.abort?.abort();}catch{}}
      captureJobs.clear();snapshotter?.stop?.();clearSnapshotNotice();
      const preview=$('nf-snapshot-preview');if(preview){preview.hidden=true;preview.removeAttribute('src');}
    }
    function cancelGesture(){gestureEpoch++;gestureJob?.abort?.();gestureJob=null;}
    async function close(gestureOptions){cancelManualOpen();if(!gestureOptions?.isCurrent)cancelGesture();projection.dismiss?.();scopeEpoch++;clearContent();cancelCaptureJobs();try{await client.focusRequest('close',gestureOptions?.requestId?{requestId:gestureOptions.requestId}:{},gestureOptions);}catch(error){if(!gestureOptions?.isCurrent||gestureOptions.isCurrent())notice(error);}}
    // 안경 손짓 실행은 기존 /focus/open·close 경로 그대로다. 'devin'만 kind=camera로 첫 질문에 사진 한 장을 예약한다.
    function runGesture(pick,state){
      if(gestureLocalBlocked||$('nf-gesture-trigger')?.checked!==true||state.focus?.gesture?.enabled!==true)return;
      if(!['nova','devin','close'].includes(pick)||(pick==='close')!==(state.focus?.active===true))return;
      if(gestureJob){if(pick!=='close')return;cancelGesture();}
      const body={renderTarget:$('nf-target').value,requestId:'gesture-'+state.focus.gesture.seq};if(pick==='devin')body.kind='CAMERA';
      const stamp=gestureEpoch,job=typeof AbortController==='function'?new AbortController():{abort(){}};gestureJob=job;
      const opts={requestId:body.requestId,signal:job.signal,isCurrent:()=>!disposed&&!gestureLocalBlocked&&stamp===gestureEpoch};
      (pick==='close'?close(opts):client.focusRequest('open',body,opts)).catch(error=>{if(stamp===gestureEpoch&&!job.signal?.aborted)notice(error);}).finally(()=>{if(gestureJob===job)gestureJob=null;});
    }
    function canPrepareManual(state){
      const unclaimedReady=state?.connection==='READY'&&state.ready===true;
      const outputPaused=state?.connection==='PAUSED'&&state.reason==='OUTPUT_PAUSED';
      return !document.hidden&&typeof client.reconnect==='function'&&state?.role==='STANDALONE'
        &&(unclaimedReady||outputPaused)
        &&state.testStatus?.canClaimProducer===true&&state.testStatus?.relay?.activeEventOwner==='none';
    }
    function cancelManualOpen(){const job=manualOpenJob;manualOpenJob=null;job?.abort();}
    $('nova-open').onclick=async()=>{
      if(disposed||manualOpenJob)return;
      let state=client.state;const owned=state?.ready&&state.focusProducer===true;
      if(!owned&&!canPrepareManual(state))return;
      onManualOpen();
      const job=new AbortController();manualOpenJob=job;$('nova-open').disabled=true;
      const isCurrent=()=>!disposed&&manualOpenJob===job&&!job.signal.aborted;
      try{
        if(!owned){const view=await client.reconnect({preserveSession:true,activate:true,isCurrent});
          if(view?.ready!==true||view?.focusProducer!==true)throw Error('event_owner_required');}
        if(!isCurrent())return;
        state=client.state;
        if(owned&&(!state.ready||state.focusProducer!==true))throw Error('event_owner_required');
        await client.focusRequest('open',{renderTarget:$('nf-target').value},{signal:job.signal,isCurrent});
      }catch(error){if(isCurrent())notice(error);}
      finally{if(manualOpenJob===job){manualOpenJob=null;state=client.state;$('nova-open').disabled=!(state?.ready&&state.focusProducer===true)&&!canPrepareManual(state);}}
    };
    $('nova-close').onclick=close;
    $('nova-pause').onclick=()=>{$('nova-pause').textContent=projection.togglePause()?'표시 계속':'표시 잠시 멈춤';};
    $('nova-replay').onclick=()=>projection.replay();
    $('nova-question-form').onsubmit=async event=>{
      event.preventDefault();const e=$('nova-question');
      if(!e.value.trim()||e.value.length>2000||e.disabled||!cacheScope)return;
      if(!pendingInput||pendingInput.text!==e.value)pendingInput={requestId:host.crypto.randomUUID(),text:e.value.trim()};
      e.disabled=true;const scope=cacheScope,epoch=scopeEpoch,input={...pendingInput};
      const job={};inputJob=job;const isCurrent=()=>!disposed&&epoch===scopeEpoch&&inputJob===job;
      try{
        await reconcile();if(!isCurrent())return;
        const row=await cache.read(scope);if(!isCurrent())return;if(!row)throw Error('focus_cache_unavailable');
        if(row&&!row.outbox.some(item=>item.requestId===input.requestId)&&row.outbox.length>=8)throw Error('focus_outbox_full');
        const saved=await cache.change(scope,value=>{if(!value.outbox.some(item=>item.requestId===input.requestId))value.outbox.push(input);});
        if(!isCurrent())return;if(!saved)throw Error('focus_cache_unavailable');
        await client.focusRequest('input',input);
        if(!isCurrent())return;
        pendingInput=null;e.value='';await reconcile();
      }
      catch(error){if(isCurrent())notice(error);}finally{if(isCurrent()){inputJob=null;e.disabled=!cacheScope;}}
    };
    function renderCameraAliases(){
      const list=$('nf-camera-alias-list'),editor=$('nf-camera-aliases');if(!list||!editor)return;
      list.replaceChildren();
      const lines=editor.value.split(/\r?\n/);
      lines.forEach((line,index)=>{
        const phrase=line.trim();if(!phrase)return;
        const row=document.createElement('li'),label=document.createElement('span'),remove=document.createElement('button');
        row.className='actions';label.textContent=phrase;remove.type='button';remove.className='focusable';remove.textContent='삭제';
        remove.setAttribute('aria-label',phrase+' 호출 문구 삭제');
        remove.onclick=()=>{
          if(disposed||!stored||!settingsOwnedReady)return;
          lines.splice(index,1);editor.value=lines.join('\n');dirtySettingsIds.add('nf-camera-aliases');settingsEdits++;renderCameraAliases();
        };
        row.append(label,remove);list.append(row);
      });
    }
    if($('nf-camera-alias-add'))$('nf-camera-alias-add').onclick=()=>{
      if(disposed||!stored||!settingsOwnedReady)return;
      try{
        const input=$('nf-camera-alias-new'),editor=$('nf-camera-aliases'),phrase=input.value.trim();
        if(!phrase)throw Error('invalid_nova_camera_aliases');
        const commands={};for(const name of ['wakeWord','cameraWakeWord','exitWord','lunaWord'])commands[name]=$(fields[name])?.value;
        editor.value=cameraAliasesFromText([editor.value.trim(),phrase].filter(Boolean).join('\n'),commands).join('\n');
        dirtySettingsIds.add('nf-camera-aliases');settingsEdits++;renderCameraAliases();input.value='';input.focus();
      }catch(error){notice(error);}
    };
    $('nf-reload').onclick=()=>{settingsAttempts=0;catalogGeneration++;catalogAbort?.abort();catalogBusy=false;catalogLoaded=false;return loadSettings();};
    function snapshotErrorCode(raw){
      const text=String(raw||'');
      if(text==='camera_request_timeout'||text==='camera_device_failed')return text;
      if(/notallowed|permission|denied/i.test(text))return 'permission_denied';
      if(/notfound|overconstrained|no_video_track|not_supported/i.test(text))return 'camera_unavailable';
      const code=text.toLowerCase().replace(/[^a-z0-9_]/g,'_').replace(/^_+|_+$/g,'').slice(0,40);
      return /^[a-z0-9_]{1,40}$/.test(code)?code:'snapshot_failed';
    }
    /** 질문별 claim→새 프레임→결과 보고. 명시적 카메라 모드에서만 스트림을 유지한다. */
    async function startSnapshotJob(command,focus){
      clearSnapshotNotice();
      const mySource=cameraProfile==='single-any'?'watch':'phone';
      const dual=Array.isArray(command.sources)&&command.sources.length>1;
      const job={requestId:command.requestId,captureId:command.captureId,source:command.source,cancelled:false,capturing:false,uploadAttempts:0,abort:new AbortController()};
      captureJobs.set(command.captureId,job);
      const epoch=scopeEpoch,status=$('nova-snapshot-status'),deadline=Date.now()+Math.max(0,command.expiresInMs||0);
      const say=t=>{if(status)status.textContent=t;if(watchBar)watchBar.shot.textContent=t;};
      // 취소·OFF·생산자 교체·폐기는 남은 단계를 모두 무효화한다.
      const stale=()=>job.cancelled||cameraLocalBlocked||(snapshotLocalBlocked&&command.trigger!=='camera_wake'&&!sessionCameraMode)||epoch!==scopeEpoch||disposed;
      if(status?.dataset)for(const key of ['snapshotUploadMs','snapshotAccepted','snapshotDuplicate','snapshotUploadAttempt'])delete status.dataset[key];
      const post=(route,body)=>{
        const attempt=route==='snapshot/result'&&body.imageBase64?++job.uploadAttempts:null;
        return client.focusRequest(route,body,{signal:job.abort.signal,isCurrent:()=>!stale(),timeoutMs:Math.max(0,Math.min(deadline-Date.now(),15000)),onTiming:attempt===null?undefined:timing=>{
          if(stale()||captureJobs.get(command.captureId)!==job||!status?.dataset)return;
          status.dataset.snapshotUploadMs=timing.roundTripMs===null?'unknown':String(timing.roundTripMs);
          status.dataset.snapshotAccepted=timing.accepted===null?'unknown':String(timing.accepted);
          status.dataset.snapshotDuplicate=timing.duplicate===null?'unknown':String(timing.duplicate);
          status.dataset.snapshotUploadAttempt=String(attempt);
        }});
      };
      try{
        if(command.source==='META_GLASSES'){ // 동반 앱 어댑터 부재: 폴드 카메라 대체 없이 연결 필요 보고
          await post('snapshot/result',{requestId:job.requestId,captureId:job.captureId,error:'device_unavailable'});return;
        }
        if(!snapshotter){await post('snapshot/result',{requestId:job.requestId,captureId:job.captureId,error:'snapshot_unsupported'});return;}
        say('카메라를 준비합니다.');
        const claim=await post('snapshot/claim',{requestId:job.requestId,captureId:job.captureId,source:mySource});
        if(stale())return;
        // 서버가 승인한 최초 claim만 촬영한다. 합류/거부/만료 응답은 두 번째 촬영을 시작하지 않는다.
        if(!claim||claim.claimed!==true||claim.granted!==true)return;
        job.capturing=true;
        // vision-fast W1: 서버 전송용은 768px/q0.7/≤150KB로 축소한다(configs/vision-fast.yaml maxEdge·quality·targetBytes).
        const result=await snapshotter.captureOnce({facingMode:'environment',cameraProfile,maxLongEdge:768,quality:0.7,maxBytes:150*1024,timeoutMs:Math.max(0,Math.min(deadline-Date.now(),dual?3000:15000)),onState:({stage})=>{if(!stale())say(stage==='request'?'카메라 요청 응답을 기다립니다. 권한 선택 또는 장치 응답을 확인하세요.':stage==='video_ready'?'카메라 영상을 기다립니다.':'사진을 만드는 중.');}});
        job.capturing=false;
        if(stale())return;
        if(!result.ok){job.failed=true;snapshotNotice={requestId:command.requestId,server:focus?.serverInstanceId,activation:focus?.activationId,priorTurn:focus?.turnId||'',turn:'',version:Number.isSafeInteger(focus?.answerVersion)?focus.answerVersion:null};const code=snapshotErrorCode(result.error);say((messages[code]||messages.snapshot_failed)+watchErrorGuide(code));await post('snapshot/result',{requestId:job.requestId,captureId:job.captureId,error:code});return;}
        if(deadline-Date.now()<=0){await post('snapshot/result',{requestId:job.requestId,captureId:job.captureId,error:'snapshot_timeout'});return;} // 마감 이후 이미지는 올리지 않는다
        say('사진을 보내는 중.');
        job.image=result.base64;job.mediaType=result.mimeType;
        job.metrics={}; // Only bounded client-reported numbers; no raw callback object or payload.
        for(const key of ['cameraReadyMs','frameReadyMs','resizeMs','blackCheckMs','encodeMs','reencodeMs','cameraHeldMs','encodedChars','decodedBytes']){
          const value=result.metrics?.[key],limit=key==='encodedChars'?546136:key==='decodedBytes'?409600:30000;
          if(Number.isSafeInteger(value)&&value>=0&&value<=limit&&(!['encodedChars','decodedBytes'].includes(key)||value>0))job.metrics[key]=value;
        }
        await post('snapshot/result',{requestId:job.requestId,captureId:job.captureId,imageBase64:job.image,imageMediaType:job.mediaType,source:mySource,captureMetrics:job.metrics});
      }catch(error){
        // 업로드 응답 유실 추정: 네트워크/5xx 계열에서만, 마감 내·취소 전·같은 바이트로 한 번 재전송한다. 재촬영은 없다.
        const retryable=job.image&&!stale()&&deadline-Date.now()>0
          &&!(error?.status>=400&&error.status<500)&&error?.message!=='invalid_focus_action'&&error?.message!=='focus_session_stale';
        if(retryable){try{await post('snapshot/result',{requestId:job.requestId,captureId:job.captureId,imageBase64:job.image,imageMediaType:job.mediaType,source:mySource,captureMetrics:job.metrics});}catch{}}
      }finally{
        if(captureJobs.get(command.captureId)===job){captureJobs.delete(command.captureId);if(job.capturing)snapshotter?.stop?.();if(!job.failed)say('');}
      }
    }
    $('nova-settings-form').oninput=$('nova-settings-form').onchange=event=>{
      settingsEdits++;const id=event?.target?.id;
      if(id==='nf-camera-aliases')renderCameraAliases();
      if(id){dirtySettingsIds.add(id);if(id==='nf-answer-preset')dirtySettingsIds.add('nf-answer-instruction');if(id==='nf-answer-instruction')dirtySettingsIds.add('nf-answer-preset');if(id==='nf-answer-length-preset')dirtySettingsIds.add('nf-answer-length');}
      else for(const field of settingsInputIds)dirtySettingsIds.add(field);
      if($('nf-gesture-trigger')&&!$('nf-gesture-trigger').checked){gestureLocalBlocked=true;cancelGesture();}
    };
    $('nova-settings-form').onsubmit=async event=>{
      event.preventDefault();if(settingsBusy||!stored||!settingsOwnedReady)return;settingsBusy=true;$('nf-save').disabled=true;
      const saveEpoch=scopeEpoch,saveEdits=settingsEdits;
      if($('nf-gesture-trigger')&&!$('nf-gesture-trigger').checked){gestureLocalBlocked=true;cancelGesture();}
      const snapEnabled=$('nf-snapshot-enabled'),snapSource=$('nf-snapshot-source');
      const prev=stored.settings.snapshot||{enabled:false,source:'FOLD_REAR'};
      const wantEnabled=!!(snapEnabled&&snapEnabled.checked);
      const turningAutoOff=!!(snapEnabled&&prev.enabled&&!wantEnabled);
      try{
        // OFF 의도는 다른 입력의 검증·서버 저장보다 먼저 적용한다.
        if(turningAutoOff){snapshotLocalBlocked=true;cancelCaptureJobs({preserveMode:true});}
        if($('nf-camera-allowed')&&!$('nf-camera-allowed').checked){cameraLocalBlocked=true;cancelCaptureJobs();}
        const settings={presentation:{}};
        const rawLength=String($('nf-answer-length')?.value??'').trim();
        if(!/^[0-9]+$/.test(rawLength)||!Number.isSafeInteger(Number(rawLength))||Number(rawLength)<80||Number(rawLength)>800)throw Error('invalid_nova_settings');
        for(const [key,id] of Object.entries(fields)){const e=$(id);if(!e)continue;settings[key]=flags.has(key)?!!e.checked:key==='wakeWord'||key==='answerInstruction'||key==='cameraWakeWord'||key==='exitWord'||key==='lunaWord'?e.value:Number(e.value);}
        if(!Number.isInteger(settings.utteranceQuietMs)||(settings.utteranceQuietMs!==stored.settings.utteranceQuietMs&&(settings.utteranceQuietMs<3000||settings.utteranceQuietMs>5000)))throw Error('invalid_nova_quiet_ms');
        const webChoice=$('nf-web-search')?.value;
        if(webChoice==='inherit')settings.resetWebSearchPolicy=true;
        else if(webChoice==='true'||webChoice==='false')settings.webSearchEnabled=webChoice==='true';
        if($('nf-reasoning'))settings.reasoningPreset=$('nf-reasoning').value;
        if(['GENERAL','INTERVIEW','CUSTOM'].includes($('nf-answer-preset')?.value))settings.answerPreset=$('nf-answer-preset').value;
      for(const [key,id] of Object.entries(presentation)){const e=$(id);settings.presentation[key]=e.type==='checkbox'?e.checked:Number(e.value)*(key==='tailHoldMs'?1000:1);}
        // cameraAllowed=false는 사진 호출어·자동 촬영·시험 촬영 모두를 막는다. 구 페이지는 필드를 보내지 않아 서버 저장값을 유지한다.
        if(snapEnabled)settings.snapshot={enabled:wantEnabled,source:normSnapSource(snapSource&&snapSource.value),cameraAllowed:$('nf-camera-allowed')?$('nf-camera-allowed').checked:null};
        if(snapEnabled&&settings.snapshot.source!==prev.source)cancelCaptureJobs();
        if($('nf-answer-model')){
          const model=$('nf-answer-model').value;
          const exclusive=$('nf-answer-target').value==='GEMINI_WEBSEARCH_ONLY';
          const allowed=exclusive?fallbackPreference:$('nf-answer-fallback').checked;
          if(exclusive&&!model)throw Error('focus_search_model_required');
          const backups=modelInputs.slice(1).map(id=>$(id)?.value||'').filter(Boolean);
          if(allowed&&(new Set(backups).size!==backups.length||backups.includes(model)))throw Error('focus_model_selection_invalid');
          const keepBackups=exclusive||allowed||stored.settings.answerSelection?.routing?.executionTarget==='GEMINI_WEBSEARCH_ONLY';
          settings.answerSelection={mode:model?'FIXED':'AUTO',modelId:model||null,routing:{executionTarget:$('nf-answer-target').value,fallbackAllowed:allowed,allowedFallbackIds:keepBackups?backups:[]}};
        }
        if($('nf-recent-enabled'))settings.recentContext={enabled:$('nf-recent-enabled').checked,maxAgeSeconds:Number($('nf-recent-age').value),maxUtterances:Number($('nf-recent-count').value),tokenBudget:Number($('nf-recent-budget').value)};
        if($('nf-tcorr-enabled')){
          const rawT=String($('nf-tcorr-timeout')?.value??'').trim();
          if(!/^[0-9]+$/.test(rawT)||!Number.isSafeInteger(Number(rawT)))throw Error('invalid_nova_settings');
          settings.transcriptCorrection={enabled:$('nf-tcorr-enabled').checked,model:$('nf-tcorr-model')?.value||null,
            timeoutMs:Math.max(500,Math.min(8000,Number(rawT))),mode:['FAST','NORMAL'].includes($('nf-tcorr-mode')?.value)?$('nf-tcorr-mode').value:'NORMAL'};
        }
        // 루나 대본: '제목|본문' 블록을 빈 줄로 구분한다. 비우면 [] = 저장된 목록을 명시적으로 비운다(null이 아니라 빈 목록).
        if($('nf-camera-aliases'))settings.cameraAliases=cameraAliasesFromText($('nf-camera-aliases').value,settings);
        if($('nf-wake-aliases'))settings.wakeAliases=wakeAliasesFromText($('nf-wake-aliases').value,settings);
        if($('nf-luna-scripts')){
          const serialized=$('nf-luna-scripts').value,raw=serialized.trim();
          if(serialized===lunaSerializedText)settings.lunaScripts=lunaStructuredScripts.map(s=>({...s}));
          else if(!raw)settings.lunaScripts=[];
          else{
            const scripts=[];for(const block of raw.split(/\n{2,}(?=[^\n|]+\|)/)){const i=block.indexOf('|');if(i<1)throw Error('invalid_nova_luna_scripts');scripts.push({title:block.slice(0,i).trim(),text:block.slice(i+1).trim()});}
            if(scripts.length>10||scripts.some(s=>!s.title||!s.text))throw Error('invalid_nova_luna_scripts');
            settings.lunaScripts=scripts;
          }
        }
        if($('nf-memory-mode'))settings.memory={mode:$('nf-memory-mode').value||null,graphMode:$('nf-graph-mode').value||'OFF',maxEvidence:Number($('nf-max-evidence').value),embeddingPrefer:$('nf-embed-prefer').value||'CLOUD_THEN_LOCAL',webOnUnknown:$('nf-web-unknown').value===''?null:$('nf-web-unknown').value==='true'};
        const value=await client.focusRequest('settings',{settingsVersion:stored.settingsVersion,settings});if(disposed||scopeEpoch!==saveEpoch)return;
        if(Number.isSafeInteger(stored?.settingsVersion)&&Number.isSafeInteger(value?.settingsVersion)&&value.settingsVersion<stored.settingsVersion)return;
        if(saveEdits===settingsEdits){paintSettings(value);syncLengthPreset();}else{stored=value;}
        $('nf-status').textContent=saveEdits===settingsEdits?'설정을 저장했습니다.':'설정을 저장했습니다. 새로 편집한 값은 다음 저장에 적용합니다.';
        // ON은 서버 저장 성공 뒤에만 해제한다. 장치 변경은 자동 재촬영하지 않는다.
        if(snapEnabled&&wantEnabled)snapshotLocalBlocked=false;
        if(settings.snapshot?.cameraAllowed===true)cameraLocalBlocked=false;
        // 워치 카메라 모드는 이 기기 localStorage에만 저장한다 — 서버 공유 설정이 아니다.
        if($('nf-watch-camera')){const want=$('nf-watch-camera').checked,nextProfile=want?'single-any':'rear-strict';if(nextProfile!==cameraProfile)cancelCaptureJobs();try{if(want)host.localStorage?.setItem?.(camProfileKey,'watch');else host.localStorage?.removeItem?.(camProfileKey);}catch{}cameraProfile=nextProfile;}
        gestureLocalBlocked=stored.settings?.gestureTriggerEnabled!==true||$('nf-gesture-trigger')?.checked===false;if(gestureLocalBlocked)cancelGesture();
      }catch(error){
        if(disposed||scopeEpoch!==saveEpoch)return;
        notice(error);
        // CAS 충돌 — 다른 기기(렌즈 모드 저장 포함)가 먼저 버전을 올렸다. 그대로 두면 이후 저장이 전부 같은 낡은 CAS로 실패하므로 서버 기준을 다시 읽는다. 미저장 편집은 그대로 둔다.
        if(error?.message==='focus_settings_conflict'){settingsAttempts=0;void loadSettings();}
        // 서버 저장 실패 시에도 로컬 OFF는 유지한다 — 사용자의 OFF 의도가 우선이다.
        if(turningAutoOff){snapshotLocalBlocked=true;$('nf-status').textContent='이 기기의 촬영은 중지했습니다. 서버 설정 저장은 실패했습니다.';}
      }finally{settingsBusy=false;$('nf-save').disabled=disposed||!stored||!settingsOwnedReady;}
    };
    // 시험 촬영은 이 기기에서만 확인한다 — 서버 업로드·AI 호출 없이 한 장 찍고 즉시 해제한다.
    const testShot=$('nf-snapshot-test');
    if(testShot)testShot.onclick=async()=>{
      if(!snapshotter){notice({message:'snapshot_unsupported'});return;}
      if(cameraLocalBlocked||($('nf-camera-allowed')&&!$('nf-camera-allowed').checked)){if($('nf-snapshot-test-status'))$('nf-snapshot-test-status').textContent='카메라 사용 허용이 꺼져 있습니다.';return;}
      const shotEpoch=snapshotEpoch;
      const st=$('nf-snapshot-test-status'),img=$('nf-snapshot-preview');
      if(st)st.textContent='카메라를 준비합니다.';
      const r=await snapshotter.captureOnce({facingMode:'environment',cameraProfile,...(cameraProfile==='single-any'?{quality:0.75,maxLongEdge:1280,maxBytes:400*1024}:{})});
      if(disposed||shotEpoch!==snapshotEpoch)return;
      if(r.ok){
        if(img){img.src='data:'+r.mimeType+';base64,'+r.base64;img.hidden=false;}
        if(st)st.textContent='사진 '+r.width+'×'+r.height+' · 이 기기에서만 확인했습니다. AI에는 보내지 않았습니다.';
      }else if(st){const code=snapshotErrorCode(r.error);st.textContent=(messages[code]||messages[r.error]||('촬영 실패: '+r.error))+watchErrorGuide(code);}
    };
    async function history(before=null){
      if(historyJob)return;const job={};historyJob=job;
      const scope=cacheScope,epoch=scopeEpoch,key=String(before??'latest');
      const isCurrent=()=>!disposed&&epoch===scopeEpoch&&historyJob===job;
      try{
        let value,cached=false;
        try{value=await client.focusRequest('history',{beforeSequence:before,limit:10});}
        catch(error){if(!isCurrent())return;value=(await cache.read(scope).catch(()=>null))?.pages?.[key];if(!value)throw error;cached=true;}
        if(!isCurrent())return;
        if(!Array.isArray(value.turns)||value.turns.length>10)throw Error('focus_contract');
        if(!cached)await cache.change(scope,row=>{delete row.pages[key];row.pages[key]=value;while(Object.keys(row.pages).length>3)delete row.pages[Object.keys(row.pages)[0]];}).catch(()=>null);
        if(!isCurrent())return;
        const list=$('nova-history-list');list.replaceChildren();
        for(const turn of value.turns){
          const article=document.createElement('article'),question=document.createElement('p'),answer=document.createElement('p');
          question.textContent=turn.question?'나 · '+turn.question:'대화 원문 비저장';
          answer.textContent=turn.answer?'노바 · '+turn.answer:turn.state==='UNAVAILABLE'?'근거 부족 안내':turn.state==='COMPLETED'?'응답 완료':turn.state==='CANCELLED'?'취소된 질문':turn.state==='OUTCOME_UNKNOWN'?'응답 결과를 확인하지 못한 질문':'응답 처리 중';
          article.append(question,answer);list.append(article);
        }
        if(!value.turns.length)list.textContent='저장된 대화가 없습니다.';
        cursor=value.beforeSequence;$('nova-history-older').disabled=cursor==null;$('nova-history').hidden=false;
        if(cached)$('nf-status').textContent='저장된 임시 기록입니다. 연결 후 서버 기록을 다시 확인해 주세요.';
        else await reconcile();
      }catch(error){if(isCurrent())notice(error);}finally{if(historyJob===job)historyJob=null;}
    }
    $('nova-history-open').onclick=()=>history();$('nova-history-older').onclick=()=>history(cursor);$('nova-history-close').onclick=()=>{historyJob=null;$('nova-history').hidden=true;};
    function clearMemoryDraft(){
      memoryDraft=null;$('nf-memory-text').value='';$('nf-memory-entities').value='';$('nf-memory-confirm').checked=false;
      $('nf-memory-type').value='USER_REPORTED';$('nf-memory-list').replaceChildren();
    }
    function memoryNotice(text){$('nf-memory-status').textContent=text;}
    async function memoryRead(){
      const epoch=scopeEpoch;
      try{
        const facts=await client.focusRequest('memory/read');if(epoch!==scopeEpoch||disposed)return;
        if(!Array.isArray(facts)||facts.length>256)throw Error('focus_contract');
        const list=$('nf-memory-list');list.replaceChildren();
        for(const fact of facts){
          const row=document.createElement('article'),title=document.createElement('p'),text=document.createElement('p');
          title.textContent='기억 '+fact.sourceId.slice(0,8)+' · 수정 '+fact.revision+' · '+({USER_REPORTED:'사용자 보고',HYPOTHESIS:'가설',ASSISTANT_GENERATED:'AI 생성 · 미검증'}[fact.assertionType]||'미검증');
          text.textContent=fact.text;
          const edit=document.createElement('button'),remove=document.createElement('button');edit.type=remove.type='button';
          edit.className=remove.className='focusable';edit.textContent='정정';remove.textContent='삭제';
          edit.onclick=()=>{memoryDraft={sourceId:fact.sourceId,expectedRevision:fact.revision};$('nf-memory-text').value=fact.text;$('nf-memory-entities').value=fact.entities.join(', ');$('nf-memory-type').value=fact.assertionType;$('nf-memory-confirm').checked=false;};
          remove.onclick=async()=>{if(memoryBusy||!stored)return;memoryBusy=true;
            try{await client.focusRequest('memory/delete',{sourceId:fact.sourceId,revision:fact.revision,consentRevision:stored.settingsVersion});
              if(epoch!==scopeEpoch||disposed)return;clearMemoryDraft();memoryNotice('이 기억을 이후 검색에서 제외했습니다.');await memoryRead();}
            catch{memoryNotice('삭제 상태를 확인하지 못했습니다. 목록을 다시 불러와 주세요.');}finally{memoryBusy=false;}};
          row.append(title,text,edit,remove);list.append(row);
        }
        if(!facts.length)list.textContent='직접 저장한 기억이 없습니다.';
      }catch{memoryNotice('목록을 불러오지 못했습니다. 현재 수음 기기와 연결을 확인해 주세요.');}
    }
    $('nf-memory-read').onclick=memoryRead;$('nf-memory-new').onclick=clearMemoryDraft;
    $('nf-memory-form').onsubmit=async event=>{
      event.preventDefault();if(memoryBusy||!stored)return;
      if(!stored.settings.rememberFactsEnabled){memoryNotice('위 설정에서 선택한 사실 저장을 켜고 저장해 주세요.');return;}
      if(!$('nf-memory-confirm').checked||!$('nf-memory-text').value.trim()){memoryNotice('저장할 내용과 동의 표시를 확인해 주세요.');return;}
      const epoch=scopeEpoch;
      if(!memoryDraft)memoryDraft={sourceId:host.crypto.randomUUID(),expectedRevision:0};
      const edit={...memoryDraft,consentRevision:stored.settingsVersion,text:$('nf-memory-text').value.trim(),
        entities:$('nf-memory-entities').value.split(',').map(x=>x.trim()).filter(Boolean),
        assertionType:$('nf-memory-type').value||'USER_REPORTED',confirmed:true};
      memoryBusy=true;$('nf-memory-save').disabled=true;
      try{await client.focusRequest('memory/save',{edit});if(epoch!==scopeEpoch||disposed)return;
        clearMemoryDraft();memoryNotice('선택한 사실을 저장했습니다. 대화 전체는 저장하지 않습니다.');await memoryRead();}
      catch{memoryNotice('저장을 확인하지 못했습니다. 내용과 최신 설정을 확인한 뒤 다시 시도해 주세요.');}
      finally{memoryBusy=false;$('nf-memory-save').disabled=false;}
    };
    function update(state){
      const key=state.assistId+':'+state.epoch;
      if(transportScope&&transportScope!==key)cancelManualOpen();
      const owned=state.ready&&state.focusProducer===true;if(settingsOwnedReady&&!owned){activeSettingsRead=++settingsReadId;loading=false;}settingsOwnedReady=owned;
      $('nova-open').disabled=!!manualOpenJob||(!owned&&!canPrepareManual(state));$('nova-history-open').disabled=!owned;
      const sameTransport=transportScope===key;
      if(state.focus||!sameTransport){
        const activation=state.focus?.active?state.focus.serverInstanceId+':'+state.focus.activationId:'';
        if(captureActivation&&captureActivation!==activation)cancelCaptureJobs();
        captureActivation=activation;
      }
      // Preserve projection retirement/version fences until the transport identity changes.
      if(state.assistId&&Number.isSafeInteger(state.epoch)&&state.epoch>0&&!sameTransport)projection.reset?.();
      transportScope=key;
      if((owned&&loaded!==key)||(!owned&&loaded&&loaded!==key)){
        activeSettingsRead=++settingsReadId;loading=false;
        if(settingsDraftScope!==key){
          settingsDraftScope=key;settingsEdits=0;settingsPaintedEdits=0;dirtySettingsIds.clear();
          customInstructionDraft='';customInstructionKnown=false;lastAnswerPreset='GENERAL';lunaStructuredScripts=[];lunaSerializedText='';
          if(answerInstruction)answerInstruction.value='';if(answerPreset)answerPreset.value='GENERAL';if($('nf-luna-scripts'))$('nf-luna-scripts').value='';
        }
        cancelGesture();gestureLocalBlocked=false;
        snapshotLocalBlocked=false;cameraLocalBlocked=false;cancelCaptureJobs();
        clearContent();clearMemoryDraft();wasActive=false;
        scopeEpoch++;cacheScope='';pendingInput=null;$('nova-question').value='';$('nova-question').disabled=true;$('nova-history-list').replaceChildren();$('nova-history').hidden=true;
        catalogGeneration++;catalogAbort?.abort();catalogBusy=false;catalogLoaded=false;catalogRows=[];
        loaded=owned?key:'';stored=null;settingsAttempts=0;$('nf-save').disabled=true;
      }
      if(!owned){cancelCaptureJobs();$('nf-save').disabled=true;}else if(!settingsBusy){$('nf-save').disabled=!stored;}
      if(owned&&!stored&&!loading)void loadSettings();
      const command=state.focusControl,cameraWake=command?.kind==='snapshot'&&command.trigger==='camera_wake'&&command.captureId&&command.requestId&&command.expiresInMs>0;
      // 한 번의 사진 호출은 현재 activation에 유지한다. 서버의 false(노바 전환)는 항상 우선한다.
      const cameraMode=owned&&state.focus?.active===true&&!cameraLocalBlocked&&stored?.settings?.snapshot?.cameraAllowed!==false
        &&(state.focus.cameraMode===true||(state.focus.cameraMode!==false&&(sessionCameraMode||cameraWake)));
      if(sessionCameraMode&&!cameraMode)cancelCaptureJobs(); // 같은 activation의 노바 전환도 늦은 촬영·업로드를 무효화한다.
      sessionCameraMode=!!cameraMode;snapshotter?.setCameraMode?.(sessionCameraMode&&!document.hidden);
      // 확정 질문의 단발 촬영 명령은 생산자 폴링 응답으로만 도착한다. 이미 claim된 명령은
      // 이전 구현체의 작업일 수 있으므로 자동 재생 없이 0회로 둔다. 로컬 OFF 의도가 있으면 시작하지 않는다.
      // 사진 호출어(trigger==='camera_wake') 명령은 자동 촬영 OFF·로컬 OFF 의도와 무관하게 실행한다 — 카메라 전체 차단(cameraAllowed)만 막는다.
      updateSnapshotNotice(state.focus);
      // 다중 장치 명령(sources)은 내 source 슬롯이 열려 있을 때만 참여한다 — 다른 장치의 claim은 내 촬영을 막지 않는다.
      const mySource=cameraProfile==='single-any'?'watch':'phone';
      const snapSources=command&&Array.isArray(command.sources)&&command.sources.length?command.sources:null;
      const claimOpen=command&&(snapSources?snapSources.includes(mySource)&&!(command.claimedSources||[]).includes(mySource):!command.claimed);
      if(command&&command.kind==='snapshot'&&command.captureId&&command.requestId&&owned&&command.expiresInMs>0
        &&state.focus?.cameraMode!==false&&!document.hidden
        &&(sessionCameraMode||cameraWake||(!snapshotLocalBlocked&&(stored==null||stored.settings?.snapshot?.enabled!==false)))
        &&!cameraLocalBlocked&&(stored?.settings?.snapshot?.cameraAllowed!==false)
        &&!captureJobs.has(command.captureId)&&captureJobs.size===0&&claimOpen)void startSnapshotJob(command,state.focus);
      // 안경 손짓 선택은 seq로 중복 실행을 막는다 — 서버가 TTL 안에서 같은 pick을 반복해 내려준다.
      const gesture=state.focus?.gesture,pickSeq=gesture?.seq;
      if(!owned||gesture?.enabled!==true)cancelGesture();
      if(owned&&gesture?.pick&&Number.isSafeInteger(pickSeq)){
        const pickKey=state.assistId+':'+state.epoch+':'+pickSeq;
        if(pickKey!==gestureHandled&&(stored||gesture?.enabled!==true||gestureLocalBlocked)){gestureHandled=pickKey;if(gesture?.enabled===true&&!gestureLocalBlocked)runGesture(gesture.pick,state);}
      }
      if(wasActive&&!state.focus?.active){cancelGesture();scopeEpoch++;clearContent();cancelCaptureJobs();}
      wasActive=!!state.focus?.active;
      projection.update(state.focus,state.ready&&state.connection==='READY',state.connection);
      if(watchBar)watchConn(({READY:'서버 연결됨',PREPARING:'서버 연결 중',RECONNECTING:'재연결 중',DISCONNECTED:'연결 끊김',PAIRING:'승인 대기',PAUSED:'일시 중지'})[state.connection]||state.connection||'대기');
      if(state.focus?.reason&&messages[state.focus.reason])notice({message:state.focus.reason});
    }
    // 페이지가 숨겨지거나 닫히면 진행 중 촬영과 업로드를 취소한다. 돌아와도 자동 재촬영은 없다.
    const cancelOnHide=()=>{if(document.hidden){cancelManualOpen();cancelCaptureJobs({preserveMode:true});}};
    // 화면이 다시 보이면 화면 유지 요청만 다시 건다 — 취소된 작업 자동 재촬영은 없다.
    const resumeOnVisible=()=>{if(!document.hidden&&watchMode&&!wakeLock)void requestWakeLock();};
    document.addEventListener('visibilitychange',projection.visibility);
    document.addEventListener('visibilitychange',cancelOnHide);
    document.addEventListener('visibilitychange',resumeOnVisible);
    const onPageHide=()=>{cancelManualOpen();cancelGesture();cancelCaptureJobs();};host.addEventListener?.('pagehide',onPageHide);
    return {update,close,active:projection.isActive,dispose:()=>{disposed=true;cancelManualOpen();lens?.dispose();cancelGesture();catalogGeneration++;catalogAbort?.abort();scopeEpoch++;clearContent();clearMemoryDraft();cancelCaptureJobs();document.removeEventListener('visibilitychange',cancelOnHide);document.removeEventListener('visibilitychange',resumeOnVisible);if(watchClockTimer!=null)host.clearInterval?.(watchClockTimer);try{wakeLock?.release?.();}catch{}try{document.documentElement.classList.remove('awx-watch-cam');}catch{}document.getElementById('awx-watch-status')?.remove?.();host.removeEventListener?.('pagehide',onPageHide);projection.dispose();}};
  }
  return {mount,createCache};
});
