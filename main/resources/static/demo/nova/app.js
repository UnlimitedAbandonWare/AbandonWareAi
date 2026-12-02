(function(root, factory) {
  if(typeof module === 'object' && module.exports) module.exports = factory;
  else factory(root);
})(typeof globalThis !== 'undefined' ? globalThis : this, function(host) {
  'use strict';
  const doc = host.document, get = id => doc.getElementById(id);
  const note = get('note'), send = get('send'), save = get('save-settings');
  let csrf = '', settingsVersion = 0, disposed = false, timer, polling = false;
  const messages = {guest_quota:'이 체험의 질문 10회를 모두 사용했습니다.',guest_capacity:'현재 체험 인원이 가득 찼습니다. 잠시 뒤 새 체험을 시작하세요.',guest_session_expired:'체험 세션이 만료됐습니다. 체험 페이지를 다시 열어 주세요.',guest_demo_disabled:'지금은 게스트 체험이 꺼져 있습니다.',guest_csrf:'체험 페이지를 다시 열어 주세요.',focus_answer_unavailable:'답변을 받지 못했습니다. 질문은 자동으로 다시 보내지 않습니다.'};
  async function api(path, method = 'GET', body) {
    const response = await host.fetch('/demo/nova/'+path,{method,credentials:'same-origin',cache:'no-store',
      headers:{'Content-Type':'application/json',...(csrf?{'X-Nova-Demo-CSRF':csrf}:{})},
      ...(body===undefined?{}:{body:JSON.stringify(body)})});
    const value = await response.json().catch(()=>({}));
    if(!response.ok) { const error = new Error(messages[value.reasonCode]||'체험 요청을 처리하지 못했습니다.'); error.status=response.status; error.reasonCode=value.reasonCode; throw error; }
    return value;
  }
  async function failed(error) {
    note.textContent=error.message;
    if(error.reasonCode==='guest_session_renewed'&&!disposed){
      send.disabled=true;save.disabled=true;
      try{render(await api('session'));note.textContent='새 체험 세션을 시작했습니다. 이전 질문은 다시 보내지 않았습니다.';send.disabled=false;save.disabled=false;}
      catch(renewalError){await failed(renewalError);}
      return;
    }
    if([401,403,404,429].includes(error.status)){disposed=true;send.disabled=true;save.disabled=true;host.clearTimeout(timer);}
  }
  const projection = host.NovaFocus.createProjection({host,document:doc,target:'lens',panel:get('nova-focus'),status:get('nova-status'),draft:get('nova-draft'),question:get('nova-question'),answer:get('nova-answer'),
    receipt:(event, detail)=>api('rendered','POST',{...detail,event}).catch(error=>{failed(error);return false;}),diagnostic:()=>{}});
  function render(value) {
    if(value.csrf)csrf=value.csrf;
    settingsVersion=value.settingsVersion??settingsVersion;
    if(value.settings?.answerLengthChars) get('answer-length').value=String(value.settings.answerLengthChars);
    get('quota').textContent=`질문 ${value.questionsUsed??0} / 10 · 세션 최대 2시간`;
    projection.update(value.focus,true);
    if(value.focus?.reason && value.focus.reason !== 'none') note.textContent=messages[value.focus.reason]||host.NovaFocus.closeReasonText(value.focus.reason);
  }
  async function poll() {
    if(disposed||polling) return; polling=true;
    try { render(await api('state')); } catch(error) { failed(error); if(![401,403,404,429].includes(error.status)) disposed=true; }
    finally { polling=false; if(!disposed) timer=host.setTimeout(poll,600); }
  }
  get('question-form').addEventListener('submit',async event=>{
    event.preventDefault(); const text=get('question').value.trim(); if(!text||disposed) return;
    send.disabled=true; note.textContent='답변을 준비하고 있습니다.';
    try { render(await api('question','POST',{requestId:host.crypto.randomUUID(),text})); get('question').value=''; }
    catch(error) { await failed(error); } finally { if(!disposed)send.disabled=false; }
  });
  get('settings-form').addEventListener('submit',async event=>{
    event.preventDefault(); if(disposed)return; save.disabled=true;
    try { render(await api('settings','POST',{settingsVersion,answerLengthChars:Number(get('answer-length').value)}));note.textContent='이 게스트 체험에만 임시 저장했습니다.'; }
    catch(error){await failed(error);} finally{if(!disposed)save.disabled=false;}
  });
  get('leave').addEventListener('click',async()=>{
    disposed=true;host.clearTimeout(timer);projection.dispose();send.disabled=true;save.disabled=true;
    try{await api('session','DELETE');host.location.assign('/chat');}catch(error){failed(error);}
  });
  host.addEventListener('pagehide',()=>{disposed=true;host.clearTimeout(timer);projection.dispose();});
  api('session').then(value=>{csrf=value.csrf;render(value);send.disabled=false;save.disabled=false;note.textContent='텍스트로 질문해 보세요.';poll();}).catch(failed);
  return {api,dispose:()=>{disposed=true;host.clearTimeout(timer);projection.dispose();}};
});
