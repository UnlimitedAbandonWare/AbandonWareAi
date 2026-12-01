(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory(require('./display-core.js'));
  else root.DisplayConversate = factory(root.DisplayCore);
})(typeof globalThis !== 'undefined' ? globalThis : this, function (core) {
  'use strict';
  function createCommitter({ setMessage, submit, record = () => {} }) {
    let composing = false, cancelled = false, pending = null;
    function commit(event) {
      record('change'); setMessage(event.target.value);
      if (cancelled) return;
      if (composing || event.isComposing) { pending = event; return; }
      pending = null; submit();
    }
    return {
      input(event) { record('input'); cancelled = false; setMessage(event.target.value); },
      change: commit,
      activate() { record('activate'); cancelled = false; },
      compositionstart() { record('compositionstart'); composing = true; },
      compositionend() { record('compositionend'); composing = false; if (pending && !cancelled) { const event = pending; pending = null; commit({ target: event.target }); } },
      cancel() { record('escape'); cancelled = true; pending = null; },
      isComposing() { return composing; }
    };
  }
  function createClient(options = {}) {
    const transcription = options.transcription === true;
    const fetchImpl = options.fetchImpl || globalThis.fetch.bind(globalThis);
    const setTimer = options.setTimer || setTimeout, clearTimer = options.clearTimer || clearTimeout;
    const now = options.now || (() => performance.now()), uuid = options.uuid || core.requestUuid;
    const notify = () => options.onChange?.(state);
    const clientId = uuid().replace(/-/g, '');
    const state = { phase: 'IDLE', connection: 'PREPARING', message: '', result: null, error: null, metrics: null };
    let revision = 0, submittedRevision = -1, generation = 0, pollGeneration = 0, session = null, active = false;
    let timer = null, flight = null, connecting = null, retry = 1000, reconnectAt = 0, restored = true, lastCard = '';
    const requests = new Map(), events = [];
    let diagnosticSequence=0,diagnosticWindow=0,diagnosticCount=0;const diagnosticSeen=new Map();
    async function captureDiagnostic(fields){
      const stages=['precheck','mic_open','audio_graph','server_begin','transport'];if(!stages.includes(fields?.stage))return;
      const stamp=now();if(stamp-diagnosticWindow>=60000){diagnosticWindow=stamp;diagnosticCount=0;diagnosticSeen.clear();}
      const errorCode=/^[a-z_][a-z0-9_]{0,63}$/.test(fields.errorCode||'')?fields.errorCode:'audio_transport_failed';
      const key=fields.stage+':'+errorCode;if(diagnosticCount>=16||diagnosticSeen.has(key)&&stamp-diagnosticSeen.get(key)<15000)return;
      diagnosticSeen.set(key,stamp);diagnosticCount++;
      const httpStatus=Number.isInteger(fields.httpStatus)&&(fields.httpStatus===0||fields.httpStatus>=100&&fields.httpStatus<=599)?fields.httpStatus:0;
      const payload={runtimeId:clientId,event:'capture_error',sequence:++diagnosticSequence,visible:globalThis.document?.hidden!==true,
        code:httpStatus?'http_'+httpStatus:/timeout/.test(errorCode)?'timeout':fields.stage==='precheck'?'unsupported':'network',
        stage:fields.stage,httpStatus,epoch:Number.isSafeInteger(fields.epoch)&&fields.epoch>=0?fields.epoch:0,
        producerMismatch:fields.producerMismatch===true,lastFrameAgeMs:Number.isFinite(fields.lastFrameAgeMs)?Math.max(0,Math.min(600000,Math.round(fields.lastFrameAgeMs))):null,errorCode};
      const controller=new AbortController(),timeout=setTimer(()=>controller.abort(),3000);requests.set(controller,'diagnostics');
      try{await fetchImpl('/api/assist/display/relay/diagnostics',{method:'POST',credentials:'same-origin',signal:controller.signal,
        headers:{'Content-Type':'application/json','X-Display-Client':'1','X-Display-Runtime':clientId,...(options.testChannel?{'X-Display-Test-Channel':options.testChannel}:{})},body:JSON.stringify(payload)});}catch{}
      finally{clearTimer(timeout);requests.delete(controller);}
    }
    let voice = null, voiceStarting = null, voiceStopping = false, seenVersion = -1;
    let shownHintKey='',shownCaptionKey='',captionTimer=null, hintTimer=null, resultTimer=null, joinRequest=null, errors=0;
    let presentationRevision=0,localAutoHints=null,autoGrantTimer=null,errorScope=null;
    const retiredAutoHints=new Set(),retiredCaptions=new Set();
    function setAutoVoicePresentation(enabled){presentationRevision++;localAutoHints=enabled===true;if(!enabled){if(shownHintKey)retiredAutoHints.add(shownHintKey);clearTimer(hintTimer);state.hint=null;state.result=null;notify();}}
    function autoVoicePresentation(){return state.autoVoiceSettings?.modeEnabled?{autoVoiceTrigger:{presentationRevision,hintsEnabled:localAutoHints!==false&&state.autoVoiceSettings.hintsEnabled!==false}}:{};}
    state.clientId=clientId;state.caption=null;state.hint=null;state.role='DISPLAY';state.linked=false;state.linkPending=false;state.reconnects=0;
    function recordEvent(event) { events.push(event); if (events.length > 12) events.shift(); }
    function setMessage(value) { if (String(value) !== state.message) { revision++; state.message = String(value); } notify(); }
    function canSubmit() { return !flight && !voice && !voiceStarting && !voiceStopping && now() >= reconnectAt && state.message.trim().length > 0 && state.message.length <= 2000 && revision !== submittedRevision; }
    function finish() { if (flight) { clearTimer(flight.timer); flight.resolve(true); flight = null; } }
    function fail(code, message) { state.phase = 'ERROR'; state.error = { code, message }; errorScope='turn'; finish(); notify(); }
    async function post(route, body, opts) {
      const bound=Object.prototype.hasOwnProperty.call(body||{},'assistId')?{assistId:body.assistId,epoch:body.epoch}:connection(),stamp=pollGeneration;
      if(options.lens===true)route=route==='ack'?'lens/ack':['transcription','poll'].includes(route)?'lens':route;
      const controller = new AbortController(); let timeout;
      // snapshot 업로드 같은 외부 작업 취소 신호를 이 요청의 abort로 연결한다.
      if(opts?.signal){if(opts.signal.aborted)controller.abort();else opts.signal.addEventListener('abort',()=>controller.abort(),{once:true});}
      // Keep the bounded server-stop request alive when pagehide disposes the client.
      if (route !== 'audio/stop') requests.set(controller, route);
      try {
        const began=now();
        const work = (async () => {
          const response = await fetchImpl('/api/assist/display/' + route, { method: 'POST', credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', 'X-Display-Client': '1',
              ...(['focus/memory/save','focus/memory/search'].includes(route)?{'X-Budget-Ms':'5000'}:{}),
              ...(options.testChannel?{'X-Display-Test-Channel':options.testChannel}:{}) }, body: JSON.stringify(body), signal: controller.signal, keepalive: route === 'audio/stop' });
          if (!response.ok) {
            const seconds = Number(response.headers.get('Retry-After')),current=connection();
            if (response.status === 429 && Number.isFinite(seconds) && seconds > 0 && stamp===pollGeneration && current.assistId===bound.assistId && current.epoch===bound.epoch) reconnectAt = now() + Math.min(seconds, 3600) * 1000;
            let detail;try{detail=await response.json();}catch{}
            const reason=/^([a-z_]{1,64})(?::([A-Za-z0-9_.]{1,64}))?$/.exec(detail?.reason||'');
            const error = new Error(reason?reason[1]:'display_http');if(reason?.[2])error.field=reason[2]; error.status = response.status;if(response.status===429&&Number.isFinite(seconds)&&seconds>0)error.retryAfterMs=Math.min(seconds,3600)*1000;throw error;
          }
          const payload = await response.json(), view=route==='audio/chunk-batch'?payload?.view:payload;
          if(route==='link/code'||route==='link/join'||route==='lens/link'||route==='lens/text'||route.startsWith('focus/'))return view;
          if (!view || !/^[a-f0-9-]{36}$/.test(view.assistId) || !Number.isSafeInteger(view.epoch) || view.epoch < 1 || typeof view.ready !== 'boolean') throw Error('display-contract');
          view.roundTripMs=Math.max(0,Math.round(now()-began));
          if(transcription){
            const c=view.caption;
            if(c!=null&&(!/^[A-Za-z0-9._:-]{1,80}$/.test(c.utteranceId||'')||!Number.isSafeInteger(c.revision)||c.revision<0||typeof c.text!=='string'||c.text.length>(c.rolling===true?16385:2048)||typeof c.isFinal!=='boolean'))throw Error('display-contract');
            if(!Number.isSafeInteger(view.version)||view.version<1||!Number.isFinite(view.captionTtlMs)||!Number.isFinite(view.cardTtlMs))throw Error('display-contract');
          }
          if(route==='audio/chunk-batch'){
            if(payload.acceptedCount!==body.frames.length||payload.acceptedThrough!==body.frames.at(-1).sequence)throw Error('display-contract');
            return {view,acceptedCount:payload.acceptedCount,acceptedThrough:payload.acceptedThrough};
          }
          return view;
        })();
        return await Promise.race([work, new Promise((_, reject) => { timeout = setTimer(() => { controller.abort(); reject(Error('display-timeout')); }, route === 'audio/start' ? 35000 : route === 'audio/chunk-batch' ? 20000 : route === 'audio/stop' && body.finish === true ? 6500 : opts?.timeoutMs || (['bootstrap','transcription','phone-test'].includes(route)?10000:options.requestTimeoutMs || 4000)); })]);
      } finally { clearTimer(timeout); requests.delete(controller); }
    }
    function connection() { return { assistId: session?.assistId || null, epoch: session?.epoch || 0, clientId }; }
    function connect(activate=false) {
      if (!connecting) connecting = post(transcription?(options.standalone===true?'phone-test':'transcription'):'bootstrap', {...connection(),activate:options.standalone===true&&activate===true}).finally(() => { connecting = null; });
      return connecting;
    }
    function apply(view) {
      const newAssist=session?.assistId!==view.assistId;
      if(transcription&&session?.assistId===view.assistId&&view.epoch<session.epoch)return;
      if (session?.assistId === view.assistId && session.epoch === view.epoch && Number.isSafeInteger(view.version) && view.version < seenVersion) return;
      const currentLens=state.testStatus,incomingLens=view.testStatus;
      const preserveLens=session?.assistId===view.assistId&&session?.epoch===view.epoch&&currentLens?.lensSettingsScope!=null&&currentLens.lensSettingsScope===incomingLens?.lensSettingsScope&&Number.isSafeInteger(currentLens.lensSettingsVersion)&&Number.isSafeInteger(incomingLens.lensSettingsVersion)&&incomingLens.lensSettingsVersion<currentLens.lensSettingsVersion;
      if (session?.assistId !== view.assistId || session.epoch !== view.epoch) { seenVersion = -1; retiredCaptions.clear(); }
      if (Number.isSafeInteger(view.version)) seenVersion = view.version;
      session = { assistId: view.assistId, epoch: view.epoch };
      state.assistId=view.assistId;
      state.connection = view.ready ? 'READY' : view.state === 'PAUSED' ? 'PAUSED' : 'PREPARING'; retry = 1000;
      state.audioAvailable = view.audioAvailable === true;
      state.audioState = view.audioState;
      state.audioFinished = view.audioFinished === true;state.audioRenewAfterMs=view.audioRenewAfterMs;
      state.testStatus = preserveLens?{...incomingLens,lensDisplay:currentLens.lensDisplay,lensSettingsVersion:currentLens.lensSettingsVersion,lensSettingsScope:currentLens.lensSettingsScope}:view.testStatus || null;
      // 서버 acked view 의 토글 값을 모든 클라이언트 상태에 반영 — 필드가 없는(lens) view 는 덮지 않는다.
      if(typeof view.hintsEnabled==='boolean')state.hintsEnabled=view.hintsEnabled;
      state.focusProducer = view.focusProducer === true;
      // 생산자 폴링 응답에만 담기는 단발 촬영 명령 — 비생산자/구독자에게는 서버가 null을 돌려준다.
      state.focusControl = view.focusControl || null;
      if(newAssist){localAutoHints=null;presentationRevision=0;retiredAutoHints.clear();shownHintKey='';clearTimer(hintTimer);state.hint=null;retiredCaptions.clear();shownCaptionKey='';clearTimer(captionTimer);state.caption=null;errorScope=null;}
      if(!preserveLens)state.autoVoiceSettings=view.autoVoiceSettings||null;
      state.autoVoiceRuntime=view.autoVoiceRuntime||{state:'DISARMED'};
      let autoGrantLife=Infinity;
      if(state.autoVoiceSettings?.modeEnabled){const grant=state.autoVoiceRuntime;autoGrantLife=Math.min(grant.activationValidUntil||0,grant.hintDisplayValidUntil||0)-(options.wallNow||Date.now)();
        clearTimer(autoGrantTimer);const withdraw=()=>{if(shownHintKey)retiredAutoHints.add(shownHintKey);state.hint=null;state.result=null;notify();};
        if(grant.state!=='ACTIVE'||autoGrantLife<=0){autoGrantLife=0;withdraw();}else autoGrantTimer=setTimer(withdraw,Math.min(5000,autoGrantLife));
      }
      applyFocus(view.focus||null);
      if(transcription){
        errors=0;state.reason=view.reason;state.role=view.role;state.linked=view.linked;state.linkPending=view.linkPending;state.confirmation=view.confirmation;
        state.epoch=view.epoch;state.version=view.version;
        state.roundTripMs=view.roundTripMs;state.ready=view.ready;
        const captionLife=Math.min(120000,Math.max(0,view.captionTtlMs-view.roundTripMs));
        // 캡션 TTL은 첫 표시 시점에만 건다 — 같은 캡션 재폴링은 연장하지 않고, rolling은 서버 계약상 만료가 없다.
        const captionNext=view.caption;
        if(view.ready&&captionNext?.text?.trim()&&(captionNext.rolling===true||captionLife>0)){
          const captionKey=(captionNext.utteranceId||'')+'|'+String(captionNext.revision)+'|'+captionNext.text;
          if(captionKey!==shownCaptionKey&&!retiredCaptions.has(captionKey)){
            if(shownCaptionKey)retiredCaptions.add(shownCaptionKey);
            shownCaptionKey=captionKey;state.caption=captionNext;clearTimer(captionTimer);
            if(captionNext.rolling!==true)captionTimer=setTimer(()=>{retiredCaptions.add(captionKey);if(shownCaptionKey===captionKey){state.caption=null;notify();}},captionLife);
          }
        }
        // 서버가 캡션을 내리면(만료·포커스·producer 교체로 null) 로컬 잔여 TTL/rolling 잔상과 무관하게 지운다.
        else if(view.ready&&captionNext==null){shownCaptionKey='';clearTimer(captionTimer);state.caption=null;}
        const hintLife=Math.min(120000,Math.max(0,view.cardTtlMs-view.roundTripMs));
        const candidate=view.ready&&(options.lens===true||view.hintsEnabled)&&hintLife>0&&autoGrantLife>0&&['ANSWER','SUGGESTION','TERM','PERSON','CONCEPT','BIO','FACT','RAG','CUE','RAG_CUE','API_DIRECT'].includes(view.card?.kind)?view.card:null;
        const cuePrefix={ANSWER:'답 · ',TERM:'용어 · ',NEXT:'다음 · '}[view.cueKind]||'';
        const presented=candidate&&cuePrefix?{...candidate,text:cuePrefix+candidate.text,
          detailPages:Array.isArray(candidate.detailPages)&&candidate.detailPages.length?[cuePrefix+candidate.detailPages[0],...candidate.detailPages.slice(1)]:candidate.detailPages}:candidate;
        if(state.autoVoiceSettings?.modeEnabled&&(!candidate||view.hintsEnabled===false||localAutoHints===false)){
          if(shownHintKey)retiredAutoHints.add(shownHintKey);clearTimer(hintTimer);state.hint=null;state.result=null;
        }
        else if(view.hintsEnabled===false&&options.lens!==true){clearTimer(hintTimer);shownHintKey='';state.hint=null;}
        else if(candidate){const key=candidate.requestId||String(candidate.expiresAt);
          // TTL? ? ????? ?? ? ?? ?? ???? ???? ??, ??? ?? ???? ???.
          if(key!==shownHintKey&&!retiredAutoHints.has(key)){if(shownHintKey)retiredAutoHints.add(shownHintKey);shownHintKey=key;clearTimer(hintTimer);state.hint=presented;hintTimer=setTimer(()=>{retiredAutoHints.add(key);if(shownHintKey===key){state.hint=null;notify();}},hintLife);}
        }
        // 후보 카드가 없는 모든 acked view(만료·drop·lens 의 card:null)는 잔상 힌트를 지운다.
        else{clearTimer(hintTimer);shownHintKey='';state.hint=null;}
        // transport 에러는 폴링이 살아난 이 apply에서만 회복한다 — 턴 에러는 그 턴의 성공 응답(RESULT/카드)만 지운다.
        if(errorScope==='poll'){state.error=null;errorScope=null;}
        if(flight&&view.requestId===flight.id&&!view.processing&&/^OPENAI_DIRECT_(OK|ERROR)$/.test(view.reason)){
          state.phase=view.reason==='OPENAI_DIRECT_OK'?'RESULT':'ERROR';
          if(state.phase==='ERROR'){state.error={code:'openai_direct_error',message:'단일 OpenAI 호출에 실패했습니다. 재호출하지 않았습니다.'};errorScope='turn';}
          else{state.error=null;errorScope=null;}
          finish();
        }
        else if(['CUE_GATE_UNAVAILABLE','CUE_EVIDENCE_UNAVAILABLE','API_UNAVAILABLE','GENERATION_UNAVAILABLE','GENERATION_INVALID_OUTPUT','GENERATION_TIMEOUT','GENERATION_INPUT_REJECTED','GENERATION_DENIED','GENERATION_RATE_LIMITED','MODEL_UNAVAILABLE','MODEL_NOT_FOUND','RATE_LIMITED','ADMISSION_UNAVAILABLE','PROCESSING_FAILED','RAG_TIMEOUT','QUEUE_LIMIT','DUPLICATE','BACKCHANNEL'].includes(view.reason)){
          const statusText=view.card?.kind==='STATUS'&&typeof view.card.text==='string'&&view.card.text.length>0&&view.card.text.length<=400?view.card.text:'';
          state.error={code:view.reason.toLowerCase(),text:statusText};errorScope='turn';
        }
        else if(candidate){state.error=null;errorScope=null;}
        notify();return;
      }
      const card = view.card;
      const voiceCard = voice && voice.ready && view.epoch === voice.epoch && card?.requestId === view.voiceRequestId && card?.requestId !== voice.baseline;
      const eligible = card && (flight ? card.requestId === flight.id : voice ? voiceCard : restored);
      if (voice?.ready && view.processing && view.voiceRequestId && view.voiceRequestId !== voice.baseline) { state.phase = 'LOADING'; state.error = null; }
      if (eligible && card.requestId !== lastCard) {
        const pages = Array.isArray(card.detailPages) && card.detailPages.length ? card.detailPages : [card.text];
        if (pages.length > 128 || pages.some(text => typeof text !== 'string' || Array.from(text).length > 120)) throw Error('display-card-contract');
        lastCard = card.requestId; restored = false;
        state.result = { answer: pages.join(''), fallback: card.kind === 'FALLBACK',
          sources: (Array.isArray(card.sourceTitles) ? card.sourceTitles : []).slice(0, 4).filter(t => typeof t === 'string').map(title => ({ title, url: null, marker: '' })) };
        state.phase = 'RESULT'; state.error = null;
        clearTimer(resultTimer);
        const shownRequest=card.requestId,shownRevision=revision;
        resultTimer=setTimer(()=>{if(lastCard===shownRequest){state.result=null;if(revision===shownRevision)state.message='';if(!flight)state.phase='IDLE';notify();}},
          Math.min(20000,Math.max(0,(Number.isFinite(view.cardTtlMs)?view.cardTtlMs:15000)-view.roundTripMs)));
        state.metrics = { roundTripMs: flight ? Math.round(now() - flight.started) : 0, processingMs: view.processingMs, duplicates: view.duplicates };
        finish();
      } else if(flight&&view.requestId===flight.id&&!view.processing&&view.reason==='NO_CUE'){
        state.phase='IDLE';state.reason='NO_CUE';state.result=null;state.error=null;finish();
      } else if (flight && view.requestId === flight.id && !view.processing && ['CUE_GATE_UNAVAILABLE','CUE_EVIDENCE_UNAVAILABLE','API_UNAVAILABLE','GENERATION_UNAVAILABLE','GENERATION_INVALID_OUTPUT','GENERATION_TIMEOUT','GENERATION_INPUT_REJECTED','GENERATION_DENIED','GENERATION_RATE_LIMITED','MODEL_UNAVAILABLE','MODEL_NOT_FOUND','RATE_LIMITED','ADMISSION_UNAVAILABLE','PROCESSING_FAILED','RAG_TIMEOUT','QUEUE_LIMIT','DUPLICATE','BACKCHANNEL'].includes(view.reason)) {
        fail(view.reason.toLowerCase(), view.reason === 'DUPLICATE' ? '같은 입력은 한 번만 처리합니다.' : '답변을 완료하지 못했습니다. 잠시 후 새 질문을 입력해 주세요.');
      }
      notify();
    }
    function schedule(delay) { clearTimer(timer); if (active) timer = setTimer(tick, Math.max(delay, reconnectAt - now())); }
    async function tick() {
      if (!active) return;
      const stamp = generation, pollStamp = pollGeneration;
      try {
        const view = await (session ? post('poll', connection()) : connect());
        if (!active || stamp !== generation || pollStamp !== pollGeneration) return;
        apply(view); schedule(1000);
      } catch (error) {
        if (!active || stamp !== generation || pollStamp !== pollGeneration) return;
        if (error.status === 404 || (error.status === 409 && voice == null && !voiceStopping)) session = null;
        if(transcription){
          if(errorScope!=='turn'){state.error={code:error.message};errorScope='poll';}recordEvent('transcript_preserved'); // 턴 에러는 전송 일시 장애로 덮지 않는다.
          if(error.message==='link_pending'){state.linkPending=true;state.connection='PAIRING';notify();schedule(4000);return;}
          state.reconnects++;errors++;
          if(error.status===403||(errors>=3&&error.message==='display-contract')){state.connection='DISCONNECTED';active=false;notify();return;}
        }
        state.connection = 'RECONNECTING'; notify(); schedule(retry); retry = Math.min(retry * 2, 30000);
      }
    }
    function start() { if (active) return; active = true;errors=0;state.connection = 'PREPARING'; notify(); tick(); }
    function pause() { active = false; pollGeneration++; clearTimer(timer); state.connection = 'PAUSED'; notify(); }
    async function submit(requestOptions = {}) {
      if (!canSubmit()) return false;
      submittedRevision = revision; restored = false; recordEvent('submit');
      clearTimer(resultTimer);
      const stamp = ++generation, pollStamp = pollGeneration, id = uuid(), text = state.message;
      let resolve; const completed = new Promise(done => { resolve = done; });
      flight = { id, started: now(), resolve, timer: setTimer(() => cancel(), options.answerTimeoutMs || 90000) };
      const submittedFlight=flight, finishSubmitted=()=>{if(flight===submittedFlight)finish();else resolve(true);};
      state.phase = 'LOADING'; state.error = null; errorScope = null; state.result = null; notify(); clearTimer(timer);
      let inputSent = false;
      try {
        // Refresh the output epoch after a long native composer interaction; never replay input.
        const ready = await connect();
        if (stamp !== generation || pollStamp !== pollGeneration) { finishSubmitted(); return completed; }
        session = { assistId: ready.assistId, epoch: ready.epoch };
        if (!ready.ready) throw Error('display-preparing');
        inputSent = true;
        const view = await post('input', { ...connection(), requestId: id, text, eventOrder: [...events],
          ...(requestOptions.verificationMode==='openai-direct'?{verificationMode:'openai-direct'}:{}) });
        if (stamp !== generation || pollStamp !== pollGeneration) {
          // A polling pause retires presentation, not a confirmed same-bound turn.
          const pendingSameTurn = stamp === generation && flight === submittedFlight &&
            session?.assistId === ready.assistId && session?.epoch === ready.epoch &&
            view.assistId === ready.assistId && view.epoch === ready.epoch && view.requestId === id;
          if (!pendingSameTurn) finishSubmitted();
          return completed;
        }
        if (view.reason === 'DUPLICATE') fail('duplicate', '같은 입력은 한 번만 처리합니다.'); else apply(view);
        schedule(1000);
      } catch (error) {
        if (stamp === generation && pollStamp === pollGeneration) {
          // 입력이 나가기 전 실패만 재제출을 연다 — 전송 후 실패는 중복 전송 방지를 유지한다.
          if (!inputSent) submittedRevision = -1;
          const limited = error.status === 429;
          fail(limited ? 'rate-limited' : 'outcome-unknown', limited ? '요청이 많습니다. 잠시 기다려 주세요.' : '완료 여부를 확인하지 못했습니다. 같은 질문은 다시 보내지 않았습니다.');
          state.connection = 'RECONNECTING'; schedule(1000);
        } else finishSubmitted();
      }
      return completed;
    }
    const TURN_ROUTES = new Set(['poll', 'input', 'transcription', 'bootstrap', 'phone-test']);
    function cancel() { if (!flight) return; generation++; for (const [request, route] of requests) if (TURN_ROUTES.has(route)) request.abort(); fail('outcome-unknown','대기를 끝냈습니다. 같은 질문은 다시 보내지 않았습니다.'); schedule(1000); }
    async function beginVoice({continuation=false,sttPolicy=null,autoVoiceConsent=false}={}) {
      if (flight || voice || voiceStarting || voiceStopping) throw Error('display-busy');
      const policy=sttPolicy?{...sttPolicy,allowedFallbacks:[...(sttPolicy.allowedFallbacks||[])]}:null;
      const mode = { ready: false }; voice = voiceStarting = mode; state.voiceActive = true; restored = false; notify();
      try{
        const previousAssist=session?.assistId;const auto=state.autoVoiceSettings?.modeEnabled;
        const ready = await connect(); if (voice !== mode) throw Error('voice-cancelled');
        if(auto&&(previousAssist&&ready.assistId!==previousAssist||continuation&&ready.autoVoiceRuntime?.state==='DISARMED'))throw Error('auto_voice_reprepare_required');
        if(transcription&&!(options.standalone===true&&ready.role==='STANDALONE')&&(ready.role!=='PHONE'||!ready.linked))throw Error('paired_phone_required');
        session = { assistId: ready.assistId, epoch: ready.epoch }; mode.epoch = ready.epoch; mode.baseline = ready.requestId;
        if (!ready.audioAvailable || !ready.ready) throw Error('audio-unavailable');
        // A lost first request leaves the server OFF; no segment exists to renew.
        mode.bound=connection();
        const requested=mode.bound;
        const view = await post('audio/start', {...requested,continuation:continuation&&ready.audioState!=='OFF',...(policy?{sttPolicy:policy}:{}),...(state.autoVoiceSettings?.modeEnabled?{autoVoiceConsent:!!autoVoiceConsent}:{})});
        if(view.assistId!==mode.bound.assistId||view.epoch<mode.bound.epoch)throw Error('display-contract');
        mode.bound={assistId:view.assistId,epoch:view.epoch,clientId};
        mode.accepted=true;
        if (voice !== mode||session?.assistId!==requested.assistId||
            ![requested.epoch,view.epoch].includes(session?.epoch)) throw Error('voice-cancelled');
        if (!view.ready || !['READY','STREAMING'].includes(view.audioState)) throw Error('audio-not-ready');
        mode.epoch = view.epoch; mode.ready = true; apply(view); schedule(1000);
      }catch(error){
        // Roll back only this attempt. A late failure must never clear its successor.
        if(mode.bound&&(voice===mode||mode.accepted))await post('audio/stop',{...mode.bound,finish:true}).catch(()=>{});
        if(voice===mode){voice=null;state.voiceActive=false;notify();}
        throw error;
      }finally{if(voiceStarting===mode){voiceStarting=null;notify();}}
    }
    function voiceConnection(mode){
      const bound=mode.bound;
      if(!bound||session?.assistId!==bound.assistId||session?.epoch!==bound.epoch)throw Error('audio-stopped');
      return bound;
    }
    async function voiceChunk(sequence, pcm) {
      const mode = voice;if (!mode?.ready) throw Error('audio-not-ready');
      const bound = voiceConnection(mode);
      const view = await post('audio/chunk', { ...bound, epoch: mode.epoch, sequence, pcm,...autoVoicePresentation() });
      if(view.assistId!==bound.assistId)throw Error('display-contract');
      if (voice !== mode || (session?.assistId !== bound.assistId && view.assistId === bound.assistId)) return;
      if (session?.assistId !== view.assistId || view.epoch >= session.epoch) apply(view);
      if (view.epoch !== mode.epoch || !view.ready) throw Error('audio-stopped');
    }
    async function voiceBatch(frames){
      const mode=voice;if(!mode?.ready)throw Error('audio-not-ready');
      if(!Array.isArray(frames)||frames.length<1||frames.length>8||frames.some((f,i)=>
        !Number.isSafeInteger(f?.sequence)||f.sequence<0||f.sequence!==frames[0].sequence+i||typeof f.pcm!=='string'||f.pcm.length>10240))throw Error('invalid_audio_batch');
      const bound=voiceConnection(mode);
      const ack=await post('audio/chunk-batch',{...bound,epoch:mode.epoch,frames,...autoVoicePresentation()});
      if(ack.view.assistId!==bound.assistId)throw Error('display-contract');
      if(voice!==mode)return;if(session?.assistId!==bound.assistId&&ack.view.assistId===bound.assistId)return ack;if(session?.assistId!==ack.view.assistId||ack.view.epoch>=session.epoch)apply(ack.view);
      if(ack.view.epoch!==mode.epoch||!ack.view.ready)throw Error('audio-stopped');
      return ack;
    }
    async function endVoice({finish:drain=false,autoVoiceStop=false}={}) {
      if (!voice) return; const bound = voice.bound; voice = null; voiceStopping = true; state.voiceActive = false;
      const stamp = ++generation, pollStamp = ++pollGeneration; notify();
      if(autoVoiceStop&&state.autoVoiceSettings?.modeEnabled){state.autoVoiceRuntime={state:'DISARMED'};state.hint=null;state.result=null;notify();}
      const ownsConnection=()=>session?.assistId===bound?.assistId&&session?.epoch===bound?.epoch;
      try { if(!bound)return;const view = await post('audio/stop', {...bound,...(drain?{finish:true}:{}),...(autoVoiceStop?{autoVoiceStop:true}:{})}); if (stamp === generation && pollStamp === pollGeneration&&ownsConnection()&&view.assistId===bound.assistId) apply(view); return view; }
      catch (error) {
        if (stamp !== generation || pollStamp !== pollGeneration) throw error;
        // Local cleanup owns one accepted epoch; explicit remote stopAudio refreshes separately.
        if (stamp === generation && pollStamp === pollGeneration) state.connection = 'RECONNECTING'; throw error; }
      finally { voiceStopping = false; notify(); if (stamp === generation && pollStamp === pollGeneration) schedule(1000); }
    }
    async function action(route,extra={}){
      const bound=connection(),stamp=pollGeneration;
      const view=await post(route,{...bound,...extra});
      const current=connection();
      if(stamp===pollGeneration&&current.assistId===bound.assistId&&current.epoch===bound.epoch)apply(view);
      return view;
    }
    async function pairingCode(){return post('link/code',connection());}
    const lensStorageKey='awx.display.lens.'+(options.testChannel||'live');
    let lensFlight=null;
    function storedLensLink({includeExpired=false}={}){
      try{const link=JSON.parse((options.storage||globalThis.localStorage)?.getItem(lensStorageKey)||'null');
        return session?.assistId&&link?.assistId===session.assistId&&/^[a-f0-9]{64}$/.test(link.token||'')&&Number.isFinite(link.expiresAt)&&(includeExpired||link.expiresAt>Date.now())?link:null;
      }catch{return null;}
    }
    function lensLink(){
      if(lensFlight)return lensFlight;
      lensFlight=(async()=>{
        const stamp=pollGeneration,ready=await connect();
        if(stamp!==pollGeneration)throw Error('lens_link_stale');
        apply(ready);
        const bound=connection(),isCurrent=()=>stamp===pollGeneration&&session?.assistId===bound.assistId&&session?.epoch===bound.epoch;
        const saved=storedLensLink({includeExpired:true}),now=Date.now();
        const renew=saved?.sticky===true&&saved.expiresAt<=now+86400000;
        if(saved&&saved.expiresAt>now&&!renew){
          try{await post('lens/text',{token:saved.token});if(!isCurrent())throw Error('lens_link_stale');return saved;}
          catch(error){if(error.status!==403&&error.status!==404)throw error;}
        }
        // Renewal selects the grant by its bound producer owner, never a read token.
        if(!isCurrent())throw Error('lens_link_stale');
        const link=await post('lens/link',bound);
        if(!isCurrent())throw Error('lens_link_stale');
        if(!/^[a-f0-9]{64}$/.test(link.token||'')||!Number.isFinite(link.expiresAt)||link.expiresAt<=Date.now())throw Error('invalid_lens_link');
        try{(options.storage||globalThis.localStorage)?.setItem(lensStorageKey,JSON.stringify({...link,assistId:bound.assistId}));}catch{}
        return link;
      })().finally(()=>{lensFlight=null;});
      return lensFlight;
    }
    async function join(code){
      if(!joinRequest||joinRequest.code!==code)joinRequest={code,requestId:uuid()};
      const result=await post('link/join',{clientId,...joinRequest});
      if(typeof result.confirmation!=='string'||!/^\d{4}$/.test(result.confirmation))throw Error('display-contract');
      pause();session=null;seenVersion=-1;state.role='PHONE';state.linkPending=result.pending;state.confirmation=result.confirmation;start();return result;
    }
    function approve(){return action('link/approve');}
    function unlink(){return action('link/unlink');}
    function hints(enabled){return action('hints',{enabled});}
    function contextReset(){return action('context-reset');}
    function background(text){return action('context',{text});}
    function relaySettings(enabled,segmentSeconds){return action('relay/settings',{enabled,segmentSeconds});}
    /** patch: LensDisplayPrefs fields; restoreDefaults=true resets the owner's settings server-side. */
    async function lensSettings(patch,restoreDefaults){
      const bound=connection(),scope=state.testStatus?.lensSettingsScope;
      try{
        const view=await post('relay/lens-settings',{...bound,...(restoreDefaults===true?{restoreDefaults:true}:{display:patch}),expectedSettingsVersion:state.testStatus?.lensSettingsVersion??null});
        if(session?.assistId!==bound.assistId||session?.epoch!==bound.epoch||state.testStatus?.lensSettingsScope!==scope)throw Error('lens_settings_stale');
        const currentVersion=state.testStatus?.lensSettingsVersion,responseVersion=view.testStatus?.lensSettingsVersion;
        if(Number.isSafeInteger(currentVersion)&&Number.isSafeInteger(responseVersion)&&responseVersion<currentVersion)throw Error('lens_settings_stale');
        apply(view);return view;
      }catch(error){
        // 서버 409(설정 충돌)에는 최신 설정 뷰를 다시 읽어 반영한다 — 낡은 버전으로 재저장하는 루프를 끊고, 원래 오류는 호출자에게 그대로 전달한다.
        if(error?.status===409){try{apply(await connect());}catch{}}
        throw error;
      }
    }
    function relayTest(number=1,fromFold=true){return action('relay/test',{number,fromFold});}
    function applyFocus(value){
      if(value&&state.focus?.serverInstanceId===value.serverInstanceId&&value.stateVersion<state.focus.stateVersion)return;
      state.focus=value;
    }
    async function focusRequest(route,body={},opts){
      if(!session)throw Error('focus_session_stale');
      if(!['settings/read','settings','history','open','input','input/status','snapshot/claim','snapshot/result','close','memory/read','memory/save','memory/delete','memory/search'].includes(route))throw Error('invalid_focus_action');
      const bound=connection(),stamp=pollGeneration;
      let began=null;try{const value=now();if(Number.isFinite(value))began=value;}catch{}
      const view=await post('focus/'+route,{...bound,...body},opts);
      if(opts?.signal?.aborted||opts?.isCurrent?.()===false||stamp!==pollGeneration||session?.assistId!==bound.assistId||session?.epoch!==bound.epoch)throw Error('focus_session_stale');
      // Browser-domain acknowledgement only; HTTP success is not snapshot acceptance.
      if(route==='snapshot/result'&&typeof opts?.onTiming==='function'){
        try{const end=now(),roundTripMs=began!==null&&Number.isFinite(end)&&end>=began&&end-began<=30000?Math.round(end-began):null;
          opts.onTiming({roundTripMs,accepted:typeof view?.accepted==='boolean'?view.accepted:null,duplicate:typeof view?.duplicate==='boolean'?view.duplicate:null});
        }catch{}
      }
      if(['open','input','close'].includes(route)){applyFocus(view);notify();}
      return view;
    }
    async function reconnect({preserveSession=true,activate=false,isCurrent=()=>true}={}){
      pause();const stamp=pollGeneration;if(!preserveSession)session=null;
      try{
        // A manual claim follows an older read-only preparation, then checks intent again.
        if(activate&&connecting)await connecting.catch(()=>{});
        if(stamp!==pollGeneration||!isCurrent())throw Error('display-cancelled');
        const view=await connect(activate);if(stamp===pollGeneration&&isCurrent())apply(view);return view;
      }finally{if(stamp===pollGeneration)start();}
    }
    function acknowledge(version,phase){return post('ack',{...connection(),version,phase});}
    async function stopAudio(){apply(await connect());return action('audio/stop');}
    function clearDraft() { if (flight) cancel(); generation++; restored = false; revision++; submittedRevision = -1; state.message = ''; state.phase = 'IDLE'; state.result = null; state.error = null; errorScope = null; notify(); schedule(0); }
    function dispose() { pause();clearTimer(captionTimer);clearTimer(hintTimer);clearTimer(autoGrantTimer);clearTimer(resultTimer);if (flight) cancel(); for (const request of requests.keys()) request.abort(); }
return { state, setMessage, canSubmit, submit, cancel, clearDraft, recordEvent, start, pause, dispose, beginVoice, voiceChunk, voiceBatch, endVoice,setAutoVoicePresentation,pairingCode,lensLink,storedLensLink,join,approve,unlink,hints,contextReset,background,relaySettings,lensSettings,relayTest,reconnect,acknowledge,stopAudio,focusRequest,captureDiagnostic };
  }
  return { createClient, createCommitter };
});
