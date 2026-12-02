(function(root,factory){if(typeof module==='object'&&module.exports)module.exports=factory(require('./display-focus-flow.js'),require('../../js/vendor/chat/marked-18.0.14.min.js'));else root.NovaFocus=factory(root.NovaFocusFlow,root.marked);})(typeof globalThis!=='undefined'?globalThis:this,function(Flow,Markdown){
  'use strict';
  const PHASES=new Set(['OFF','ARMED','WAKE_PREVIEW','LISTENING','SNAPSHOT','THINKING','ANSWER_READY','PRESENTING','WAITING','SUSPENDED']);
  const LABELS={WAKE_PREVIEW:'호출 확인 중',LISTENING:'듣는 중',SNAPSHOT:'사진 촬영 중',THINKING:'응답 준비 중',ANSWER_READY:'답변 표시 중',PRESENTING:'답변 표시 중',WAITING:'후속 질문 대기',SUSPENDED:'연결 확인 필요'};
  const CLOSE_REASONS={wake_no_question:'질문이 들리지 않아 종료했습니다.',wake_unconfirmed:'호출이 확정되지 않아 종료했습니다.',wake_retracted:'노바 호출이 취소됐습니다.',idle_timeout:'후속 질문 대기 시간이 지났습니다.',generation_timeout:'응답 대기 시간이 지났습니다.',presentation_unconfirmed:'답변 표시 완료를 확인하지 못했습니다.',input_unconfirmed:'말씀하신 질문이 확정되지 않았습니다.',capture_changed:'수음 연결이 바뀌었습니다.',memory_changed:'참고할 메모리가 바뀌었습니다.',focus_outcome_unknown:'질문 처리 결과를 확인하지 못했습니다. 같은 질문을 자동으로 다시 보내지 않습니다.',focus_request_already_accepted:'이미 접수된 질문입니다.',focus_grounding_publication_held:'검색 답변의 출처 표시를 확인하지 못했습니다.',focus_stream_final_mismatch:'최종 응답을 확인하지 못했습니다.',server_shutdown:'서버가 재시작되거나 종료됐습니다.',user_closed:'사용자가 집중창을 닫았습니다.',focus_answer_unavailable:'답을 만들지 못했어요. 잠시 후 다시 질문해 주세요.',focus_busy:'앞선 질문을 처리하고 있습니다.',focus_model_unavailable:'선택한 답변 모델을 지금 쓸 수 없어요. 노바 설정에서 모델을 다시 골라 주세요.',focus_model_request_invalid:'모델 요청이 올바르지 않아 답을 만들지 못했어요. 잠시 후 다시 질문해 주세요.',focus_model_provider_not_configured:'답변 모델 제공자가 설정되지 않았어요. 노바 설정을 확인해 주세요.'};
  CLOSE_REASONS.session_changed='연결 세션이 바뀌었습니다.';
  // Fold fallback reasons always use a Korean label, including unknown codes.
  const FALLBACK_REASONS={fixed_model_unselectable:'저장된 모델을 지금 선택할 수 없음',model_unavailable:'선택한 모델을 지금 쓸 수 없음',provider_not_configured:'답변 모델 제공자 미설정',backend_timeout:'모델 응답 시간 초과',backend_unavailable:'모델 백엔드 연결 실패'};
  const reasonCode=value=>/^[a-z][a-z0-9_]{0,63}$/.test(value||'')?value:'unknown';
  const closeReasonText=value=>Object.prototype.hasOwnProperty.call(CLOSE_REASONS,reasonCode(value))?CLOSE_REASONS[reasonCode(value)]:'요청을 완료하지 못했습니다. 잠시 후 다시 말씀해 주세요.';
  function decode(raw){
    if(raw==null)return null;
    if(typeof raw!=='object'||typeof raw.active!=='boolean'||!PHASES.has(raw.phase)||!Number.isSafeInteger(raw.stateVersion)||raw.stateVersion<0)throw Error('invalid_focus');
    for(const field of ['serverInstanceId','activationId','turnId'])if(typeof raw[field]!=='string'||raw[field].length>128)throw Error('invalid_focus');
    for(const [field,max] of [['draftText',2000],['questionText',2000],['answerText',8000]])if(typeof raw[field]!=='string'||Array.from(raw[field]).length>max)throw Error('invalid_focus');
    if(!Number.isSafeInteger(raw.answerVersion)||raw.answerVersion<0||!Number.isFinite(raw.idleRemainingMs)||raw.idleRemainingMs<0)throw Error('invalid_focus');
    if(raw.renderTarget!=null&&!['lens','fold'].includes(raw.renderTarget))throw Error('invalid_focus');
    if(raw.renderReceiptTicket!=null&&raw.renderReceiptTicket!==''&&!/^[a-f0-9]{64}$/.test(raw.renderReceiptTicket))throw Error('invalid_focus');
    for(const field of ['answerTruncated','hasMoreOnFold'])if(raw[field]!=null&&typeof raw[field]!=='boolean')throw Error('invalid_focus');
    if(raw.failedQuestionText!=null&&(typeof raw.failedQuestionText!=='string'||Array.from(raw.failedQuestionText).length>2000))throw Error('invalid_focus');
    if(raw.failedQuestionRetryable!=null&&typeof raw.failedQuestionRetryable!=='boolean')throw Error('invalid_focus');
    if(raw.isFallback!=null&&typeof raw.isFallback!=='boolean')throw Error('invalid_focus');
    const selectionMode=raw.requestedSelectionMode;
    const validModel=value=>typeof value==='string'&&value.length<=180&&/^[a-zA-Z0-9][a-zA-Z0-9._/:+-]*$/.test(value);
    if(selectionMode!=null&&!['AUTO','FIXED'].includes(selectionMode))throw Error('invalid_focus');
    if(selectionMode==='FIXED'&&!validModel(raw.requestedModel))throw Error('invalid_focus');
    if(selectionMode==='AUTO'&&raw.requestedModel!=null&&!validModel(raw.requestedModel))throw Error('invalid_focus');
    if(raw.isFallback===true){
      const autoUnspecified=selectionMode==='AUTO'&&raw.requestedModel==null;
      if(!validModel(raw.effectiveModel)||(!autoUnspecified&&!validModel(raw.requestedModel))||(autoUnspecified&&!validModel(raw.effectiveRoute)))throw Error('invalid_focus');
      if(!/^[a-z][a-z0-9_]{0,63}$/.test(raw.fallbackReasonCode||'')||!(raw.originalError==null||/^[A-Za-z][A-Za-z0-9_]{0,63}$/.test(raw.originalError)))throw Error('invalid_focus');
    }
    if(raw.grounding!=null){
      const value=raw.grounding;
      if(raw.renderTarget!=='fold'||typeof value.originalText!=='string'||!value.originalText||typeof value.model!=='string'
        ||!value.metadata||typeof value.metadata.searchEntryPoint?.renderedContent!=='string')throw Error('invalid_focus_grounding');
    }
    return {...raw,renderReceiptTicket:raw.renderReceiptTicket||null,presentation:Flow.settings(raw.presentation)};
  }
  const NO_BODY='표시할 답변 본문이 없습니다.';
  const urlFreeText=Flow.urlFreeText;
  // Display-only Markdown nodes; source text, code contents and protocol identities stay intact.
  function readableAnswer(text){
    if(!Markdown?.lexer)return urlFreeText(text).trim();
    const inline=tokens=>(tokens||[]).map(node=>{
      if(node.type==='br')return '\n';
      if(node.type==='codespan')return urlFreeText(node.text,'[주소 생략]');
      if(node.type==='escape')return node.text;
      if(node.tokens)return inline(node.tokens);
      return urlFreeText(node.text||node.raw||'');
    }).join('');
    const blocks=tokens=>(tokens||[]).map(node=>{
      if(['space','hr','def'].includes(node.type))return '';
      if(node.type==='code')return urlFreeText(node.text||'','[주소 생략]');
      if(node.type==='html')return urlFreeText(node.text||'');
      if(node.type==='list')return node.items.map(item=>blocks(item.tokens)).join('\n');
      if(node.type==='blockquote')return blocks(node.tokens);
      if(node.type==='table')return [node.header,...node.rows].map(row=>row.map(cell=>inline(cell.tokens)).join(' | ')).join('\n');
      return node.tokens?inline(node.tokens):node.text||'';
    }).filter(text=>text!=='').join('\n');
    return blocks(Markdown.lexer(text,{gfm:true})).trim();
  }
  // An initial unfinished prose sentence is distinguishable from code and plain literal stars.
  // Keep ambiguous fragments/operators literal; public text is not generally Markdown-parsed.
  function unfinishedProseOpening(text){
    if(!text.startsWith('**')||!Markdown?.lexer)return '';
    const block=Markdown.lexer(text,{gfm:true})[0],node=block?.tokens?.[0];
    if(block?.type!=='paragraph'||node?.type!=='text')return '';
    const match=/^\*\*([\p{L}\p{M}][\p{L}\p{M} \t,;:…]*[.!?。！？])(?=\s|$)/u.exec(node.raw);
    if(!match)return '';
    const prose=match[1];
    return /\p{Script=Hangul}/u.test(prose)||/^[A-Za-z][A-Za-z ,;:…]* [A-Za-z][A-Za-z ,;:…]*[.!?]$/.test(prose)?prose:'';
  }
  function createProjection(options){
    const host=options.host||globalThis,doc=options.document||host.document,panel=options.panel;
    let current=null,server='',version=-1,paused=false,awaitingFresh=false,disposed=false;
    let groundedKey='',groundedHost=null,groundedHasBody=false;
    const rawPartialKeys=new Set();
    const proseKeys=new Set();
    const retiredScopes=new Set(),scopeKey=value=>JSON.stringify([value.serverInstanceId,value.activationId]);
    const keepalive=options.target==='fold';
    let closeTimer=null,terminalKey='',terminalVisible=false,dismissedActivation='',lastDiagnostic='',scopeEndedActive=false;
    let fallbackStatus=options.fallbackStatus||null;
    // 폴드 보드는 끝난 턴을 "Q: 질문 / A: 답변" 줄로 오래된 순서대로 보관한다(최신이 아래).
    // 렌즈 경로·영수증 계약은 그대로 두고, 생략 없는 스크롤 로그로만 페이지한다.
    const turns=[];
    let turnsEl=null,shownTurnId='',shownText='';
    function turnLimit(){const value=current?.presentation?.conversationTurns;return Number.isSafeInteger(value)?Math.max(1,Math.min(10,value)):3;}
    function renderTurns(){
      if(options.target!=='fold')return;
      const anchor=options.question||options.answer,parent=anchor?.parentNode||anchor?.parentElement||(typeof options.panel?.insertBefore==='function'?options.panel:null);
      if(!turnsEl){
        if(!turns.length||!doc?.createElement||typeof parent?.insertBefore!=='function')return;
        turnsEl=doc.createElement('div');turnsEl.className='nova-focus-turns';
        if(turnsEl.style){turnsEl.style.whiteSpace='pre-wrap';turnsEl.style.overflowWrap='anywhere';turnsEl.style.color='#a8adb3';turnsEl.style.fontSize='16px';turnsEl.style.lineHeight='1.45';}
        try{parent.insertBefore(turnsEl,anchor);}catch{turnsEl=null;return;}
      }
      turnsEl.textContent=turns.slice(-turnLimit()).map(turn=>'Q: '+turn.q+'\nA: '+turn.a).join('\n\n');
      turnsEl.hidden=!turns.length;
    }
    function archiveTurn(prev){
      if(options.target!=='fold'||!prev?.turnId)return;
      const q=(prev.questionText||'').trim(),a=shownTurnId===prev.turnId?shownText:'';
      if(!q&&!a)return;
      turns.push({q,a});while(turns.length>10)turns.shift();
      renderTurns();
    }
    function clearTurns(){turns.length=0;renderTurns();}
    const waitingReasons={output_lost:'출력 연결을 기다립니다.',producer_reclaimed:'기기를 다시 연결하고 있습니다.',presentation_unconfirmed:'마지막 답변을 유지하며 표시 확인을 기다립니다.',idle_timeout:'다음 질문을 기다립니다.',wake_no_question:'질문을 말씀해 주세요.',input_unconfirmed:'발화를 확정하지 못했습니다. 다시 말씀해 주세요.',generation_timeout:'답변 요청 시간이 끝났습니다. 다시 질문해 주세요.',focus_next_question_full:'대기 질문이 가득 찼습니다. 답변 뒤 다시 말씀해 주세요.',focus_question_already_queued:'이미 접수된 질문은 대기 순서대로 처리합니다.'};
    function reasonText(code){
      const label=options.reasonText?.(code);
      return typeof label==='string'&&label!==code&&!/[a-z][a-z0-9]*(?:_[a-z0-9]+)+|https?:\/\/|www\./i.test(label)?label:closeReasonText(code);
    }
    function clearQuestion(){if(options.question){options.question.textContent='';if(options.question.dataset)delete options.question.dataset.turnId;}}
    // 렌즈 UI는 스크롤 입력에 의존하지 않는다: 잘리는 내용은 '…' 표시를 남겨 조용히 숨기지 않는다.
    function paintFitted(el,text,tail){
      if(!el)return;el.textContent=text||'';
      if(typeof el.scrollHeight!=='number'||!(el.clientHeight>0)||el.scrollHeight<=el.clientHeight)return;
      const arr=[...String(text||'')];let lo=0,hi=arr.length,best='';
      while(lo<=hi){const mid=(lo+hi)>>1,cand=tail?'…'+arr.slice(arr.length-mid).join(''):arr.slice(0,mid).join('')+'…';
        el.textContent=cand;if(el.scrollHeight<=el.clientHeight){best=cand;lo=mid+1;}else hi=mid-1;}
      el.textContent=best||'…';
    }
    function renderFallback(next){
      const visible=keepalive&&next?.active&&next.isFallback===true&&!!next.answerText&&next.answerComplete!==false;
      if(visible&&!fallbackStatus&&doc?.createElement&&panel?.append){
        fallbackStatus=doc.createElement('div');fallbackStatus.setAttribute?.('role','status');
        Object.assign(fallbackStatus.style,{padding:'8px',border:'1px solid #d69e2e',background:'#44351c',color:'#fff3cd'});panel.append(fallbackStatus);
      }
      if(fallbackStatus){
        const requested=next?.requestedSelectionMode==='AUTO'&&next?.requestedModel==null?'자동 모델 선택':'요청 모델 '+next?.requestedModel;
        const reason=Object.prototype.hasOwnProperty.call(FALLBACK_REASONS,next?.fallbackReasonCode)?FALLBACK_REASONS[next.fallbackReasonCode]:'모델 응답 확인 필요';
        fallbackStatus.hidden=!visible;fallbackStatus.textContent=visible?urlFreeText(requested,'[주소 생략]')+' 실패 ('+reason+') · 대체 모델 '+urlFreeText(next.effectiveModel,'[주소 생략]')+'로 응답했습니다.':'';
      }
    }
    function cancelClose(){if(closeTimer!==null)host.clearTimeout?.(closeTimer);closeTimer=null;terminalVisible=false;}
    function diagnostic(cause,hidden=false){
      const key=cause+':'+hidden;if(key===lastDiagnostic)return;lastDiagnostic=key;
      options.diagnostic?.(hidden?'hide_cause':'focus_visibility',{cause,hidden,stateVersion:current?.stateVersion||0,phase:current?.phase||'OFF'});
    }
    function dismiss(){
      clearQuestion();rawPartialKeys.clear();proseKeys.clear();
      renderFallback(null);dismissedActivation=current?.activationId||'';scopeEndedActive=false;cancelClose();clearGrounding();flow.accept(null);clearReceipts();clearTurns();
      if(panel)panel.hidden=true;
    }
    function contractError(){
      if(options.target==='lens'&&options.status)options.status.hidden=false;
      options.diagnostic?.('focus_contract',{});diagnostic('contract');awaitingFresh=true;stopReceiptRetry();flow.pause();
      if(keepalive&&terminalKey){if(panel)panel.hidden=!terminalVisible;return false;}
      if(panel)panel.hidden=!current?.active||dismissedActivation===current.activationId||(!keepalive&&!connectedState);
      if(keepalive&&current?.active&&options.status)options.status.textContent='노바 · 표시 오류 · 다시 시도';
      return !!current?.active;
    }
    let connectedState=true;
    const receipts=new Map();
    let receiptTimer=null,receiptDelay=500;
    const sameOutput=(a,b)=>!!a&&!!b&&['serverInstanceId','activationId','turnId','answerVersion','renderReceiptTicket'].every(key=>a[key]===b[key]);
    function stopReceiptRetry(){if(receiptTimer!==null)host.clearTimeout?.(receiptTimer);receiptTimer=null;}
    function clearReceipts(){stopReceiptRetry();receipts.clear();receiptDelay=500;}
    const currentReceipt=entry=>!disposed&&!awaitingFresh&&connectedState&&!doc?.hidden&&current?.active&&current.renderTarget===options.target&&dismissedActivation!==current.activationId&&sameOutput(entry.detail,current);
    function retryReceipts(){
      const pending=[...receipts.values()].filter(entry=>!entry.done&&currentReceipt(entry));
      if(!pending.length){stopReceiptRetry();receiptDelay=500;return;}
      if(receiptTimer!==null||pending.some(entry=>entry.sending)||typeof options.receipt!=='function')return;
      // Retry the actual render events with bounded backoff; time never acknowledges output.
      receiptTimer=host.setTimeout?.(()=>{
        receiptTimer=null;receiptDelay=Math.min(receiptDelay*2,8000);
        for(const entry of receipts.values())if(!entry.done)entry.attempts=0;
        void flush();
      },receiptDelay)??null;
    }
    async function flush(){
      for(const [key,entry] of receipts){
        if(entry.sending||entry.done||entry.attempts>=2||!currentReceipt(entry))continue;
        if(entry.name==='presentation_done'&&[...receipts.values()].some(first=>first.name==='first_visible'&&!first.done&&sameOutput(first.detail,entry.detail)))continue;
        entry.sending=true;entry.attempts++;
        try{
          await options.receipt?.(entry.name,entry.detail);
          if(!disposed&&receipts.get(key)===entry&&sameOutput(entry.detail,current))entry.done=true;
        }catch{}finally{entry.sending=false;}
      }
      retryReceipts();
    }
    // Lens-only link syntax projection; keep labels and literal code/operators intact.
    function emptyLensLinks(text){
      if(!Markdown?.lexer)return text;
      const project=(raw,tokens)=>{
        let offset=0,out='';
        for(const node of tokens||[]){
          if(typeof node.raw!=='string')continue;
          const start=raw.indexOf(node.raw,offset);if(start<0)continue;
          out+=raw.slice(offset,start);
          out+=node.type==='link'&&node.href===''?node.text:
            ['code','codespan','html','image'].includes(node.type)?node.raw:
            node.tokens?project(node.raw,node.tokens):node.items?project(node.raw,node.items):node.raw;
          offset=start+node.raw.length;
        }
        return out+raw.slice(offset);
      };
      return project(text,Markdown.lexer(text,{gfm:true}));
    }
    function displaySnapshot(next){
      if(!next.answerText)return next;
      const key=[next.serverInstanceId,next.activationId,next.turnId,next.answerVersion].join('/');
      const alreadyPartial=rawPartialKeys.has(key);
      if(next.answerComplete===false){rawPartialKeys.add(key);while(rawPartialKeys.size>32)rawPartialKeys.delete(rawPartialKeys.values().next().value);}
      // Preserve wire prefix identity; Flow.publicText alone projects private text.
      let text=rawPartialKeys.has(key)?next.answerText:urlFreeText(next.answerText);
      if(options.target==='lens'&&!rawPartialKeys.has(key))text=emptyLensLinks(text);
      // Once an ambiguous raw partial has been shown, its prefix must stay byte-stable.
      if(!proseKeys.has(key)&&!alreadyPartial&&unfinishedProseOpening(text)){proseKeys.add(key);while(proseKeys.size>32)proseKeys.delete(proseKeys.values().next().value);}
      if(proseKeys.has(key)&&text.startsWith('**')){
        const first=Markdown.lexer(text,{gfm:true})[0]?.tokens?.[0];
        // Strong tokens can close at a power operator. Require the whole enclosed prose boundary.
        const enclosed=first?.type==='strong'?first.raw.slice(0,-2):'';
        const closer=enclosed&&unfinishedProseOpening(enclosed)===enclosed.slice(2);
        text=closer?text.slice(2,first.raw.length-2)+text.slice(first.raw.length):text.slice(2);
      }
      return text.trim()?{...next,answerText:text}:null;
    }
    function missingBody(invalid=false){
      if(options.target==='lens'&&options.status)options.status.hidden=false;
      flow.accept(null);clearReceipts();
      const text=invalid?'답변 표시 형식을 확인할 수 없습니다.':NO_BODY,row=options.answer?.lastElementChild;
      if(row)row.textContent=text;else if(options.answer)options.answer.textContent=text;
      if(options.status)options.status.textContent=invalid?'노바 · 표시 오류':'노바 · 답변 본문 없음';
      return true;
    }
    function makeFlow(){return Flow.createFlow({host,element:options.answer,retainAfterPresentation:true,requestFrame:options.requestFrame,cancelFrame:options.cancelFrame,fitsLine:options.fitsLine,onEvent(name,detail){
      // The ticket is passed only to the receipt request, never to diagnostics.
      options.diagnostic?.(name,{answerVersion:detail.answerVersion,mode:detail.mode});
      if((name==='first_visible'||name==='presentation_done')&&current?.renderTarget===options.target&&detail.renderReceiptTicket){
        const key=[detail.activationId,detail.turnId,detail.answerVersion,name].join('/');
        if(!receipts.has(key))receipts.set(key,{name,detail,attempts:0,sending:false,done:false});
        while(receipts.size>4)receipts.delete(receipts.keys().next().value);void flush();
      }
    }});}
    let flow=makeFlow();
    function reset(){
      clearQuestion();rawPartialKeys.clear();
      scopeEndedActive=scopeEndedActive||!!current?.active&&dismissedActivation!==current.activationId;
      renderFallback(null);cancelClose();clearGrounding();clearReceipts();clearTurns();flow.dispose();flow=makeFlow();
      current=null;server='';version=-1;terminalKey='';dismissedActivation='';lastDiagnostic='';awaitingFresh=true;
      if(panel)panel.hidden=true;if(options.draft)options.draft.textContent='';if(options.status)options.status.textContent='';
    }
    function clearGrounding(){if(groundedHost)groundedHost.remove();groundedHost=null;groundedKey='';groundedHasBody=false;if(options.answer?.style)options.answer.style.overflow='';}
    function renderGrounding(next){
      const key=[next.serverInstanceId,next.activationId,next.turnId,next.answerVersion].join('/');
      if(groundedKey===key){if(groundedHasBody)groundingReceipts(next);return true;}
      if(!options.answer||!doc?.createElement)return false;
      const html=next.grounding.metadata.searchEntryPoint.renderedContent;
      const template=doc.createElement('template');template.innerHTML=html;
      const allowed=new Set(['DIV','SPAN','STYLE','A','SVG','PATH','P','BR','G','CIRCLE']);
      for(const element of template.content.querySelectorAll('*')){
        if(!allowed.has(element.tagName.toUpperCase()))return false;
        for(const attr of element.attributes){
          const name=attr.name.toLowerCase();if(name.startsWith('on')||['src','srcdoc','action','formaction','xlink:href'].includes(name))return false;
          if(name==='href')try{const url=new URL(attr.value);if(element.tagName.toUpperCase()!=='A'||url.protocol!=='https:'||url.username||url.password)return false;}catch{return false;}
          if(name==='style'&&unsafeStyle(attr.value))return false;
        }
        if(element.tagName.toUpperCase()==='STYLE'&&unsafeStyle(element.textContent))return false;
      }
      // Legacy grounded payloads retain validation, but do not publish provider/source nodes.
      const seen=new Set();
      for(const support of next.grounding.metadata.groundingSupports||[])for(const index of support.groundingChunkIndices||[]){
        if(seen.has(index))continue;seen.add(index);
        const source=next.grounding.metadata.groundingChunks?.[index]?.web;
        if(!source||typeof source.uri!=='string')return false;
        let url;try{url=new URL(source.uri);}catch{return false;}
        if(url.protocol!=='https:'||url.username||url.password)return false;

      }
      const legacyEnvelope=next.answerText.trimStart().startsWith('## 검색 결과 요약\n');
      const body=legacyEnvelope?'':Flow.publicText(readableAnswer(next.answerText));
      clearGrounding();flow.accept(null);
      const block=doc.createElement('div'),text=doc.createElement('div');text.textContent=body||NO_BODY;
      block.append(text);options.answer.replaceChildren(block);options.answer.style.overflow='auto';
      groundedHost=block;groundedKey=key;groundedHasBody=!!body;
      shownTurnId=next.turnId;shownText=body;
      if(body)groundingReceipts(next);return true;
    }
    function groundingReceipts(next){
      if(next.renderReceiptTicket&&!doc.hidden){
        for(const name of ['first_visible','presentation_done']){
          const receiptKey=[next.activationId,next.turnId,next.answerVersion,name].join('/');
          if(!receipts.has(receiptKey))receipts.set(receiptKey,{name,detail:next,attempts:0,sending:false,done:false});
        }
      }
    }
    function unsafeStyle(value){return /\\|@import|url\s*\(|expression\s*\(|behavior\s*:|position\s*:\s*fixed/i.test(value);}
    function update(raw,connected=true,connection='RECONNECTING'){
      if(disposed)return false;
      const reconnected=!connectedState&&connected;connectedState=connected;
      if(!connected)stopReceiptRetry();
      let next;try{next=decode(raw);}catch{return contractError();}
      if(keepalive&&!next&&current?.active){
        if(connected)return contractError();
        next=current;
      }
      if(next&&server===next.serverInstanceId&&next.stateVersion<version)return !!current?.active;
      // Reject a retired request scope before its version can poison fresh polls.
      if(next&&retiredScopes.has(scopeKey(next)))return !!current?.active;
      if(next&&current&&scopeKey(next)!==scopeKey(current)){
        retiredScopes.add(scopeKey(current));if(retiredScopes.size>32)retiredScopes.delete(retiredScopes.values().next().value);
        clearTurns();
      }
      if(next){server=next.serverInstanceId;version=next.stateVersion;}
      if(keepalive&&!next?.active&&!next?.reason&&terminalKey){current=next||current;if(panel)panel.hidden=!terminalVisible;return false;}
      const wasActive=!!current?.active||scopeEndedActive;if(next)scopeEndedActive=false;
      if(!sameOutput(current,next))clearReceipts();
      if(reconnected){stopReceiptRetry();receiptDelay=500;for(const entry of receipts.values())if(!entry.done)entry.attempts=0;}
      const previous=current;current=next;renderFallback(next);
      const newTurn=previous&&next&&scopeKey(previous)===scopeKey(next)&&previous.turnId!==next.turnId;
      if(newTurn)archiveTurn(previous);
      if(options.target==='lens'){
        const quiet=!!next?.active&&connected&&['ANSWER_READY','PRESENTING','WAITING'].includes(next.phase)&&!!next.answerText&&(!next.reason||(next.phase==='WAITING'&&next.reason==='idle_timeout'))&&!next.failedQuestionText&&!next.hasMoreOnFold&&!next.answerTruncated;
        for(const el of [options.status,options.question,options.draft])if(el)el.hidden=quiet;
      }
      if(!next?.active)clearQuestion();
      if(keepalive&&next?.activationId&&dismissedActivation===next.activationId){if(panel)panel.hidden=true;return false;}
      if(keepalive&&!next?.active&&next?.reason&&(wasActive||terminalKey)){
        clearGrounding();flow.accept(null);clearReceipts();
        const cause='server_inactive:'+reasonCode(next.reason),key=[server,next.activationId,cause].join('/');
        if(key!==terminalKey){
          cancelClose();terminalKey=key;terminalVisible=true;
          if(options.status)options.status.textContent='노바 종료됨 · '+reasonText(reasonCode(next.reason));
          diagnostic(cause);
          if(!options.keepClosed?.())closeTimer=host.setTimeout?.(()=>{closeTimer=null;terminalVisible=false;if(panel)panel.hidden=true;diagnostic(cause,true);},4000)??null;
        }
        if(panel)panel.hidden=!terminalVisible;
        return false;
      }
      if(next?.active){cancelClose();terminalKey='';dismissedActivation='';}
      if(panel)panel.hidden=!next?.active||!connected;
      if(!next?.active){clearQuestion();clearGrounding();flow.accept(null);clearReceipts();return false;}
      if(options.status)options.status.textContent='노바 · '+(LABELS[next.phase]||'대화 중')+(next.grounding?' · 검색 근거':next.hasMoreOnFold?' · 긴 응답 일부 표시':'');
      if(options.question){
        if(keepalive){
          // 폴드 질문 줄은 max-height+overflow:auto라 잘리지 않게 원문을 두고 스크롤로 읽는다.
          if(options.question.textContent!==(next.questionText||''))options.question.scrollTop=0;
          options.question.textContent=next.questionText||'';
        }else paintFitted(options.question,next.questionText,false);
        options.question.dataset&&(options.question.dataset.turnId=next.turnId);
      }
      // A new turn anchors the board's latest position; identical polls never rewind user scroll.
      if(newTurn&&options.target==='fold'&&typeof options.question?.scrollIntoView==='function')options.question.scrollIntoView({block:'start'});
      if(options.draft){paintFitted(options.draft,options.question?next.draftText:next.draftText||next.questionText,true);options.draft.scrollTop=options.draft.scrollHeight;}
      if(next.reason&&options.status){
        const code=reasonCode(next.reason);options.status.textContent+=' · '+(Object.prototype.hasOwnProperty.call(waitingReasons,code)?waitingReasons[code]:reasonText(code));
        try{diagnostic('server_reason:'+code);}catch{} // Developer-only bounded code; the user sees the mapped explanation.
      }
      if(next.failedQuestionText&&options.status)options.status.textContent+=' · 이전 질문'+(next.failedQuestionRetryable?' (다시 질문 가능)':'')+': '+Flow.publicText(urlFreeText(next.failedQuestionText));
      if(!connected){awaitingFresh=true;flow.pause();diagnostic('not_connected:'+(/^[A-Z_]{1,32}$/.test(connection)?connection:'UNKNOWN'),!keepalive);if(keepalive){if(panel)panel.hidden=false;if(options.status)options.status.textContent='노바 · 재연결 중';}return true;}
      awaitingFresh=false;
      const outputKey=next&&[next.serverInstanceId,next.activationId,next.turnId,next.answerVersion].join('/');
      // A grounded partial follows the same queue through final completion.
      if(options.target==='fold'&&next.grounding&&next.answerComplete!==false&&!rawPartialKeys.has(outputKey)){
        if(!renderGrounding(next)){clearGrounding();flow.accept(null);if(options.answer)options.answer.textContent='검색 답변의 출처 표시를 확인할 수 없습니다.';options.diagnostic?.('focus_grounding_held',{});return true;}
        void flush();return true;
      }
      clearGrounding();
      try{
        const shown=displaySnapshot(next);
        // Formatting a nonempty body to nothing is not an empty keepalive snapshot.
        if(shown===false)return missingBody(true);
        if(!shown)return missingBody();
        if(!flow.restore(shown)&&!flow.accept(shown)){clearQuestion();return contractError();}
        if(shown.answerText){shownTurnId=next.turnId;shownText=Flow.publicText(shown.answerText,next.answerComplete!==false);}
      }catch{return contractError();}
      flow.pause(paused||!!doc?.hidden);void flush();return true;
    }
    function visibility(){if(doc?.hidden){awaitingFresh=true;stopReceiptRetry();flow.pause();}else if(!awaitingFresh)flow.pause(paused);}
    function togglePause(){paused=!paused;flow.pause(paused||awaitingFresh||!!doc?.hidden);return paused;}
    function dispose(){disposed=true;clearQuestion();rawPartialKeys.clear();renderFallback(null);cancelClose();clearGrounding();clearReceipts();clearTurns();turnsEl?.remove?.();turnsEl=null;flow.dispose();if(panel)panel.hidden=true;}
    return {update,visibility,togglePause,replay:()=>flow.replay(),dismiss,reset,dispose,isActive:()=>!!current?.active&&dismissedActivation!==current.activationId||terminalVisible};
  }
  function receiptSender(host=globalThis){
    return async function(name,detail){
      const controller=new host.AbortController(),timer=host.setTimeout(()=>controller.abort(),4000);
      try{
        const response=await host.fetch('/api/assist/display/focus/rendered',{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json','X-Display-Client':'1'},signal:controller.signal,
          body:JSON.stringify({event:name,serverInstanceId:detail.serverInstanceId,activationId:detail.activationId,turnId:detail.turnId,answerVersion:detail.answerVersion,renderReceiptTicket:detail.renderReceiptTicket})});
        if(!response.ok)throw Error('focus_receipt_unconfirmed');
      }finally{host.clearTimeout(timer);}
    };
  }
  return {decode,createProjection,receiptSender,CLOSE_REASONS,closeReasonText,FALLBACK_REASONS};
});
