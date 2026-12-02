(function(root,factory){if(typeof module==='object'&&module.exports)module.exports=factory();else root.NovaDisplayLens=factory();})(typeof globalThis!=='undefined'?globalThis:this,function(){
  const MODES=Object.freeze(['SCENE','TEXT','TRANSLATE','OBJECT','ASK']);
  const LABELS={AUTO:'자동',SCENE:'풍경',TEXT:'글자',TRANSLATE:'번역',OBJECT:'물건',ASK:'질문'};
  function nextMode(mode){return MODES[(MODES.indexOf(mode)+1)%MODES.length];}
  function createLensControl({client,storage,onChange=()=>{}}){
    let busy=false,disposed=false;
    async function cycle(){
      if(busy||disposed)return null;busy=true;
      try{
        const state=client.state,assistId=state?.assistId,epoch=state?.epoch;
        const isCurrent=()=>!disposed&&(!state||(state.assistId===assistId&&state.epoch===epoch&&state.focusProducer!==false));
        const row=await client.focusRequest('settings/read',{}, {isCurrent});
        if(disposed)return null;
        if(!isCurrent())throw Error('focus_session_stale');
        if(!Number.isSafeInteger(row?.settingsVersion)||!row.settings)throw Error('focus_contract');
        const snapshot=row.settings.snapshot||{enabled:false,source:'FOLD_REAR'};
        const mode=nextMode(snapshot.lensMode||'AUTO');
        const saved=await client.focusRequest('settings',{settingsVersion:row.settingsVersion,settings:{...row.settings,snapshot:{...snapshot,lensMode:mode}}},{isCurrent});
        if(disposed)return null;
        if(!isCurrent())throw Error('focus_session_stale');
        if(!Number.isSafeInteger(saved?.settingsVersion)||saved.settings?.snapshot?.lensMode!==mode)throw Error('focus_contract');
        try{storage?.setItem('awx.display.lensMode',mode);}catch{}
        onChange(mode);return mode;
      }finally{busy=false;}
    }
    return {cycle,dispose(){disposed=true;}};
  }
  function mount({host=globalThis,document=host.document,client}){
    const anchor=document?.getElementById('nf-snapshot-enabled');
    if(!anchor||document.getElementById('nf-lens-mode'))return {dispose(){}};
    const button=document.createElement('button');button.id='nf-lens-mode';button.type='button';button.textContent='렌즈 모드 변경';button.setAttribute('aria-label','사진 분석 렌즈 모드 변경');
    let storage;try{storage=host.localStorage;}catch{}
    const control=createLensControl({client,storage,onChange:mode=>{button.textContent='렌즈: '+LABELS[mode];}});
    button.onclick=async()=>{button.disabled=true;try{await control.cycle();}catch(error){button.textContent=error?.message==='focus_settings_conflict'?'설정 충돌 · 다시 읽기':'연결 후 렌즈 변경';}finally{button.disabled=false;}};
    anchor.parentElement.appendChild(button);
    return {dispose(){control.dispose();button.remove();}};
  }
  return {MODES,nextMode,createLensControl,mount};
});
