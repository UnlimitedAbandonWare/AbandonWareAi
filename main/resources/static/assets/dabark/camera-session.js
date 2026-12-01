(function(root,factory){
  if(typeof module==='object'&&module.exports)module.exports=factory();
  else root.DabarkCamera=factory();
})(typeof globalThis!=='undefined'?globalThis:this,function(){
  'use strict';
  const prompts={
    riding:'자전거 라이딩 중의 짧은 질문입니다. 보이는 풍경·글자·물건의 핵심만 설명하세요. 사진으로 주행 안전을 보장하거나 이동 중 화면 조작을 요구하지 마세요. ',
    interview:'사용자 본인의 면접 연습입니다. 질문에 대한 답변 구성과 명확한 표현을 코칭하세요. 사진이 있으면 관찰 가능한 자세·자료만 참고하고 신원 식별이나 감정·성격 추정은 하지 마세요. ',
    development:'개발 관련 대화입니다. 사진에 보이는 코드·오류·도표와 사용자의 질문을 함께 설명하세요. 보이지 않는 내용과 비밀값은 추측하지 말고, 불명확한 글자는 확인이 필요하다고 말하세요. '
  };
  function scenarioQuestion(mode,text){return (prompts[mode]||'')+String(text||'').trim();}
  const noImage=new Set(['snapshot_unusable','snapshot_failed','snapshot_timeout','camera_unavailable','camera_black_frame','snapshot_unsupported']);
  function createSession(options={}){
    const fetchImpl=options.fetchImpl||globalThis.fetch.bind(globalThis);
    const setTimer=options.setTimer||setTimeout,clearTimer=options.clearTimer||clearTimeout;
    const now=options.now||Date.now,uuid=options.uuid||(()=>globalThis.crypto.randomUUID());
    const visible=options.visible||(()=>!globalThis.document?.hidden);
    const snapshotter=options.snapshotter;
    const source=options.source==='watch'?'watch':'phone',clientId=uuid().replace(/-/g,'');
    const requests=new Set(),seen=new Set(),retired=new Set();
    let session=null,view=null,armed=false,disposed=false,blocked=false,pollTimer=null,turn=null,opening=null,job=null,generation=0;
    let activePoll=null,immediatePoll=false;
    function emit(phase,extra={}){options.onState?.({phase,source,ready:!!view?.ready,linked:view?.linked===true,...extra});}
    function bound(){return {assistId:session?.assistId||null,epoch:session?.epoch||0,clientId};}
    function stopPolling(){clearTimer(pollTimer);pollTimer=null;}
    function focusKey(focus){return focus?focus.serverInstanceId+':'+focus.activationId:'';}
    function cancelCapture(){
      if(!job)return;
      const old=job;old.cancelled=true;old.abort.abort();job=null;snapshotter?.stop?.();
      if(turn&&old.focusKey===turn.server+':'+turn.activation){clearTimer(turn.timer);turn=null;}
      emit('CAPTURE_CANCELLED');
    }
    function invalidate(){
      const oldTurn=turn;turn=null;
      if(oldTurn){
        clearTimer(oldTurn.timer);retired.add(oldTurn.server+':'+oldTurn.activation);
        if(retired.size>32)retired.delete(retired.values().next().value);
      }
      generation++;stopPolling();cancelCapture();opening=null;
      activePoll=null;immediatePoll=false;
      snapshotter?.stop?.();for(const request of requests)request.abort();requests.clear();
    }
    function error(code,status){const e=Error(code);if(status)e.status=status;return e;}
    async function post(route,body={},timeoutMs=6000,signal){
      if(disposed||blocked)throw error('camera_session_closed');
      const controller=new AbortController();requests.add(controller);let timer;
      const abort=()=>controller.abort();if(signal?.aborted)abort();else signal?.addEventListener('abort',abort,{once:true});
      try{
        const work=(async()=>{
          const response=await fetchImpl('/api/assist/display/'+route,{
            method:'POST',credentials:'same-origin',mode:'same-origin',redirect:'error',cache:'no-store',
            referrerPolicy:'no-referrer',signal:controller.signal,
            headers:{'Content-Type':'application/json','X-Display-Client':'1'},
            body:JSON.stringify({...bound(),...body})});
          if(!response.ok){
            if([401,403,429].includes(response.status)){blocked=true;armed=false;invalidate();emit('BLOCKED',{status:response.status});}
            throw error('camera_http',response.status);
          }
          return response.json();
        })();
        return await Promise.race([work,new Promise((_,reject)=>{
          timer=setTimer(()=>{controller.abort();reject(error('camera_transport_timeout'));},Math.max(1,timeoutMs));
        })]);
      }finally{clearTimer(timer);requests.delete(controller);signal?.removeEventListener('abort',abort);}
    }
    function apply(next){
      if(!next||typeof next.assistId!=='string'||!Number.isSafeInteger(next.epoch)||next.epoch<1||typeof next.ready!=='boolean')throw error('camera_contract');
      if(session&&next.assistId===session.assistId&&next.epoch<session.epoch)return;
      if(session&&(session.assistId!==next.assistId||session.epoch!==next.epoch)){
        const hadTurn=!!turn;invalidate();seen.clear();if(hadTurn)emit('SESSION_CHANGED');
      }
      session={assistId:next.assistId,epoch:next.epoch};view=next;
      if(job&&(focusKey(next.focus)!==job.focusKey||next.focus?.active!==true||next.focus?.cameraMode===false
          ||next.ready!==true||next.focusProducer!==true))cancelCapture();
      emit(next.linkPending?'PAIRING':next.ready?'READY':'WAITING',{
        confirmation:/^\d{4}$/.test(next.confirmation||'')?next.confirmation:null});
      const current=turn,focus=next.focus;
      if(current&&focus&&focus.serverInstanceId===current.server&&focus.activationId===current.activation
          &&current.turnId&&focus.turnId===current.turnId&&focus.questionText===current.text){
        if(noImage.has(focus.reason)){
          turn=null;clearTimer(current.timer);options.onFallback?.(current.original);
        }else if(['ANSWER_READY','PRESENTING','WAITING'].includes(focus.phase)&&focus.answerComplete===true
            &&Number.isSafeInteger(focus.answerVersion)&&focus.answerVersion>current.priorVersion
            &&typeof focus.answerText==='string'&&focus.answerText.trim()){
          turn=null;clearTimer(current.timer);options.onAnswer?.(focus.answerText);
        }
      }
      const command=next.focusControl;
      if(armed&&next.ready&&next.focusProducer===true&&next.focus?.active===true&&next.focus?.cameraMode!==false
          &&!retired.has(focusKey(next.focus))&&visible()&&command?.kind==='snapshot')void capture(command);
    }
    function schedule(delay=500){
      stopPolling();if(armed&&!disposed&&!blocked&&options.autoPoll!==false)pollTimer=setTimer(()=>void poll().catch(()=>{}),delay);
    }
    async function poll(){
      if(!armed||disposed||blocked||!session||activePoll)return;
      stopPolling();
      const stamp=generation,owner={};activePoll=owner;
      try{const next=await post('poll');if(stamp!==generation||!armed||disposed)return;apply(next);schedule(immediatePoll?0:500);}
      catch(e){if(stamp===generation&&!disposed){armed=false;stopPolling();emit('ERROR',{code:e.message,status:e.status||0});options.onError?.(e);}}
      finally{if(activePoll===owner){activePoll=null;immediatePoll=false;}}
    }
    function validImage(result){
      return result?.ok===true&&result.mimeType==='image/jpeg'&&typeof result.base64==='string'
        &&result.base64.length>0&&result.base64.length<=204800&&result.base64.length%4===0
        &&/^[A-Za-z0-9+/]+={0,2}$/.test(result.base64);
    }
    async function capture(command){
      const key=session.assistId+':'+session.epoch+':'+command.captureId+':'+source;
      const sources=Array.isArray(command.sources)?command.sources:command.source==='FOLD_REAR'?['phone']:[];
      if(job||seen.has(key)||!sources.includes(source)||!command.requestId||!command.captureId||!(command.expiresInMs>0))return;
      seen.add(key);if(seen.size>64)seen.delete(seen.values().next().value);
      const current={cancelled:false,stamp:generation,focusKey:focusKey(view.focus),abort:new AbortController(),deadline:now()+Math.min(3000,command.expiresInMs)};job=current;
      const stale=()=>disposed||!armed||current.cancelled||current.stamp!==generation||!visible()||focusKey(view?.focus)!==current.focusKey;
      const identity={requestId:command.requestId,captureId:command.captureId,source};
      let timer;
      try{
        const claim=await post('focus/snapshot/claim',identity,Math.max(1,current.deadline-now()),current.abort.signal);
        if(stale()||claim?.claimed!==true||claim?.granted!==true)return;
        if(options.canCapture?.()===false){
          await post('focus/snapshot/result',{...identity,error:'camera_busy'},6000,current.abort.signal);emit('SOURCE_UNAVAILABLE',{code:'camera_busy'});return;
        }
        emit('CAPTURING');
        const remaining=current.deadline-now();let result;
        if(remaining<=0)result={ok:false,error:'camera_request_timeout'};
        else result=await Promise.race([
          snapshotter?.captureOnce({facingMode:'environment',cameraProfile:source==='watch'?'single-any':'rear-strict',
            maxLongEdge:768,quality:0.7,maxBytes:150*1024,timeoutMs:remaining})||Promise.resolve({ok:false,error:'snapshot_unsupported'}),
          new Promise(resolve=>{timer=setTimer(()=>{if(job===current&&!current.cancelled)snapshotter?.stop?.();resolve({ok:false,error:'camera_request_timeout'});},remaining);})
        ]);
        clearTimer(timer);if(stale())return;
        const good=validImage(result)&&now()<current.deadline;
        const code=/^[a-z][a-z0-9_]{0,39}$/.test(result?.error||'')?result.error:'snapshot_failed';
        const payload=good?{...identity,imageBase64:result.base64,imageMediaType:result.mimeType}:{...identity,error:now()>=current.deadline?'snapshot_timeout':code};
        const receipt=await post('focus/snapshot/result',payload,6000,current.abort.signal);
        if(stale())return;
        if(receipt?.accepted!==true)throw error('snapshot_not_accepted');
        emit(good?'CAPTURED':'SOURCE_UNAVAILABLE',{code:good?null:payload.error});
      }catch(e){if(!stale()){emit('ERROR',{code:e.message,status:e.status||0});options.onError?.(e);}}
      finally{clearTimer(timer);if(job===current)job=null;}
    }
    async function connect(){
      if(disposed||blocked)throw error('camera_session_closed');
      if(turn){retired.add(turn.server+':'+turn.activation);clearTimer(turn.timer);turn=null;}
      invalidate();session=view=null;seen.clear();armed=true;const stamp=generation;
      try{
        const next=await post('phone-test',{activate:true});if(stamp!==generation||disposed)throw error('camera_cancelled');apply(next);
        if(next.ready!==true||next.focusProducer!==true)throw error('camera_not_ready');
        const row=await post('focus/settings/read');
        if(stamp!==generation||disposed)throw error('camera_cancelled');
        if(!Number.isSafeInteger(row?.settingsVersion)||!row.settings)throw error('camera_settings_contract');
        await post('focus/settings',{settingsVersion:row.settingsVersion,settings:{...row.settings,enabled:true,
          snapshot:{...row.settings.snapshot,enabled:true,source:'DUAL',cameraAllowed:true}}});
        if(stamp!==generation||disposed)throw error('camera_cancelled');schedule();return true;
      }catch(e){armed=false;stopPolling();throw e;}
    }
    async function pair(){
      if(!armed||!session)throw error('camera_not_ready');
      const code=await post('link/code');
      if(!/^\d{6}$/.test(code?.code||'')||!Number.isFinite(code.validForMs)||code.validForMs<=0)throw error('camera_pair_contract');
      return code;
    }
    async function join(code){
      if(disposed||blocked||!/^\d{6}$/.test(code))throw error('camera_pair_code');
      invalidate();armed=true;const stamp=generation;
      try{
        const result=await post('link/join',{code,requestId:uuid()});
        if(stamp!==generation||disposed)throw error('camera_cancelled');
        if(!/^\d{4}$/.test(result?.confirmation||''))throw error('camera_pair_contract');
        emit('PAIRING',{confirmation:result.confirmation});
        session=null;view=null;
        const next=await post('transcription');
        if(stamp!==generation||disposed)throw error('camera_cancelled');apply(next);schedule();return result;
      }catch(e){armed=false;stopPolling();throw e;}
    }
    async function approve(){const next=await post('link/approve');apply(next);return next;}
    async function ask(text,mode='general'){
      if(!armed||blocked||!view?.ready||!view.focusProducer||turn||opening||job)throw error('camera_not_ready');
      const question=scenarioQuestion(mode,text);if(!String(text).trim()||question.length>2000)throw error('camera_question_length');
      const stamp=generation,reservation={};opening=reservation;
      let opened;
      try{opened=await post('focus/open',{renderTarget:'fold',kind:'CAMERA',requestId:uuid()});}
      finally{if(opening===reservation)opening=null;}
      if(stamp!==generation||disposed)throw error('camera_cancelled');
      if(!opened?.serverInstanceId||!opened.activationId)throw error('camera_focus_contract');
      retired.delete(focusKey(opened));
      const current={original:text,text:question,server:opened.serverInstanceId,activation:opened.activationId,
        priorVersion:Number.isSafeInteger(opened.answerVersion)?opened.answerVersion:0};turn=current;
      current.timer=setTimer(()=>{
        if(turn!==current)return;turn=null;retired.add(focusKey(opened));cancelCapture();emit('OUTCOME_UNKNOWN');options.onError?.(error('camera_answer_timeout'));
      },45000);
      try{
        const accepted=await post('focus/input',{requestId:uuid(),text:question});
        if(turn!==current||stamp!==generation||disposed)throw error('camera_cancelled');
        if(typeof accepted?.turnId!=='string'||!accepted.turnId)throw error('camera_input_unconfirmed');
        current.turnId=accepted.turnId;
        if(activePoll)immediatePoll=true;else schedule(0);
      }
      catch(e){if(turn===current){turn=null;clearTimer(current.timer);}throw e;}
    }
    function cancel(){
      const hadTurn=!!turn||!!opening;
      if(turn){retired.add(turn.server+':'+turn.activation);clearTimer(turn.timer);}
      turn=null;retired.add(focusKey(view?.focus));
      if(retired.size>32)retired.delete(retired.values().next().value);invalidate();
      if(hadTurn&&session&&!disposed&&!blocked)void post('focus/close').catch(()=>{});
      emit('CANCELLED');schedule();
    }
    function dispose(){if(disposed)return;if(turn)clearTimer(turn.timer);turn=null;armed=false;disposed=true;invalidate();session=view=null;seen.clear();}
    return {connect,join,pair,approve,ask,poll,cancel,dispose,get busy(){return !!turn||!!opening||!!job;}};
  }
  return {createSession,scenarioQuestion};
});
