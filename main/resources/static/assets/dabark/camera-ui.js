(() => {
  'use strict';
  const $=id=>document.getElementById(id),api=window.DabarkCamera;
  if(!api)return;
  const ui={source:$('camera-source'),connect:$('camera-connect'),disconnect:$('camera-disconnect'),
    pair:$('camera-pair'),join:$('camera-join'),code:$('camera-code'),approve:$('camera-approve'),
    status:$('camera-status'),pairStatus:$('pair-status'),shot:$('camera-ask'),voice:$('camera-voice'),
    cancel:$('camera-cancel'),scenario:$('camera-scenario'),answer:$('camera-answer'),
    replay:$('camera-replay'),stop:$('camera-stop')};
  let session=null,connected=false,busy=false,peerCapture=false,mic=null,latest='',utterance=null,codeTimer=null;
  function nativeBusy(){return $('listen').textContent==='듣기 끝내기'||$('chat-status').textContent==='답변을 기다리고 있습니다…';}
  function lockNative(locked){
    $('native-controls').disabled=locked;
  }
  function render(){
    ui.source.disabled=!!session;ui.connect.disabled=!!session;ui.disconnect.disabled=!session;
    ui.shot.disabled=!connected||busy||peerCapture;ui.voice.disabled=!connected||(busy||peerCapture)&&!mic;
    ui.voice.textContent=mic?'사진 질문 듣기 끝내기':'사진 질문 말하기';
    ui.cancel.disabled=!busy&&!peerCapture;ui.pair.disabled=!connected||busy||peerCapture;ui.join.disabled=!!session;
    ui.approve.disabled=!session||busy;ui.scenario.disabled=busy;
    ui.replay.disabled=!latest||busy||peerCapture;ui.stop.disabled=!utterance;lockNative(busy||peerCapture);
  }
  function stopSpeech(){utterance=null;window.speechSynthesis?.cancel();render();}
  function stopMic(){const old=mic;mic=null;if(old){clearTimeout(old.timer);void old.engine.cancel();}}
  function speak(text){
    const synth=window.speechSynthesis;if(!synth||!window.SpeechSynthesisUtterance)return;
    const lang=/\p{Script=Hangul}/u.test(text)?'ko':'en';
    const voices=synth.getVoices().filter(v=>v.localService===true);
    const voice=voices.find(v=>v.lang.toLowerCase().startsWith(lang))||voices[0];
    if(!voice){ui.status.textContent='기기 음성을 설치한 뒤 사진 답변을 다시 들어보세요.';return;}
    stopSpeech();synth.cancel();const item=new SpeechSynthesisUtterance(text);item.voice=voice;item.lang=voice.lang;
    utterance=item;item.onend=item.onerror=()=>{if(utterance===item){utterance=null;render();}};
    render();try{synth.speak(item);}catch{utterance=null;render();}
  }
  function failure(error){
    stopMic();busy=peerCapture=false;connected=connected&&!!session;
    ui.status.textContent=[401,403].includes(error?.status)?'카메라 연결 권한을 확인하세요. 요청을 다시 보내지 않았습니다. 연결을 끄고 서비스 로그인 상태를 확인하세요.':error?.status===429
      ?'카메라 요청 한도에 도달했습니다. 요청을 다시 보내지 않았습니다. 음성 대화를 이용하세요.'
      :error?.message==='camera_question_length'?'질문을 조금 줄인 뒤 다시 촬영해 주세요.'
      :error?.message==='camera_answer_timeout'?'사진 답변 완료 여부를 확인하지 못했습니다. 같은 질문을 자동으로 다시 보내지 않았습니다.'
      :'카메라 연결 또는 촬영을 완료하지 못했습니다. 음성 대화를 이용할 수 있습니다.';
    render();
  }
  function makeSession(){
    const source=ui.source.value;
    const snapshotter=window.DisplaySnapshot?.createSnapshotter({navigator:window.navigator,document});
    const own=api.createSession({source,snapshotter,canCapture:()=>!nativeBusy()&&!mic,onState:state=>{
      if(session!==own)return;
      if(state.confirmation)ui.pairStatus.textContent='두 기기에 확인 번호 '+state.confirmation+'가 같은지 확인한 뒤, 번호를 만든 기기에서 연결 승인하세요.';
      if(state.phase==='READY')connected=true;
      if(state.phase==='CAPTURING'){peerCapture=true;ui.status.textContent='연결된 카메라에서 동시에 사진을 요청했습니다. 이 기기의 사진을 확인 중입니다…';}
      if(state.phase==='CAPTURED'){peerCapture=false;ui.status.textContent='이 기기의 사진이 접수됐습니다. 사용 가능한 사진으로 답변을 준비합니다…';}
      if(state.phase==='SOURCE_UNAVAILABLE'){peerCapture=false;ui.status.textContent='이 기기의 사진을 사용하지 못했습니다. 다른 기기의 사진으로 계속합니다.';}
      if(state.phase==='CAPTURE_CANCELLED'){peerCapture=false;if(!mic)busy=false;ui.status.textContent='촬영 요청이 바뀌어 사진을 중지했습니다. 늦은 사진은 사용하지 않습니다.';}
      if(['BLOCKED','SESSION_CHANGED','ERROR'].includes(state.phase)){connected=false;stopMic();busy=peerCapture=false;if(state.phase==='BLOCKED')failure({status:state.status});}
      render();
    },onAnswer:text=>{
      if(session!==own)return;busy=false;latest=text;ui.answer.textContent=text;ui.answer.hidden=false;
      ui.status.textContent='사진 답변을 받았습니다.';render();if($('voice-toggle').getAttribute('aria-pressed')==='true')speak(text);
    },onFallback:()=>{
      if(session!==own)return;busy=false;ui.status.textContent='두 카메라에서 사용할 사진을 받지 못했습니다. 음성 대화로 전환했습니다. 아래 말하기를 눌러 질문하세요.';
      render();$('listen').focus();
    },onError:e=>{if(session===own)failure(e);}});
    session=own;return own;
  }
  async function connect(join=false){
    if(session||nativeBusy())return;const code=ui.code.value.trim();
    if(join&&!/^\d{6}$/.test(code)){ui.pairStatus.textContent='다른 기기에 표시된 연결 번호 여섯 자리를 입력하세요.';return;}
    busy=true;render();const own=makeSession();render();
    try{if(join){await own.join(code);ui.code.value='';}else await own.connect();
      if(session!==own)return;busy=false;ui.status.textContent='카메라 대기를 켰습니다. 사진으로 묻기를 누를 때만 촬영합니다.';render();
    }catch(e){if(session===own){connected=false;failure(e);}}
  }
  async function askPhoto(raw){
    if(!session||!connected||nativeBusy())return;
    stopSpeech();latest='';ui.answer.textContent='';ui.answer.hidden=true;busy=true;render();
    const own=session,text=String(raw||'').trim()||'지금 사진에 보이는 내용을 간단히 설명해 주세요.';
    ui.status.textContent='두 기기에 사진을 요청합니다. 응답하지 않는 카메라는 제외합니다…';
    try{await own.ask(text,ui.scenario.value);}catch(e){if(session===own)failure(e);}
  }
  async function finishMic(current){
    if(mic!==current||current.finishing)return;current.finishing=true;clearTimeout(current.timer);
    try{const text=await current.engine.finish();if(mic!==current)return;mic=null;$('question').value=text;await askPhoto(text);}
    catch(e){if(mic===current){mic=null;failure(e);}}
  }
  ui.voice.addEventListener('click',async()=>{
    if(mic){void finishMic(mic);return;}
    if(busy||!connected||nativeBusy()||!window.DabarkVoiceInput?.supported())return;
    stopSpeech();const current={};mic=current;busy=true;render();
    current.engine=window.DabarkVoiceInput.create(state=>{
      if(mic===current&&state.phase==='ERROR'){mic=null;clearTimeout(current.timer);void current.engine.cancel();failure(Error('camera_voice_failed'));}
    });
    // A permission prompt may never settle. Cancellation invalidates this session first.
    current.timer=setTimeout(()=>{if(mic!==current)return;mic=null;void current.engine.cancel();failure(Error('camera_voice_timeout'));},12000);
    try{const ok=await current.engine.start();if(mic!==current)return;
      clearTimeout(current.timer);if(!ok){mic=null;failure(Error('camera_voice_failed'));return;}
      current.timer=setTimeout(()=>void finishMic(current),9500);ui.status.textContent='사진에 대해 질문하세요. 다 말한 뒤 사진 질문 듣기 끝내기를 누르세요.';
    }catch(e){if(mic===current){mic=null;clearTimeout(current.timer);void current.engine.cancel();failure(e);}}
  });
  function cancel(){
    stopMic();session?.cancel();busy=peerCapture=false;stopSpeech();ui.status.textContent='사진 요청을 중지했습니다. 늦게 도착한 사진은 사용하지 않습니다.';render();
  }
  function disconnect(){
    cancel();const old=session;session=null;old?.dispose();connected=false;clearTimeout(codeTimer);
    ui.code.value='';ui.pairStatus.textContent='';ui.status.textContent='카메라 대기를 껐습니다. 음성 대화는 계속 사용할 수 있습니다.';render();
  }
  ui.connect.addEventListener('click',()=>void connect());ui.join.addEventListener('click',()=>void connect(true));
  ui.disconnect.addEventListener('click',disconnect);ui.shot.addEventListener('click',()=>void askPhoto($('question').value));
  ui.cancel.addEventListener('click',cancel);ui.stop.addEventListener('click',stopSpeech);ui.replay.addEventListener('click',()=>speak(latest));
  ui.pair.addEventListener('click',async()=>{
    const own=session;try{const code=await own.pair();if(session!==own)return;
      ui.pairStatus.textContent='연결 번호 '+code.code+' · 다른 기기에서 다바크를 열고 번호를 입력하세요.';
      clearTimeout(codeTimer);codeTimer=setTimeout(()=>{ui.pairStatus.textContent='연결 번호가 만료됐습니다.';},Math.min(120000,code.validForMs));
    }catch(e){if(session===own)failure(e);}
  });
  ui.approve.addEventListener('click',()=>{const own=session;void own?.approve().catch(e=>{if(session===own)failure(e);});});
  for(const id of ['question-form','listen','token-form'])$(id).addEventListener(id.endsWith('form')?'submit':'click',event=>{
    if(busy||peerCapture){event.preventDefault();event.stopImmediatePropagation();}else stopSpeech();
  },true);
  document.addEventListener('visibilitychange',()=>{if(document.hidden)disconnect();});
  window.addEventListener('pagehide',()=>{disconnect();latest='';ui.answer.textContent='';ui.answer.hidden=true;});
  render();
})();
