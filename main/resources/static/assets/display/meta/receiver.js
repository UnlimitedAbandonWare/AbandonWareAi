(function(root,factory){if(typeof module==='object'&&module.exports)module.exports=factory();else{root.DisplayReceiver=factory();try{root.DisplayReceiver.current=root.DisplayReceiver.mount();}catch(error){if(root.AwxDisplayBoot)root.AwxDisplayBoot.fail('initialization');}}})(typeof globalThis!=='undefined'?globalThis:this,function(){
  'use strict';
  function createClientId(host){
    if(host.AwxDisplayBoot)return host.AwxDisplayBoot.createId();
    if(host.crypto&&typeof host.crypto.randomUUID==='function')return host.crypto.randomUUID().replace(/-/g,'');
    if(host.crypto&&typeof host.crypto.getRandomValues==='function'){const bytes=new Uint8Array(16);host.crypto.getRandomValues(bytes);return Array.from(bytes,n=>n.toString(16).padStart(2,'0')).join('');}
    return Array.from({length:32},()=>Math.floor(Math.random()*16).toString(16)).join('');
  }
  // Developer-tunable lens presentation values. The server validates requests and
  // echoes the applied values; client clamps are a transport guard, not policy.
  const DISPLAY_DEFAULTS={transcriptFontPx:26,hintFontPx:26,transcriptMaxLines:4,hintPageLines:11,transcriptTtlMs:20000,hintTtlMs:20000,autoPageMs:5000,hintTargetChars:1000};
  const LENS_HINT_CHARS_MAX=1180,LENS_PAGES_CHARS_MAX=128*120,LENS_CONVERSATION_CHARS_MAX=1400; // hintPages 계약 상한(128쪽×120자) — 단편 힌트 상한과 별개. conversation 상한은 서버 shortLensText의 절대 클램프(1400) — lens-conversation-chars knob 상향 시에도 계약이 유지된다.
  function normDisplay(raw){
    const d=raw&&typeof raw==='object'?raw:{};
    const clamp=(v,lo,hi,f)=>Number.isFinite(v)?Math.min(hi,Math.max(lo,Math.round(v))):f;
    return {transcriptFontPx:clamp(d.transcriptFontPx,20,36,DISPLAY_DEFAULTS.transcriptFontPx),
      hintFontPx:clamp(d.hintFontPx,20,36,DISPLAY_DEFAULTS.hintFontPx),
      transcriptMaxLines:clamp(d.transcriptMaxLines,3,8,DISPLAY_DEFAULTS.transcriptMaxLines),
      hintPageLines:clamp(d.hintPageLines,4,13,DISPLAY_DEFAULTS.hintPageLines),
      transcriptTtlMs:clamp(d.transcriptTtlMs,1000,100000,DISPLAY_DEFAULTS.transcriptTtlMs),
      hintTtlMs:clamp(d.hintTtlMs,1000,100000,DISPLAY_DEFAULTS.hintTtlMs),
      autoPageMs:d.autoPageMs===0?0:clamp(d.autoPageMs,1000,100000,DISPLAY_DEFAULTS.autoPageMs),
      hintTargetChars:clamp(d.hintTargetChars,240,1100,DISPLAY_DEFAULTS.hintTargetChars),
      ...(d.autoVoiceTrigger?{autoVoiceTrigger:{modeEnabled:d.autoVoiceTrigger.modeEnabled===true,hintsEnabled:d.autoVoiceTrigger.hintsEnabled===true,
        hintLines:clamp(d.autoVoiceTrigger.hintLines,3,9,3),hintChars:clamp(d.autoVoiceTrigger.hintChars,200,500,200),language:d.autoVoiceTrigger.language==='en'?'en':'ko'}}:{})};
  }
  /** Candidate measurements are hidden; the caller commits only the returned complete text. */
  function fitAtomicHint(el,text,lines,chars,language='ko'){
    const clean=String(text||'').normalize('NFC').replace(/\r\n?/g,'\n').split('\n').map(s=>s.trimEnd()).join('\n').trim();
    const probe=el.cloneNode(false),doc=el.ownerDocument,computed=doc.defaultView.getComputedStyle(el);
    probe.removeAttribute?.('id');probe.hidden=false;
    const parentStyle=doc.defaultView.getComputedStyle(el.parentNode),width=el.clientWidth||el.parentNode.clientWidth-(parseFloat(parentStyle.paddingLeft)||0)-(parseFloat(parentStyle.paddingRight)||0);
    Object.assign(probe.style,{position:'absolute',visibility:'hidden',pointerEvents:'none',width:width+'px',height:'auto',maxHeight:'none',overflow:'visible',
      fontFamily:computed.fontFamily,fontSize:computed.fontSize,fontWeight:computed.fontWeight,lineHeight:computed.lineHeight,letterSpacing:computed.letterSpacing,
      whiteSpace:'normal',overflowWrap:'anywhere',padding:computed.padding,boxSizing:computed.boxSizing});
    el.parentNode.appendChild(probe);
    const lineHeight=parseFloat(computed.lineHeight)||parseFloat(computed.fontSize)*1.25;
    const segments=typeof Intl.Segmenter==='function'?[...new Intl.Segmenter(undefined,{granularity:'sentence'}).segment(clean)].map(x=>x.segment.trim()):clean.match(/[^.!?。！？]+[.!?。！？]+(?:\s|$)/g)||[];
    let accepted='';
    try{for(const sentence of segments){const next=(accepted?accepted+' ':'')+sentence;
      if(Array.from(next).length>chars)break;probe.textContent=next;
      if(probe.scrollHeight>Math.min(lines*lineHeight,el.clientHeight||Infinity)+0.5)break;accepted=next;
    }
      if(!accepted&&clean){const notice=language==='en'?'Hint is too long.':'힌트가 너무 길어요.';
        if(Array.from(notice).length<=chars){probe.textContent=notice;if(probe.scrollHeight<=Math.min(lines*lineHeight,el.clientHeight||Infinity)+0.5)accepted=notice;}
      }
    }finally{probe.remove();}
    return accepted;
  }
  function createReceiver(options={}){
    const host=options.host||(typeof globalThis!=='undefined'?globalThis:window);
    const fetchImpl=options.fetchImpl||(typeof host.fetch==='function'?host.fetch.bind(host):null),setTimer=options.setTimer||setTimeout,clearTimer=options.clearTimer||clearTimeout;
    const clientId=options.clientId||createClientId(host),headers={'Content-Type':'application/json','X-Display-Client':'1'};
    const diagnostic=(event,data)=>{try{options.diagnostic?.(event,data);}catch{}};
    if(host.AwxDisplayBoot)headers['X-Display-Runtime']=host.AwxDisplayBoot.id;
    if(options.channel)headers['X-Display-Test-Channel']=options.channel;
    const state={connection:'CONNECTING',caption:'',hint:'',eventId:0,serverId:'',generation:0,reconnects:0,enabled:true,producerConnected:false,pending:false,errorCode:'',display:{...DISPLAY_DEFAULTS}};
    let active=false,timer,expiry,hintExpiry,autoExpiry,shownHintKey='',retry=1000,inflight=false,disposed=false;
    const retiredHintKeys=new Set();
    const notify=()=>options.onChange?.(state);
    async function post(route,body){
      const url='/api/assist/display/relay/'+route,payload=JSON.stringify({clientId,...body});
      if((!fetchImpl||typeof host.AbortController!=='function')&&typeof host.XMLHttpRequest==='function'){
        return new Promise((resolve,reject)=>{const xhr=new host.XMLHttpRequest();xhr.open('POST',url,true);xhr.timeout=4000;
          Object.entries(headers).forEach(([key,value])=>xhr.setRequestHeader(key,value));
          xhr.onload=()=>{if(xhr.status<200||xhr.status>=300){reject(Error('http_'+xhr.status));return;}try{resolve(JSON.parse(xhr.responseText));}catch{reject(Error('contract'));}};
          xhr.onerror=()=>reject(Error('network'));xhr.ontimeout=()=>reject(Error('timeout'));xhr.send(payload);
        });
      }
      if(!fetchImpl||typeof host.AbortController!=='function')throw Error('unsupported');
      const controller=new host.AbortController(),timeout=setTimer(()=>controller.abort(),4000);
      try{const response=await fetchImpl(url,{method:'POST',credentials:'same-origin',headers,body:payload,signal:controller.signal});if(!response.ok)throw Error('http_'+response.status);return await response.json();}finally{clearTimer(timeout);}
    }
    function apply(v){
      if(!v||typeof v.serverId!=='string'||!Number.isSafeInteger(v.eventId)||v.eventId<1||!Number.isSafeInteger(v.generation)||!Number.isFinite(v.sentAt)||typeof v.enabled!=='boolean'||v.processing!=null&&typeof v.processing!=='boolean')throw Error('display_contract');
      for(const [value,max] of [[v.caption,v.caption?.rolling===true?16385:2048],[v.hint,LENS_HINT_CHARS_MAX]])if(value!=null&&(typeof value.text!=='string'||Array.from(value.text).length>max||!Number.isFinite(value.expiresAt)))throw Error('display_contract');
      if(state.serverId===v.serverId&&(v.generation<state.generation||v.eventId<state.eventId))return;
      if(v.display!=null){const next=normDisplay(v.display);if(JSON.stringify(next)!==JSON.stringify(state.display)){state.display=next;diagnostic('display_applied',{...next});}}
      if(state.serverId!==v.serverId||state.generation!==v.generation||!v.enabled){clearTimer(hintExpiry);state.hint='';shownHintKey='';retiredHintKeys.clear();}
      state.serverId=v.serverId;state.eventId=v.eventId;state.generation=v.generation;state.enabled=v.enabled;state.producerConnected=v.producerConnected===true;state.pending=v.processing===true;
      state.caption=v.enabled&&v.caption?.expiresAt>v.sentAt?v.caption.text:'';
      state.focus=v.enabled&&v.producerConnected?v.focus||null:null;
      if(state.display.autoVoiceTrigger?.modeEnabled){
        const grant=v.autoVoiceTrigger||{},remaining=Math.min(grant.activationValidUntil||0,grant.hintDisplayValidUntil||0)-v.sentAt;
        state.autoVoiceTrigger=grant;
        const withdraw=(publish=true)=>{if(shownHintKey)retiredHintKeys.add(shownHintKey);clearTimer(hintExpiry);state.hint='';if(publish)notify();};
        clearTimer(autoExpiry);if(grant.state!=='ACTIVE'||!state.display.autoVoiceTrigger.hintsEnabled||remaining<=0||!v.hint)withdraw(false);else autoExpiry=setTimer(withdraw,Math.min(5000,remaining));
        if(grant.state!=='ACTIVE'||remaining<=0||!state.display.autoVoiceTrigger.hintsEnabled)v={...v,hint:null};
      }
      if(v.enabled&&v.hint?.expiresAt>v.sentAt){const key=v.hint.requestId||String(v.hint.expiresAt);if(!retiredHintKeys.has(key)&&key!==shownHintKey){if(shownHintKey)retiredHintKeys.add(shownHintKey);shownHintKey=key;clearTimer(hintExpiry);state.hint=v.hint.text;hintExpiry=setTimer(()=>{state.hint='';notify();},Math.min(state.display.hintTtlMs,Math.max(0,v.hint.expiresAt-v.sentAt)));}}
      state.connection='CONNECTED';state.errorCode='';clearTimer(expiry);
      if(state.caption&&!v.caption.rolling)expiry=setTimer(()=>{state.caption='';notify();},Math.min(state.display.transcriptTtlMs,v.caption.expiresAt-v.sentAt));notify();
    }
    async function poll(){if(inflight||disposed)return;inflight=true;try{const v=await post('poll',options.preview===true?{preview:true}:{});if(disposed)return;diagnostic('response_received',{sequence:v?.eventId});apply(v);retry=1000;}catch(error){if(disposed)return;state.connection='RECONNECTING';state.errorCode=/^http_[1-5][0-9][0-9]$/.test(error?.message)?error.message:error?.message==='display_contract'||error?.message==='contract'?'contract':error?.message==='unsupported'?'unsupported':error?.name==='AbortError'||error?.message==='timeout'?'timeout':'network';state.reconnects++;notify();diagnostic('transport_error',{code:state.errorCode});retry=Math.min(30000,retry*2);}finally{inflight=false;if(active)timer=setTimer(poll,retry);}}
    async function acknowledge(eventId){if(eventId!==state.eventId||eventId<1)return;try{await post('ack',{eventId});}catch{}}
    function start(){if(active||disposed)return;active=true;void poll();}
    function pause(){active=false;clearTimer(timer);}
    function dispose(){disposed=true;pause();clearTimer(expiry);clearTimer(hintExpiry);clearTimer(autoExpiry);}
    return {state,poll,start,pause,dispose,acknowledge};
  }
  // A #view capability reads text only. It never registers with the relay or ACKs.
  function createLensReceiver(options={}){
    const host=options.host||(typeof globalThis!=='undefined'?globalThis:window);
    const fetchImpl=options.fetchImpl||(typeof host.fetch==='function'?host.fetch.bind(host):null);
    const setTimer=options.setTimer||setTimeout,clearTimer=options.clearTimer||clearTimeout;
    const valid=/^[a-f0-9]{64}$/.test(options.token||'');
    const state={connection:valid?'CONNECTING':'DISCONNECTED',conversation:'',conversationExpiresAt:0,hint:'',hintId:'',hintFirstShownAt:0,hintExpiresAt:0,errorCode:valid?'':options.token?'lens_link_invalid':'lens_link_missing',action:valid?'':'reconnect_from_phone',display:{...DISPLAY_DEFAULTS},focus:null,pending:false};
    let active=false,disposed=false,terminal=!valid,inflight=false,pollGeneration=0,timer,hintTimer,captionTimer,autoLeaseTimer,cancelRequest,retry=1000,retryNotBefore=0,lastHintKey='',captionKey='',captionShownAt=0;
    const retiredHintKeys=new Set();
    let hintServerCap=Infinity;
    const nowFn=typeof options.now==='function'?options.now:()=>Date.now();
    const notify=()=>options.onChange?.(state);
    const diagnostic=(event,data)=>{try{options.diagnostic?.(event,data);}catch{}};
    function httpError(status,retryAfter){
      let retryAfterMs=0;
      if((status===429||status===503)&&typeof retryAfter==='string'){
        const value=retryAfter.replace(/^[ \t]+|[ \t]+$/g,''),now=nowFn();let delay=NaN;
        if(value&&!/[^0-9]/.test(value))delay=Number(value)*1000;
        else {
          // HTTP-date accepts IMF-fixdate and the two obsolete wire formats,
          // never the implementation-specific signed/ISO forms of Date.parse.
          let parts=/^([A-Z][a-z]{2}), ([0-9]{2}) ([A-Z][a-z]{2}) ([0-9]{4}) ([0-9]{2}):([0-9]{2}):([0-9]{2}) GMT$/.exec(value)
            ||/^(Sunday|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday), ([0-9]{2})-([A-Z][a-z]{2})-([0-9]{2}) ([0-9]{2}):([0-9]{2}):([0-9]{2}) GMT$/.exec(value);
          if(!parts){const old=/^([A-Z][a-z]{2}) ([A-Z][a-z]{2}) ([0-9]{2}| [0-9]) ([0-9]{2}):([0-9]{2}):([0-9]{2}) ([0-9]{4})$/.exec(value);if(old)parts=[old[0],old[1],old[3],old[2],old[7],old[4],old[5],old[6]];}
          if(parts&&parts[0]===value){
            const weekday=['Sun','Mon','Tue','Wed','Thu','Fri','Sat'].indexOf(parts[1].slice(0,3)),day=Number(parts[2]),month=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'].indexOf(parts[3]),hour=Number(parts[5]),minute=Number(parts[6]),second=Number(parts[7]);
            let year=Number(parts[4]);const shortYear=parts[4].length===2;
            if(shortYear)year+=Math.floor((new Date(now).getUTCFullYear()+50)/100)*100;
            const date=new Date(0);date.setUTCFullYear(year,month,day);date.setUTCHours(hour,minute,Math.min(second,59),0);
            if(shortYear){const future=new Date(now);future.setUTCFullYear(future.getUTCFullYear()+50);if(date.getTime()+(second===60?1000:0)>future.getTime()){year-=100;date.setUTCFullYear(year);}}
            if(weekday>=0&&date.getUTCDay()===weekday&&date.getUTCFullYear()===year&&date.getUTCMonth()===month&&date.getUTCDate()===day&&date.getUTCHours()===hour&&date.getUTCMinutes()===minute&&second<=60&&(second<60||hour===23&&minute===59))delay=date.getTime()+(second===60?1000:0)-now;
          }
        }
        if(Number.isFinite(delay)&&delay>0)retryAfterMs=delay;
      }
      return Object.assign(Error('http'),{status,retryAfterMs});
    }
    async function read(){
      const url='/api/assist/display/lens/text',body=JSON.stringify(options.preview===true?{token:options.token,preview:true}:{token:options.token});
      const headers={'Content-Type':'application/json','X-Display-Client':'1'};
      let controller,xhr,timeout,rejectCancelled;
      const cancelled=new Promise((_,reject)=>{rejectCancelled=reject;});
      const cancel=()=>{controller?.abort();xhr?.abort();rejectCancelled(Error('cancelled'));};cancelRequest=cancel;
      const work=(async()=>{
        if(fetchImpl&&typeof host.AbortController==='function'){
          controller=new host.AbortController();
          const response=await fetchImpl(url,{method:'POST',credentials:'same-origin',cache:'no-store',headers,body,signal:controller.signal});
          if(!response.ok)throw httpError(response.status,response.headers?.get?.('Retry-After'));
          return response.json();
        }
        if(typeof host.XMLHttpRequest!=='function')throw Error('unsupported');
        return new Promise((resolve,reject)=>{
          xhr=new host.XMLHttpRequest();xhr.open('POST',url,true);xhr.timeout=4000;
          Object.entries(headers).forEach(([key,value])=>xhr.setRequestHeader(key,value));
          xhr.onload=()=>{if(xhr.status<200||xhr.status>=300){reject(httpError(xhr.status,xhr.getResponseHeader?.('Retry-After')));return;}try{resolve(JSON.parse(xhr.responseText));}catch{reject(Error('contract'));}};
          xhr.onerror=()=>reject(Error('network'));xhr.ontimeout=()=>reject(Error('timeout'));xhr.send(body);
        });
      })();
      try{return await Promise.race([work,cancelled,new Promise((_,reject)=>{timeout=setTimer(()=>{controller?.abort();xhr?.abort();reject(Error('timeout'));},4000);})]);}
      finally{clearTimer(timeout);if(cancelRequest===cancel)cancelRequest=null;}
    }
    // A hint owns its TTL from first show (default 20s, configurable); the
    // server expiry stays the authoritative ceiling so a configured TTL never
    // outlives the delivered card. New utterances never extend a live hint and
    // never revive a retired hintId — expired or replaced hints stay hidden.
    function hintKeyOf(value){const id=typeof value.hintId==='string'?value.hintId:'';return id?'id:'+id:'text:'+value.hint;}
    function retireHint(key){if(key){retiredHintKeys.add(key);if(retiredHintKeys.size>32)retiredHintKeys.delete(retiredHintKeys.values().next().value);}}
    function expireHint(){if(nowFn()>=state.hintExpiresAt){const held=state.hintExpiresAt-state.hintFirstShownAt;retireHint(lastHintKey);lastHintKey='';state.hint='';state.hintId='';state.hintExpiresAt=0;hintServerCap=Infinity;diagnostic('hint_expired',{heldMs:held,ttlMs:state.display.hintTtlMs,at:nowFn()});notify();}}
    function applyHint(value){
      const text=typeof value.hint==='string'?value.hint:'';
      // 서버가 카드를 거둘 때(hint:'' + hintId:null + hintExpiresAt:0) 표시 중 힌트도
      // 즉시 내리고 TTL 타이머를 취소 — 빈 큐는 onChange가 페이지·전사 예산을 복구한다.
      if(!text.trim()){if(state.hint||lastHintKey){lastHintKey='';state.hint='';state.hintId='';state.hintFirstShownAt=0;state.hintExpiresAt=0;hintServerCap=Infinity;clearTimer(hintTimer);diagnostic('hint_withdrawn',{at:nowFn()});}return;}
      const key=hintKeyOf(value),now=nowFn(),serverCap=value.hintExpiresAt>0?value.hintExpiresAt:Infinity;
      if(key===lastHintKey){
        // 같은 카드 재수신: 첫 표시 앵커·TTL 유지, 더 짧은 서버 마감만 즉시 적용 —
        // 이미 지난 서버 마감은 카드를 지금 내린다. 더 늦은 마감은 TTL을 늘리지 않는다.
        const cap=Math.min(hintServerCap,serverCap);
        if(cap<state.hintExpiresAt){
          hintServerCap=cap;state.hintExpiresAt=Math.min(state.hintFirstShownAt+state.display.hintTtlMs,cap);
          clearTimer(hintTimer);if(state.hintExpiresAt<=now){expireHint();return;}
          hintTimer=setTimer(expireHint,Math.max(1,state.hintExpiresAt-now));
        }
        if(!state.display.autoVoiceTrigger?.modeEnabled&&state.hintExpiresAt>now)state.hint=text;
        return;
      }
      if(serverCap<=now)return;
      if(retiredHintKeys.has(key)){diagnostic('hint_suppressed',{});return;}
      retireHint(lastHintKey);lastHintKey=key;
      state.hint=text;state.hintId=typeof value.hintId==='string'?value.hintId:'';
      state.hintFirstShownAt=now;
      hintServerCap=serverCap;state.hintExpiresAt=Math.min(now+state.display.hintTtlMs,hintServerCap);
      clearTimer(hintTimer);hintTimer=setTimer(expireHint,Math.max(1,state.hintExpiresAt-now));diagnostic('hint_shown',{chars:Array.from(text).length,ttlMs:state.hintExpiresAt-now,at:now});
    }
    // 표시된 전사는 화자가 쉬어도 자동으로 숨기지 않고 유지한다 — 다음 다른 발화만
    // 교체한다. 동일 캡션 재폴링은 hold를 연장하지 않고, 만료 도래는 지움 없이 진단만 남긴다.
    function expireConversation(){if(nowFn()>=state.conversationExpiresAt){const held=state.conversationExpiresAt-captionShownAt;diagnostic('transcript_hold_elapsed',{heldMs:held,ttlMs:state.display.transcriptTtlMs,at:nowFn()});}}
    function applyConversation(value){
      const text=typeof value.conversation==='string'?value.conversation:'';if(!text.trim())return;
      const cap=Number.isFinite(value.conversationExpiresAt)&&value.conversationExpiresAt>0?value.conversationExpiresAt:Infinity;
      const key='text:'+text+'@'+(cap===Infinity?'open':cap),now=nowFn();
      if(cap<=now)return;
      if(key===captionKey)return;
      captionKey=key;captionShownAt=now;state.conversation=text;
      state.conversationExpiresAt=Math.min(now+state.display.transcriptTtlMs,cap);
      clearTimer(captionTimer);captionTimer=setTimer(expireConversation,Math.max(1,state.conversationExpiresAt-now));
      diagnostic('transcript_shown',{chars:Array.from(text).length,ttlMs:state.conversationExpiresAt-now,at:now});
    }
    async function poll(){
      if(inflight||disposed||terminal)return;
      const remaining=retryNotBefore-nowFn();
      if(remaining>0){if(active){clearTimer(timer);timer=setTimer(poll,Math.min(2147483647,remaining));}return;}
      inflight=true;
      const stamp=pollGeneration;
      try{
        const value=await read();if(disposed||stamp!==pollGeneration)return;
        if(!value||typeof value.conversation!=='string'||typeof value.hint!=='string'||value.hintId!=null&&typeof value.hintId!=='string'||value.hintExpiresAt!=null&&!Number.isFinite(value.hintExpiresAt)||value.conversationExpiresAt!=null&&!Number.isFinite(value.conversationExpiresAt)||value.display!=null&&typeof value.display!=='object'||value.focus!=null&&typeof value.focus!=='object'||value.processing!=null&&typeof value.processing!=='boolean'||value.hintPages!=null&&(!Array.isArray(value.hintPages)||value.hintPages.length>128||value.hintPages.some(page=>typeof page!=='string'||Array.from(page).length>120))||Array.from(value.conversation).length>LENS_CONVERSATION_CHARS_MAX||Array.from(value.hint).length>LENS_HINT_CHARS_MAX)throw Error('contract');
        if(Array.isArray(value.hintPages)&&value.hintPages.length){value.hint=value.hintPages.join('');if(Array.from(value.hint).length>LENS_PAGES_CHARS_MAX)throw Error('contract');}
        if(value.display){const next=normDisplay(value.display);if(JSON.stringify(next)!==JSON.stringify(state.display)){state.display=next;diagnostic('display_applied',{...next,at:nowFn()});}}
        applyConversation(value);
        state.pending=value.processing===true;
        const auto=state.display.autoVoiceTrigger;
        if(auto?.modeEnabled){
          const grant=value.autoVoiceTrigger||{},until=Math.min(grant.activationValidUntil||0,grant.hintDisplayValidUntil||0);
          clearTimer(autoLeaseTimer);
          const withdraw=(publish=true)=>{retireHint(lastHintKey);lastHintKey='';state.hint='';state.hintId='';clearTimer(hintTimer);if(publish)notify();};
          if(!auto.hintsEnabled||grant.state!=='ACTIVE'||until<=nowFn()||!value.hint.trim())withdraw(false);
          else {applyHint(value);autoLeaseTimer=setTimer(withdraw,Math.max(1,until-nowFn()));}
          state.autoVoiceTrigger=grant;
        }else applyHint(value);
        state.focus=value.focus||null;
        // Record only an actually accepted Conversate hint from this poll, never a retained Focus-era card.
        if(!state.focus?.active&&!state.focus?.luna?.active&&value.hint.trim()&&state.hint===value.hint&&lastHintKey===hintKeyOf(value)&&state.hintExpiresAt>nowFn())options.onHint?.({id:state.hintId,text:state.hint});
        state.connection='CONNECTED';state.errorCode='';state.action='';retry=1000;retryNotBefore=0;notify();
      }catch(error){
        if(disposed||stamp!==pollGeneration||error.message==='cancelled')return;
        terminal=error.status===403||error.status===404;
        state.pending=false;
        state.connection=terminal?'DISCONNECTED':'RECONNECTING';
        state.errorCode=error.status===404?'lens_link_expired':error.status===403?'lens_link_denied':error.message==='contract'||error instanceof SyntaxError?'contract':error.message==='unsupported'?'unsupported':error.message==='timeout'||error.name==='AbortError'?'timeout':error.status?'http_'+error.status:'network';
        state.action=terminal?'reconnect_from_phone':'retrying';
        // 종료 링크(403/404)는 유지 전사·힌트·포커스를 지워 종료 안내만 남긴다 — 재연결·타임아웃은 그대로 유지.
        if(terminal){active=false;state.conversation='';state.conversationExpiresAt=0;state.hint='';state.hintId='';state.hintFirstShownAt=0;state.hintExpiresAt=0;state.focus=null;captionKey='';captionShownAt=0;lastHintKey='';hintServerCap=Infinity;clearTimer(captionTimer);clearTimer(hintTimer);clearTimer(autoLeaseTimer);}else{retry=Math.min(30000,retry*2);retryNotBefore=nowFn()+(error.retryAfterMs||0);}notify();
      }finally{if(stamp===pollGeneration){inflight=false;if(active&&!disposed&&!terminal)timer=setTimer(poll,Math.min(2147483647,Math.max(retry,retryNotBefore-nowFn())));}}
    }
    function start(){if(active||disposed||terminal)return;active=true;void poll();}
    function pause(){active=false;pollGeneration++;clearTimer(timer);const cancel=cancelRequest;cancelRequest=null;inflight=false;cancel?.();}
    function dispose(){disposed=true;pause();clearTimer(hintTimer);clearTimer(captionTimer);clearTimer(autoLeaseTimer);}
    // 손짓 선택 1건을 기존 렌즈 읽기와 같은 토큰 경로로 서버에 전달한다 — 새 소켓·BT 없음.
    async function gesture(pick){
      if(disposed||terminal||!fetchImpl)return null;
      const controller=typeof host.AbortController==='function'?new host.AbortController():null;
      const timeout=setTimer(()=>controller?.abort(),4000);
      try{
        const response=await fetchImpl('/api/assist/display/lens/gesture',{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-Display-Client':'1'},body:JSON.stringify({token:options.token,pick}),signal:controller?.signal});
        const value=await response.json().catch(()=>null);
        if(!response.ok)throw Object.assign(Error('http'),{status:response.status});
        return value;
      }catch(error){diagnostic('gesture_send_failed',{status:error?.status||0,code:error?.name==='AbortError'?'timeout':error?.message||'network'});return null;}
      finally{clearTimer(timeout);}
    }
    return {state,poll,start,pause,dispose,gesture};
  }
  // Lens line budget (FIELD_TESTED): the cue card and the transcript share
  // ~13 measured rendered lines of the 600px stage. The transcript keeps its
  // newest complete units inside whatever band the current cue page leaves.
  const LENS_LINE_BUDGET=13,MIN_CAPTION_LINES=3;
  function hintLineBudget(display,height=582,statusHeight=21,padding=28,gap=10){
    const requested=display.autoVoiceTrigger?.modeEnabled?display.autoVoiceTrigger.hintLines:display.hintPageLines;
    const available=height-padding-statusHeight-gap*2-MIN_CAPTION_LINES*display.transcriptFontPx*1.25-2;
    return Math.max(1,Math.min(requested,LENS_LINE_BUDGET,Math.floor(available/(display.hintFontPx*1.25))));
  }
  // Transcript rows are budgeted in pixels, not a fixed line share: the
  // measured cue height leaves the rest of the stage to whole transcript
  // lines. MIN_CAPTION_LINES holds because the cue side reserved it.
  function captionLineBudget(display,hintPx,height=582,statusHeight=21,padding=28,gap=10){
    const usable=height-padding-statusHeight-gap*2-2;
    const font=Number.isFinite(display?.transcriptFontPx)?display.transcriptFontPx:DISPLAY_DEFAULTS.transcriptFontPx;
    const lines=Number.isFinite(display?.transcriptMaxLines)?display.transcriptMaxLines:DISPLAY_DEFAULTS.transcriptMaxLines;
    const room=Math.max(0,usable-(Number.isFinite(hintPx)?hintPx:0));
    return Math.max(MIN_CAPTION_LINES,Math.min(lines,Math.floor(room/(font*1.25))));
  }
  function dropOldestUnit(text){
    const raw=String(text||'').trim();
    if(!raw)return '';
    const sentence=/^[^.!?。！？]{0,240}?[.!?。！？](?:\s+|$)/.exec(raw);
    if(sentence&&sentence[0].length>0&&sentence[0].length<raw.length){
      return raw.slice(sentence[0].length).trimStart();
    }
    const comma=/^[^,]{1,120}?,\s*/.exec(raw);
    if(comma&&comma[0].length>0&&comma[0].length<raw.length){
      return raw.slice(comma[0].length).trimStart();
    }
    const word=/^\S+\s+/.exec(raw);
    if(word&&word[0].length<raw.length)return raw.slice(word[0].length).trimStart();
    return '';
  }
  function fitCaption(el,text,maxLines){
    const raw=String(text||'').replace(/\s+/g,' ').trim();
    if(!el)return raw;
    if(!raw){if(el.textContent!=='')el.textContent='';return '';}
    if(el.textContent!==raw)el.textContent=raw;
    const cs=typeof getComputedStyle==='function'?getComputedStyle(el):null;
    let lh=cs?parseFloat(cs.lineHeight):NaN;
    if(!Number.isFinite(lh)||lh<=0)lh=((cs?parseFloat(cs.fontSize):NaN)||26)*1.25;
    const band=Number.isFinite(maxLines)&&maxLines>0?Math.min(LENS_LINE_BUDGET,maxLines):LENS_LINE_BUDGET;
    const padY=cs?(parseFloat(cs.paddingTop)||0)+(parseFloat(cs.paddingBottom)||0):0;
    const fallback=lh*Math.max(MIN_CAPTION_LINES,band)+padY;
    const limit=(el.clientHeight>0?Math.min(el.clientHeight,fallback):fallback)+0.75;
    if(!(el.scrollHeight>0)||el.scrollHeight<=limit)return raw;
    let cur=raw,prev='';
    for(let i=0;i<500&&cur;i++){
      const next=dropOldestUnit(cur);
      if(!next||next===cur)break;
      prev=cur;cur=next;
      el.textContent=cur;
      if(el.scrollHeight<=limit)break;
    }
    // A dropped unit may leave the band under half full: scrollHeight
    // saturates at min-height, so measure the true content height by
    // lifting min-height for one reflow, then refill char-wise from prev.
    if(prev&&el.scrollHeight<=limit){
      let fillH=el.scrollHeight-padY;
      if(el.style){const keepMin=el.style.minHeight;try{el.style.minHeight='0px';fillH=el.scrollHeight-padY;}finally{el.style.minHeight=keepMin;}}
      if(fillH<lh*band/2){
        const parr=Array.from(prev),curLen=Array.from(cur).length;let plo=curLen,phi=parr.length,pbest=curLen;
        while(plo<=phi){const mid=(plo+phi)>>1;el.textContent=parr.slice(-mid).join('');if(el.scrollHeight<=limit){pbest=mid;plo=mid+1;}else phi=mid-1;}
        if(pbest>curLen){cur=parr.slice(-pbest).join('');el.textContent=cur;const lead=cur.indexOf(' ');
          if(lead>0&&lead<(cur.length>>1)){const trimmed=cur.slice(lead+1);el.textContent=trimmed;if(el.scrollHeight<=limit)cur=trimmed;else el.textContent=cur;}}
        else el.textContent=cur;
      }
    }
    if(el.scrollHeight>limit){
      // No droppable boundary (e.g. one long unbroken token): keep the fitting tail.
      const arr=Array.from(raw);
      let lo=1,hi=arr.length,best=1;
      while(lo<=hi){const mid=(lo+hi)>>1;el.textContent=arr.slice(-mid).join('');if(el.scrollHeight<=limit){best=mid;lo=mid+1;}else hi=mid-1;}
      cur=arr.slice(-best).join('');
      const lead=cur.indexOf(' ');
      if(lead>0&&lead<(cur.length>>1)){const trimmed=cur.slice(lead+1);el.textContent=trimmed;if(el.scrollHeight<=limit)cur=trimmed;else el.textContent=cur;}
      else el.textContent=cur;
    }
    return cur;
  }
  function measuredLines(el){
    if(!el||!(el.scrollHeight>0))return 0;
    let lh=32.5;
    try{
      const cs=typeof getComputedStyle==='function'?getComputedStyle(el):null;
      if(cs){const v=parseFloat(cs.lineHeight),f=parseFloat(cs.fontSize);
        if(Number.isFinite(v)&&v>0)lh=v;else if(Number.isFinite(f)&&f>0)lh=f*1.25;}
    }catch{}
    return Math.max(1,Math.round(el.scrollHeight/lh));
  }
  function ignoreGestureEvent(event,doc){
    const target=event?.target,tag=target?.tagName;
    return !!(event?.defaultPrevented||event?.repeat||event?.isComposing||event?.keyCode===229||event?.ctrlKey||event?.altKey||event?.metaKey||event?.shiftKey||doc?.hidden
      ||['INPUT','TEXTAREA','SELECT'].includes(tag)||target?.isContentEditable
      ||(['BUTTON','A'].includes(tag)&&!target?.dataset?.pick)
      ||target?.closest?.('input,textarea,select,[contenteditable="true"],[role="dialog"],[role="menu"]')
      ||doc?.querySelectorAll?.('[aria-modal="true"]:not([hidden]),dialog[open],[role="menu"]:not([hidden])').length);
  }
  function mountLens(token,options={}){
    function formatCue(text){
      const received=String(text||'');if(!received.trim())return '';
      const absent='표시할 답변 본문이 없습니다.';
      if(/^\s*\[[^\]\n]+\]\(https?:\/\/[^\s]+\)[.!?。！？]*\s*$/i.test(received))return absent;
      // Use the already loaded Markdown lexer for presentation, keeping code literal.
      const lines=[],append=(parts)=>{
        let line={text:'',literal:false};
        for(const part of parts)for(const [i,value]of part.text.split('\n').entries()){
          if(i){lines.push(line);line={text:'',literal:false};}
          line.text+=value;line.literal||=part.literal;
        }
        lines.push(line);
      };
      const inline=tokens=>(tokens||[]).flatMap(node=>{
        if(node.type==='codespan')return [{text:node.text,literal:true}];
        if(node.type==='escape')return [{text:node.raw,literal:false}];
        if(node.type==='br')return [{text:'\n',literal:false}];
        return node.tokens?inline(node.tokens):[{text:node.text||node.raw||'',literal:false}];
      });
      const blocks=tokens=>{for(const node of tokens||[]){
        if(['space','hr','def'].includes(node.type))continue;
        if(node.type==='code'){append([{text:node.text||'',literal:true}]);continue;}
        if(node.type==='list'){node.items.forEach(item=>blocks(item.tokens));continue;}
        if(node.type==='blockquote'){blocks(node.tokens);continue;}
        if(node.type==='table'){for(const row of [node.header,...node.rows])append(row.flatMap((cell,i)=>[...(i?[{text:' | ',literal:false}]:[]),...inline(cell.tokens)]));continue;}
        append(node.tokens?inline(node.tokens):[{text:node.text||'',literal:false}]);
      }};
      if(window.marked?.lexer){try{blocks(window.marked.lexer(received,{gfm:true}));}catch{return absent;}}
      else{
        // If the optional lexer failed to load, safe plain text still works. Do not
        // expose unparsed prose formatting or mistake literal code for an envelope.
        let fence=false;
        for(const text of received.split('\n')){
          if(/^\s*(```|~~~)/.test(text)){fence=!fence;lines.push({text,literal:true});continue;}
          const prose=text.replace(/(`+).*?\1/g,'');
          if(!fence&&/(?:^\s*#{1,6}\s|\*\*[^*]+\*\*)/.test(prose))return absent;
          lines.push({text,literal:fence||prose!==text});
        }
      }
      // Only recognized standalone diagnostic channels are skipped. Explicit
      // answer labels resume prose; uncertainty and safety outside the channel stay.
      let diagnostic=false;const bodyLines=[];
      for(const line of lines){
        if(!line.literal){
          if(/^\s*진단\s*\(\s*Plan\s*\/\s*Mode\s*\/\s*Aux\s*\/\s*Guard\s*\/\s*WebFailSoft\s*\)\s*[:：]?\s*$/i.test(line.text)){diagnostic=true;continue;}
          if(diagnostic){const answer=/^\s*(?:핵심|답변|최종 답변)\s*[:：]\s*(.*)$/.exec(line.text);if(!answer)continue;diagnostic=false;bodyLines.push(answer[1]);continue;}
          // Untyped legacy search envelopes cannot establish an answer boundary.
          if(/^\s*(?:#{1,6}\s*)?(?:검색 결과 요약|웹 검색 결과|검색 스니펫|원문 발췌|검색 근거|Search Results|Search Snippets)(?=\s|[:：]|$)/i.test(line.text)
            ||/^\s*Plan\s*[:=][^\n]*(?:Mode|Aux|Guard|WebFailSoft)\s*[:=]/i.test(line.text))return absent;
        }else if(diagnostic)continue;
        bodyLines.push(line.text);
      }
      const raw=bodyLines.join('\n');
      // Only complete validated web locators are hidden; ordinary code/math stays literal.
      const matcher=/https?:\/\/|www\./gi;let out='',last=0,match;
      while((match=matcher.exec(raw))){
        const start=match.index;if(start&&/[a-z0-9_]/i.test(raw[start-1]))continue;
        let end=matcher.lastIndex;while(end<raw.length&&!/[\s<>"'`]/.test(raw[end]))end++;
        while(end>start&&/[.,;:!?]/.test(raw[end-1]))end--;
        for(const [open,close] of [['(',')'],['[',']'],['{','}']]){
          const count=ch=>Array.from(raw.slice(start,end)).filter(value=>value===ch).length;
          while(raw[end-1]===close&&count(close)>count(open))end--;
        }
        const value=raw.slice(start,end);let url;
        try{url=new URL(/^www\./i.test(value)?'https://'+value:value);}catch{continue;}
        if(!['http:','https:'].includes(url.protocol)||!url.hostname)continue;
        out+=raw.slice(last,start);last=end;matcher.lastIndex=end;
      }
      const body=(out+raw.slice(last)).replace(/\s+/g,' ').trim();
      return body&&!(last>0&&/^[.,;:!?。！？()\[\]{}"'`#*_~|\-]+$/.test(body))?body:absent;
    }
    function statusLine(state){
      if(state.connection==='CONNECTED'&&(state.conversation||state.hint)&&!state.errorCode)return '';
      if(state.errorCode==='lens_link_missing')return 'Lens link missing. Open the address from Fold6 again.';
      if(state.errorCode==='lens_link_invalid')return 'Lens link invalid.';
      if(state.errorCode==='lens_link_expired')return 'Lens link expired. Create a new glasses address.';
      if(state.errorCode==='lens_link_denied')return 'Lens link denied.';
      if(state.errorCode==='lens_producer_waiting'||state.action==='reconnect_from_phone')return 'Waiting for Fold6 producer\u2026';
      if(state.pending===true&&!state.hint)return '답변 생성 중\u2026';
      if(state.errorCode==='contract')return '표시 형식 오류 \u2014 재시도 중\u2026';
      if(state.errorCode)return '표시를 완료하지 못했습니다. 연결을 확인해 주세요.';
      if(state.connection==='CONNECTING'||state.connection==='RECONNECTING')return 'Connecting\u2026';
      return 'Waiting for caption\u2026';
    }
    const stage=document.querySelector('.stage');
    const hint=document.getElementById('hint');
    const transcript=document.getElementById('transcript');
    const status=document.getElementById('status');
    const diagnostic=options.preview===true?()=>{}:(event,data)=>{window.AwxDisplayBoot?.note(event,data);try{console.debug('[lens]'+event,JSON.stringify(data||{}));}catch{}};
    const focus=window.NovaFocus&&document.getElementById('nova-focus')?window.NovaFocus.createProjection({host:window,document,target:'lens',panel:document.getElementById('nova-focus'),status:document.getElementById('nova-status'),draft:document.getElementById('nova-draft'),question:document.getElementById('nova-question'),answer:document.getElementById('nova-answer'),receipt:options.preview===true?()=>{}:window.NovaFocus.receiptSender(window),diagnostic}):null;
    let mountDisposed=false;
    let lastAutoPageMs=null;
    let hintRenderKey='',lastCueText='',hintPages=[],hintPage=0,hintPageTimer=null,lastState=null,lastSplitBand=0,lastSplitFont=0,hintAnchor=null,ringClosePending="";
    // Repaint caches: identical inputs skip DOM writes and forced reflows.
    let lastVarsKey='',lastFitText=null,lastFitLines=-1,lastFitFont=-1,lastFitW=-1,lastFitH=-1,lastHintRaw=null,lastLexer=null,cachedCue='';
    // Current capability/page memory only: no server history API or persistent storage.
    let historyRows=[],historyShown=[],historyIndex=0,historyMode='closed',historyPages=[],historyPage=0,historySeq=0;
    const historyPanel=document.createElement('section'),historyTitle=document.createElement('p'),historyList=document.createElement('div'),historyAnswer=document.createElement('p'),historyStatus=document.createElement('p');
    historyPanel.id='lens-history';historyPanel.hidden=true;historyPanel.setAttribute('aria-label','이전 답변');
    Object.assign(historyPanel.style,{position:'absolute',inset:'10px 12px 18px',zIndex:'7',background:'#000',color:'#fff',overflow:'hidden',fontSize:'26px',lineHeight:'1.25'});
    historyTitle.id='lens-history-title';historyList.id='lens-history-list';historyAnswer.id='lens-history-answer';historyStatus.id='lens-history-status';
    Object.assign(historyTitle.style,{fontSize:'22px',margin:'0 0 12px'});Object.assign(historyAnswer.style,{margin:'0',whiteSpace:'pre-wrap',maxHeight:'calc(100% - 84px)',overflow:'hidden'});
    Object.assign(historyStatus.style,{fontSize:'18px',margin:'12px 0 0',color:'#a8adb3'});historyPanel.appendChild(historyTitle);historyPanel.appendChild(historyList);historyPanel.appendChild(historyAnswer);historyPanel.appendChild(historyStatus);stage?.appendChild(historyPanel);
    function rememberLensAnswer(value){
      const lex=!!window.marked?.lexer,text=value.text===lastHintRaw&&lex===lastLexer?cachedCue:(lastLexer=lex,cachedCue=formatCue(lastHintRaw=value.text));if(!text)return;
      const key=value.id?'id:'+value.id:'text:'+text,row=historyRows.find(r=>r.key===key);
      if(row)row.text=text;else historyRows.push({key,id:value.id||'local-'+(++historySeq),text});
      while(historyRows.length>40||historyRows.length>1&&historyRows.reduce((n,r)=>n+r.text.length,0)>64000)historyRows.shift();
    }
    function closeLensHistory(repaint=true){historyMode='closed';historyPanel.hidden=true;if(repaint)paint();}
    function clearLensHistory(){
      closeLensHistory(false);historyRows=[];historyShown=[];historyPages=[];historyIndex=historyPage=0;historyList.replaceChildren();historyAnswer.textContent='';delete historyPanel.dataset.historyId;
    }
    function paintLensHistory(){
      historyPanel.hidden=false;historyPanel.style.fontSize=(cfg().hintFontPx||26)+'px';
      const body=historyMode==='body';historyList.hidden=body;historyAnswer.hidden=!body;
      historyTitle.textContent='이전 답변'+(historyShown.length?' · '+(historyIndex+1)+'/'+historyShown.length:'');
      if(body){historyAnswer.textContent=historyPages[historyPage]||'';historyStatus.textContent=(historyPage+1)+'/'+historyPages.length+'쪽 · 위/아래: 읽기 · 두 번: 목록';return;}
      historyList.replaceChildren();historyStatus.textContent=historyShown.length?'위/아래: 이동 · 한 번: 읽기 · 두 번: 최신':'아직 받은 답변이 없습니다.';
      const start=Math.max(0,Math.min(historyIndex-2,historyShown.length-7));
      for(let i=start;i<Math.min(historyShown.length,start+7);i++){
        const row=historyShown[i],button=document.createElement('button');button.type='button';button.textContent=Array.from(row.text).slice(0,44).join('');
        Object.assign(button.style,{display:'block',width:'100%',textAlign:'left',font:'inherit',lineHeight:'1.25',padding:'7px 10px',border:'0',borderRadius:'8px',margin:'0 0 4px',whiteSpace:'nowrap',overflow:'hidden',textOverflow:'ellipsis',background:i===historyIndex?'#dce7ef':'#000',color:i===historyIndex?'#000':'#a8adb3'});
        button.setAttribute('aria-current',String(i===historyIndex));button.onclick=()=>readLensHistory(i,row);historyList.appendChild(button);
      }
    }
    function readLensHistory(index,expectedRow=historyShown[index]){
      // A queued DOM selection belongs to its original open Conversate snapshot.
      if(mountDisposed||historyMode!=='list'||document.hidden||!['CONNECTED','RECONNECTING'].includes(lastState?.connection)
        ||lastState?.focus?.active||lastState?.focus?.luna?.active||focus?.isActive()||lunaCtl?.active?.())return;
      const row=historyShown[index];if(!row||row!==expectedRow)return;
      historyIndex=index;historyMode='body';historyPage=0;historyPanel.dataset.historyId=row.id;
      historyAnswer.hidden=false;historyPages=splitHintPages(historyAnswer,row.text,Math.min(11,cfg().hintPageLines));paintLensHistory();
    }
    function openLensHistory(){
      if(!['CONNECTED','RECONNECTING'].includes(lastState?.connection)||lastState?.focus?.active||lunaCtl?.active?.())return;
      pickClose();historyShown=historyRows.map(row=>({...row}));historyIndex=0;historyMode='list';historyPages=[];historyPage=0;paint();
    }
    function lensHistoryAction(action){
      if(historyMode==='closed'||!['SCROLL_UP','SCROLL_DOWN','SELECT','BACK'].includes(action))return false;
      if(action==='BACK'){if(historyMode==='body'){historyMode='list';paintLensHistory();}else closeLensHistory();return true;}
      if(action==='SELECT'){if(historyMode==='list')readLensHistory(historyIndex);return true;}
      const step=action==='SCROLL_UP'?-1:1;
      if(historyMode==='body')historyPage=Math.max(0,Math.min(historyPages.length-1,historyPage+step));
      else if(historyShown.length)historyIndex=Math.max(0,Math.min(historyShown.length-1,historyIndex+step));
      paintLensHistory();return true;
    }

    const cfg=()=>{const d=lastState?.display||DISPLAY_DEFAULTS,a=lastState?.autoVoiceTrigger;return d.autoVoiceTrigger?.modeEnabled&&lastState.hint&&a?{...d,autoVoiceTrigger:{...d.autoVoiceTrigger,hintLines:a.appliedHintLines||d.autoVoiceTrigger.hintLines,hintChars:a.appliedHintChars||d.autoVoiceTrigger.hintChars}}:d;};
    function hintBand(){
      const style=stage&&window.getComputedStyle?.(stage);
      const padding=style?(parseFloat(style.paddingTop)||0)+(parseFloat(style.paddingBottom)||0):28;
      return hintLineBudget(cfg(),stage?.clientHeight||582,status?.clientHeight||21,padding,parseFloat(style?.rowGap)||10);
    }
    function paint(){
      const state=lastState||{},c=cfg();
      if(stage){const hb=hintBand(),vars=c.transcriptFontPx+'/'+c.hintFontPx+'/'+c.transcriptMaxLines+'/'+hb;
        if(vars!==lastVarsKey){lastVarsKey=vars;stage.style.setProperty('--cap-font',c.transcriptFontPx+'px');stage.style.setProperty('--hint-font',c.hintFontPx+'px');stage.style.setProperty('--cap-lines',c.transcriptMaxLines);stage.style.setProperty('--hint-lines',hb);}}
      const focused=focus?.update(state.focus,state.connection==='CONNECTED')===true;
      if(focused){if(hint&&!hint.hidden)hint.hidden=true;if(transcript&&!transcript.hidden)transcript.hidden=true;if(status){const hide=state.connection==='CONNECTED'&&!state.errorCode;if(status.hidden!==hide)status.hidden=hide;const st=hide?'':statusLine(state);if(status.textContent!==st)status.textContent=st;}lunaCtl?.hide();return;}
      if(lunaCtl?.active()===true){if(hint&&!hint.hidden)hint.hidden=true;if(transcript&&!transcript.hidden)transcript.hidden=true;if(status){const line=(state.errorCode||state.connection!=='CONNECTED')?statusLine(state):'';if(status.hidden)status.hidden=false;const next=line||' ';if(status.textContent!==next)status.textContent=next;}return;}
      if(historyMode!=='closed'){if(hint&&!hint.hidden)hint.hidden=true;if(transcript&&!transcript.hidden)transcript.hidden=true;if(status&&!status.hidden)status.hidden=true;paintLensHistory();return;}
      if(transcript&&transcript.hidden)transcript.hidden=false;
      const hasCue=hintPages.length>0;
      if(stage)stage.classList.toggle('has-cue',hasCue);
      if(hint){const text=hasCue?hintPages[hintPage]:'';if(hint.textContent!==text)hint.textContent=text;if(hint.hidden===hasCue)hint.hidden=!hasCue;}
      // Transcript keeps its configured small band; a cue never restyles it.
      let capLines=c.transcriptMaxLines;
      if(hasCue){
        // 픽셀 예산 우선: 큰 폰트에서는 13줄만으로도 스테이지를 넘으므로
        // 줄 수 예산만으로는 캡션이 큐 영역을 침범한다.
        const ss=stage&&window.getComputedStyle?.(stage);
        const pad=ss?(parseFloat(ss.paddingTop)||0)+(parseFloat(ss.paddingBottom)||0):28;
        const lines=stage&&stage.clientHeight>0?captionLineBudget(c,hint?hint.clientHeight:0,stage.clientHeight,status?status.clientHeight:21,pad,parseFloat(ss?.rowGap)||10):LENS_LINE_BUDGET-measuredLines(hint);
        if(stage&&stage.clientHeight>0||lines>0)capLines=Math.max(MIN_CAPTION_LINES,Math.min(c.transcriptMaxLines,lines));
      }
      if(transcript){const mh=(capLines*1.25)+'em';if(transcript.style&&transcript.style.maxHeight!==mh)transcript.style.maxHeight=mh;
        const fw=transcript.clientWidth,fh=transcript.clientHeight;
        if(!(state.conversation===lastFitText&&capLines===lastFitLines&&c.transcriptFontPx===lastFitFont&&fw===lastFitW&&fh===lastFitH)){lastFitText=state.conversation;lastFitLines=capLines;lastFitFont=c.transcriptFontPx;lastFitW=fw;lastFitH=fh;fitCaption(transcript,state.conversation,capLines);}}
      if(status){
        const line=statusLine(state);
        // Keep the row's height reserved (nbsp) so the transcript's bottom edge
        // never jumps when the page indicator or a status message disappears.
        const next=line||' ';if(status.hidden)status.hidden=false;if(status.textContent!==next)status.textContent=next;
      }
    }
    function schedulePages(){
      if(mountDisposed)return;
      clearTimeout(hintPageTimer);hintPageTimer=null;
      if(cfg().autoVoiceTrigger?.modeEnabled)return;
      const ms=cfg().autoPageMs;
      // The configured interval is used exactly as set: a hint that expires
      // before the next page turn simply disappears — the interval is never
      // shortened to beat the hint's own TTL.
      if(hintPages.length>1&&ms>=1000){
        hintPageTimer=setTimeout(()=>{hintPageTimer=null;
          if(mountDisposed)return;
          // 숨겨진 상태(pause와 무관한 페이지 타이머)에서는 넘기지 않는다 — 착용자가 돌아와도 보던 페이지를 유지.
          if(hintPages.length>1&&!document.hidden&&historyMode==='closed'){hintPage=(hintPage+1)%hintPages.length;hintAnchor=null;paint();diagnostic('hint_page',{page:hintPage+1,pages:hintPages.length,intervalMs:ms,at:Date.now()});}
          schedulePages();},ms);
      }
    }
    function moveHint(delta){if(!hintPages.length)return;hintPage=(hintPage+delta+hintPages.length)%hintPages.length;hintAnchor=null;paint();schedulePages();}
    const receiver=createLensReceiver({token,preview:options.preview===true,diagnostic,onHint:rememberLensAnswer,onChange(state){
      const previousAutoPageMs=lastAutoPageMs;
      lastState=state;lastAutoPageMs=cfg().autoPageMs;
      if(state.connection==='DISCONNECTED')clearLensHistory();else if(state.focus?.active||state.focus?.luna?.active)closeLensHistory(false);
      if(!gestureOn()||state.connection!=='CONNECTED'||(pickBox.open&&pickBox.focusActive!==(state.focus?.active===true))){pickClose();lunaCtl?.cancelInput?.();}
      const lex=!!window.marked?.lexer,cue=state.hint===lastHintRaw&&lex===lastLexer?cachedCue:(lastLexer=lex,cachedCue=formatCue(lastHintRaw=state.hint));
      const key=cue?(state.hintId?'id:'+state.hintId:'text:'+cue):'';
      const auto=cfg().autoVoiceTrigger;
      // An atomic card must be measured again when its effective display budget changes.
      const renderKey=auto?.modeEnabled?JSON.stringify([key,cfg().hintFontPx,hintBand(),state.autoVoiceTrigger?.appliedHintChars||auto.hintChars,auto.language]):key;
      if(!cue){hintRenderKey='';lastCueText='';hintPages=[];hintPage=0;hintAnchor=null;clearTimeout(hintPageTimer);hintPageTimer=null;}
      else if(renderKey!==hintRenderKey){
        hintRenderKey=renderKey;lastCueText=cue;
        if(hint){
          if(stage){stage.style.setProperty('--hint-font',cfg().hintFontPx+'px');stage.style.setProperty('--hint-lines',hintBand());}
          if(cfg().autoVoiceTrigger?.modeEnabled){
            const lines=hintBand(),chars=state.autoVoiceTrigger?.appliedHintChars||cfg().autoVoiceTrigger.hintChars;
            if(stage){stage.style.setProperty('--hint-font',cfg().hintFontPx+'px');stage.style.setProperty('--hint-lines',lines);}
            hint.hidden=true; // Measure the full budget rather than the previous fitted card's natural height.
            const fitted=fitAtomicHint(hint,cue,lines,chars,cfg().autoVoiceTrigger.language);
            hintPages=fitted?[fitted]:[];diagnostic('atomic_hint_fit',{visible:!!fitted,chars:Array.from(fitted).length});
          }else{hint.hidden=false;lastSplitBand=hintBand();lastSplitFont=cfg().hintFontPx;hintPages=splitHintPages(hint,cue,lastSplitBand);}
          hintPage=0;hintAnchor=null;
        }else hintPages=[cue];
        diagnostic('lens_hint_render',{pages:hintPages.length,chars:Array.from(cue).length});
        schedulePages();
      }else if(!cfg().autoVoiceTrigger?.modeEnabled){
        // Same hint identity with a revised body or a re-measured page band -
        // display knobs land mid-turn through state.display and paint() applies
        // --hint-lines immediately, so pages split at the old band would clip.
        const band=hintBand(),font=cfg().hintFontPx;
        if(cue!==lastCueText||band!==lastSplitBand||font!==lastSplitFont){
          // Keep a content offset across reflows, including repeated font changes.
          // Whitespace is normalized by the splitter and omitted at page edges.
          const keep=hintAnchor??hintPages.slice(0,hintPage).reduce((n,p)=>n+Array.from(p.replace(/\s/g,'')).length,0);
          lastCueText=cue;lastSplitBand=band;lastSplitFont=font;hintAnchor=keep;
          if(stage){stage.style.setProperty('--hint-font',font+'px');stage.style.setProperty('--hint-lines',band);}
          if(hint)hint.hidden=false; // Hidden overlays report zero CSSOM size; paint restores their visibility below.
          hintPages=hint?splitHintPages(hint,cue,band):[cue];hintPage=0;
          let consumed=0;
          while(hintPage<hintPages.length-1){const length=Array.from(hintPages[hintPage].replace(/\s/g,'')).length;if(consumed+length>keep)break;consumed+=length;hintPage++;}
          schedulePages();}
        else if(lastAutoPageMs!==previousAutoPageMs)schedulePages();
      }
      lunaCtl?.sync(state.focus?.luna);
      paint();
    }});
    // 루나 텔레프롬프터 — 순수 모듈의 얇은 컨트롤러. 서버 luna 블록만으로 열고 닫는다(새 채널 없음).
    const lunaCtl=window.LunaTeleprompter?.createController?.({document,setTimer:setTimeout,clearTimer:clearTimeout,gesture:pick=>receiver.gesture(pick),diagnostic})||null;
    // 핀치 선택창: gestureTrigger 설정이 서버에서 켜져 내려올 때만 Enter가 열기로 동작한다.
    // OFF일 때는 아래 분기에 들어오지 않아 기존 Enter=다음 힌트 동작이 그대로 유지된다.
    const pickLayer=document.getElementById('gesture-pick');
    const PICK_LABEL={nova:'노바',devin:'데빈',close:'끄기',luna:'루나'};
    const pickBox={open:false,index:0,items:[],timer:null,focusActive:false};
    const gestureOn=()=>lastState?.focus?.gesture?.enabled===true;
    function pickPaint(){
      if(!pickLayer)return;pickLayer.hidden=!pickBox.open;
      pickLayer.replaceChildren(...pickBox.items.map((id,i)=>{const b=document.createElement('button');b.type='button';b.className='gesture-item'+(i===pickBox.index?' is-pick':'');b.dataset.pick=id;b.textContent=PICK_LABEL[id];b.onclick=()=>pickSelect(id);return b;}));
    }
    function pickArm(){clearTimeout(pickBox.timer);pickBox.timer=setTimeout(pickClose,5000);}
    function pickOpen(){if(!pickLayer||pickBox.open||!gestureOn())return;
      pickBox.focusActive=focus?.isActive()===true;
      pickBox.items=pickBox.focusActive?['close']:(window.LunaTeleprompter?.pickItems?.(false,lastState?.focus?.luna!=null)||['nova','devin']);
      pickBox.index=0;pickBox.open=true;pickPaint();pickArm();}
    function pickClose(){if(!pickBox.open)return;pickBox.open=false;clearTimeout(pickBox.timer);pickBox.timer=null;pickPaint();}
    function requestModeClose(){
      const key=lastState.focus.serverInstanceId+'/'+lastState.focus.activationId;
      if(ringClosePending===key)return;
      ringClosePending=key;void receiver.gesture('close').then(value=>{if(value?.accepted!==true&&ringClosePending===key)ringClosePending='';});
    }
    function pickSelect(id){if(mountDisposed||!pickBox.open||!gestureOn()||!pickBox.items.includes(id))return;pickClose();if(id==='close'&&focus?.isActive()===true)requestModeClose();else void receiver.gesture(id);}
    function pickHandle(event){
      if(!pickBox.open)return false;
      if(['ArrowUp','Escape','Backspace','BrowserBack'].includes(event.key)){pickClose();return true;}
      if(event.key==='ArrowLeft'){pickBox.index=(pickBox.index+pickBox.items.length-1)%pickBox.items.length;pickPaint();pickArm();return true;}
      if(event.key==='ArrowRight'||event.key==='ArrowDown'){pickBox.index=(pickBox.index+1)%pickBox.items.length;pickPaint();pickArm();return true;}
      if(event.key==='Enter'){pickSelect(pickBox.items[pickBox.index]);return true;}
      return false;
    }
    // 입력 중재: HID 키도 arbiter를 거쳐 다른 기기와 중복 억제. pick/루나 컨텍스트는 기존 우선.
    const remoteInput=window.AwRemoteInput?.init?.({document,location,keyboard:false,
      onAction:(action,info)=>{
        if(mountDisposed)return;
        if(document.hidden)return; // 잠든 렌즈(비가시) 입력 무시 — 키 경로 ignoreGestureEvent(:doc.hidden)와 같은 정책
        // 선택창이 열려 있으면 리모컨·링·템플 제스처도 키보드 경로(:464)처럼 pickHandle이 먼저 소비한다 — 안경에서 선택창을 못 쓰는 사각지대 제거.
        if(info?.source==='RING'&&action==='BACK'&&focus?.isActive()===true){pickClose();requestModeClose();return;}
        if(pickBox.open){const pk={SCROLL_UP:'ArrowLeft',SCROLL_DOWN:'ArrowRight',SELECT:'Enter',BACK:'Escape'}[action];if(pk&&pickHandle({key:pk}))return;}
        if(focus?.isActive()===true){if(action==='SELECT'&&gestureOn())pickOpen();return;} // gesture ON의 SELECT는 Focus 닫기 선택창을 연다.
        // 루나 표시 중 리모컨·링·템플 입력도 키보드 경로(:463)처럼 텔레프롬프터가 소비한다 — 숨은 힌트로 새지 않게.
        if(lunaCtl?.active?.()===true){if(!gestureOn()){lunaCtl.cancelInput?.();return;}const lk={SCROLL_UP:'ArrowUp',SCROLL_DOWN:'ArrowDown',SELECT:'Enter',BACK:'Escape'}[action];if(lk&&lunaCtl.handleKey({key:lk}))return;}
        if(lensHistoryAction(action))return;
        if(info?.source==='RING'&&action==='SELECT'){openLensHistory();return;}
        if(action==='SCROLL_UP')moveHint(-1);
        else if(action==='SCROLL_DOWN')moveHint(1);
        else if(action==='SELECT'){if(gestureOn())pickOpen();else moveHint(1);}
        else if(action==='BACK'){pickClose();lunaCtl?.cancelInput?.();}
      }});
    const onGestureKey=event=>{
      if(mountDisposed)return;
      if(ignoreGestureEvent(event,document))return;
      if(!gestureOn()){pickClose();lunaCtl?.cancelInput?.();if(lunaCtl?.active?.())return;}
      if(gestureOn()&&pickHandle(event)){event.preventDefault();return;}
      if(!focus?.isActive()&&gestureOn()&&lunaCtl?.handleKey(event)){event.preventDefault();return;} // 루나 표시 중 손짓은 텔레프롬프터가 소비 — focus 활성과 공존하지 않는다(서버가 상호배제).
      const r=remoteInput?.ingest({source:'HID',type:'key',value:event.key});
      if(r&&r.accepted===false&&r.reason!=='unknown-event'){event.preventDefault();return;} // 다른 기기와 중복 억제
      if(r&&r.accepted===true&&r.action){event.preventDefault();return;} // onAction이 처리
      if(historyMode!=='closed'&&['ArrowLeft','ArrowRight'].includes(event.key)){event.preventDefault();lensHistoryAction(event.key==='ArrowLeft'?'SCROLL_UP':'SCROLL_DOWN');return;}
      if(gestureOn()&&event.key==='Enter'){event.preventDefault();pickOpen();return;}
      if(focus?.isActive()&&['ArrowLeft','ArrowUp','ArrowRight','ArrowDown','Enter'].includes(event.key)){event.preventDefault();return;}
      if(['ArrowLeft','ArrowUp'].includes(event.key)){event.preventDefault();moveHint(-1);}
      else if(['ArrowRight','ArrowDown','Enter'].includes(event.key)){event.preventDefault();moveHint(1);}
    };
    document.addEventListener('keydown',onGestureKey);
    const disposeReceiver=receiver.dispose;
    receiver.dispose=()=>{if(mountDisposed)return;mountDisposed=true;document.removeEventListener?.('keydown',onGestureKey);clearTimeout(hintPageTimer);hintPageTimer=null;clearLensHistory();pickClose();lunaCtl?.dispose?.();focus?.dispose();disposeReceiver();};
    document.addEventListener('visibilitychange',()=>{if(mountDisposed)return;focus?.visibility();if(document.hidden){pickClose();lunaCtl?.cancelInput?.();receiver.pause();}else receiver.start();});
    window.addEventListener('online',()=>{if(mountDisposed)return;pickClose();lunaCtl?.cancelInput?.();receiver.pause();if(!document.hidden)receiver.start();});
    window.addEventListener('pagehide',()=>receiver.dispose());
    window.addEventListener('pageshow',event=>{if(event.persisted)location.reload();});
    lastState=receiver.state;paint();
    if(!document.hidden)receiver.start();return receiver;
  }
  // A lens hint is split at the element's measured page band (configurable line
  // count, real clientHeight when laid out) so every page stays inside the
  // visible cue area; nothing is truncated or dropped.
  function splitHintPages(el,text,pageLines){
    const raw=String(text||'').replace(/\s+/g,' ').trim();
    if(!raw)return [];
    if(!el)return [raw];
    el.textContent=raw;
    let lh=32.5;
    try{
      const cs=typeof getComputedStyle==='function'?getComputedStyle(el):null;
      if(cs){const v=parseFloat(cs.lineHeight);const f=parseFloat(cs.fontSize);
        if(Number.isFinite(v)&&v>0)lh=v;else if(Number.isFinite(f)&&f>0)lh=f*1.25;}
    }catch{}
    const band=Math.max(lh,lh*(Number.isFinite(pageLines)&&pageLines>0?pageLines:DISPLAY_DEFAULTS.hintPageLines));
    const limit=Math.ceil((el.clientHeight>0?Math.min(el.clientHeight,band):band)+0.75); // Match integer CSSOM heights; rounds the existing budget up by less than one CSS pixel.
    if(!(el.scrollHeight>0)){
      const pts=Array.from(raw),pages=[];
      for(let i=0;i<pts.length;i+=120)pages.push(pts.slice(i,i+120).join(''));
      return pages.length?pages:[raw];
    }
    if(el.scrollHeight<=limit)return [raw];
    const pages=[];let rest=raw,guard=0,unit=0;
    while(rest&&guard++<128){
      el.textContent=rest;
      if(el.scrollHeight<=limit){pages.push(rest);rest='';break;}
      const arr=Array.from(rest);
      let lo=1,hi=arr.length-1,best=1;
      while(lo<=hi){const mid=(lo+hi)>>1;el.textContent=arr.slice(0,mid).join('');if(el.scrollHeight<=limit){best=mid;lo=mid+1;}else hi=mid-1;}
      unit=Math.max(unit,best);const prefix=arr.slice(0,best);let cut=best;
      const space=prefix.lastIndexOf(' ');
      if(space>=(best>>1))cut=space;
      const page=arr.slice(0,cut).join('').trimEnd();
      if(page){pages.push(page);rest=arr.slice(cut).join('').trimStart();}
      else{pages.push(arr.slice(0,best).join(''));rest=arr.slice(best).join('').trimStart();}
    }
    if(rest){const pts=Array.from(rest),n=Math.max(1,unit);for(let i=0;i<pts.length;i+=n)pages.push(pts.slice(i,i+n).join(''));}
    return pages;
  }
  // A single plain text card keeps the same layout as the optically verified page.
  // Paging preserves the entire hint, including a final negation, without scrolling.
  function createPresentation(options={}){
    const setTimer=options.setTimer||setTimeout,clearTimer=options.clearTimer||clearTimeout;
    let snapshot={},key='',pages=[],page=0,timer,disposed=false;
    function render(){
      const hint=!!snapshot.hint;
      options.onChange?.({
        title:pages.length?(hint?'힌트':'전사')+(pages.length>1?' '+(page+1)+'/'+pages.length:''):'HELLO',
        text:pages[page]||'DISPLAY TEST',
        status:snapshot.connection!=='CONNECTED'?'연결 확인 중':!snapshot.enabled?'송출 꺼짐':
          snapshot.pending===true&&!snapshot.hint?'답변 생성 중…':
          snapshot.producerConnected?(snapshot.hint||snapshot.caption?'':'Fold6 연결됨'):'Fold6에서 수음을 시작하세요',
        errorCode:snapshot.errorCode||''
      });
    }
    function schedule(){
      clearTimer(timer);
      if(snapshot.display?.autoVoiceTrigger?.modeEnabled)return;
      const ms=snapshot.display?.autoPageMs??DISPLAY_DEFAULTS.autoPageMs;
      if(!disposed&&snapshot.hint&&pages.length>1&&ms>=1000)timer=setTimer(()=>{page=(page+1)%pages.length;render();schedule();},ms);
    }
    function update(value){
      if(disposed)return;snapshot=value;
      const text=(value.hint||value.caption||'').replace(/\s+/g,' ').trim();
      const next=(value.hint?'hint:':'caption:')+text;
      if(next!==key){
        key=next;const points=Array.from(text);pages=[];
        if(value.hint&&value.display?.autoVoiceTrigger?.modeEnabled){const auto=value.display.autoVoiceTrigger,grant=value.autoVoiceTrigger;const fitted=options.hintElement?fitAtomicHint(options.hintElement,text,grant?.appliedHintLines||auto.hintLines,grant?.appliedHintChars||auto.hintChars,auto.language):text;pages=fitted?[fitted]:[];}
        else for(let i=0;i<points.length;i+=120)pages.push(points.slice(i,i+120).join(''));
        page=value.hint?0:Math.max(0,pages.length-1);schedule();
      }
      render();
    }
    function move(delta){if(disposed||!pages.length||snapshot.display?.autoVoiceTrigger?.modeEnabled&&snapshot.hint)return;page=(page+delta+pages.length)%pages.length;render();schedule();}
    function dispose(){disposed=true;clearTimer(timer);}
    return {update,move,dispose};
  }
  function mount(){
    const query=new URLSearchParams(location.search);if(query.get('static')==='1')return;
    const hash=new URLSearchParams(location.hash.slice(1));
    const preview=hash.get('preview')==='1'||query.get('preview')==='1';
    if(hash.has('view')||query.get('clientRole')!=='test')return mountLens(hash.get('view')||'',{preview});
    const diagnostic=preview?()=>{}:(event,data)=>{window.AwxDisplayBoot?.note(event,data);try{console.debug('[lens]'+event,JSON.stringify(data||{}));}catch{}};
    const channel=query.get('clientRole')==='test'?(query.get('channel')||'test-'+createClientId(window)):null;
    const card=createPresentation({hintElement:document.getElementById('transcript'),onChange(view){
      const tr=document.getElementById('transcript'),nt=receiver?.state.caption||receiver?.state.hint?view.text:'';if(tr.textContent!==nt)tr.textContent=nt;
      const hint=document.getElementById('hint');if(hint.textContent!=='')hint.textContent='';if(!hint.hidden)hint.hidden=true;
      const status=document.getElementById('status');if(status){const ns=view.status||' ';if(status.hidden)status.hidden=false;if(status.textContent!==ns)status.textContent=ns;}
    }});
    const focus=window.NovaFocus&&document.getElementById('nova-focus')?window.NovaFocus.createProjection({host:window,document,target:'lens',panel:document.getElementById('nova-focus'),status:document.getElementById('nova-status'),draft:document.getElementById('nova-draft'),question:document.getElementById('nova-question'),answer:document.getElementById('nova-answer'),receipt:preview?()=>{}:window.NovaFocus.receiptSender(window),diagnostic}):null;
    let acked='',receiver;
    const lunaCtl=window.LunaTeleprompter?.createController?.({document,setTimer:setTimeout,clearTimer:clearTimeout,gesture:()=>{},diagnostic})||null;
    receiver=createReceiver({channel,preview,diagnostic,onChange(s){
      const active=focus?.update(s.focus,s.connection==='CONNECTED'&&s.enabled&&s.producerConnected);
      lunaCtl?.sync(s.focus?.luna);
      if(s.focus?.gesture?.enabled!==true||s.connection!=='CONNECTED')lunaCtl?.cancelInput?.();
      const lunaShown=lunaCtl?.active()===true;
      {const tr=document.getElementById('transcript'),th=!!(active||lunaShown);if(tr.hidden!==th)tr.hidden=th;}
      if(!active||s.connection!=='CONNECTED')card.update(s);
      const status=document.getElementById('status');if(status){const sh=!!(active||lunaShown)&&s.connection==='CONNECTED';if(status.hidden!==sh)status.hidden=sh;}
      if(lunaShown){const h=document.getElementById('hint');if(h&&!h.hidden)h.hidden=true;}
      // This ACK reports a DOM update, not optical visibility on physical glasses.
      const key=s.serverId+':'+s.eventId;
      if(!preview&&s.connection==='CONNECTED'&&key!==acked&&!document.hidden)(typeof requestAnimationFrame==='function'?requestAnimationFrame:fn=>setTimeout(fn,16))(()=>{
        if(!document.hidden&&key===receiver.state.serverId+':'+receiver.state.eventId){acked=key;void receiver.acknowledge(s.eventId);}
      });
    }});
    document.addEventListener('visibilitychange',()=>{focus?.visibility();if(document.hidden)receiver.pause();else receiver.start();});
    window.addEventListener('online',()=>{receiver.pause();receiver.start();});
    window.addEventListener('pagehide',()=>{focus?.dispose();receiver.dispose();card.dispose();});
    window.addEventListener('pageshow',e=>{if(e.persisted)location.reload();});
    const onGestureKey=e=>{
      if(ignoreGestureEvent(e,document))return;
      if(receiver.state.focus?.gesture?.enabled!==true){lunaCtl?.cancelInput?.();if(lunaCtl?.active?.())return;}
      if(focus?.isActive()&&['ArrowLeft','ArrowUp','ArrowRight','ArrowDown','Enter'].includes(e.key)){e.preventDefault();return;}
      if(receiver.state.focus?.gesture?.enabled===true&&lunaCtl?.handleKey(e)){e.preventDefault();return;}
      if(['ArrowLeft','ArrowUp'].includes(e.key)){e.preventDefault();card.move(-1);}
      else if(['ArrowRight','ArrowDown','Enter'].includes(e.key)){e.preventDefault();card.move(1);}
    };
    document.addEventListener('keydown',onGestureKey);
    const disposeReceiver=receiver.dispose;
    receiver.dispose=()=>{document.removeEventListener?.('keydown',onGestureKey);lunaCtl?.dispose?.();disposeReceiver();};
    receiver.start();return receiver;
  }
  return {createReceiver,createLensReceiver,mount,createClientId,createPresentation,splitHintPages,fitCaption,fitAtomicHint,hintLineBudget,captionLineBudget,normDisplay,DISPLAY_DEFAULTS};
});
