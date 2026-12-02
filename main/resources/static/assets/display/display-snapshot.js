(function(root,factory){if(typeof module==='object'&&module.exports)module.exports=factory();else root.DisplaySnapshot=factory();})(typeof globalThis!=='undefined'?globalThis:this,function(){
  'use strict';
  // 확정 질문마다 새 프레임 한 장을 만든다. 기본은 단발 촬영 후 즉시 해제다.
  // 명시적 카메라 모드만 소유 스트림을 다음 질문까지 유지하며 대기 중 촬영·업로드하지 않는다.
  // stop()과 음성 모드 전환은 진행 중 job과 대기 중 소유 스트림을 즉시 종료한다.
  // 마이크/PCM 등 외부 스트림은 절대 건드리지 않는다.
  function createSnapshotter({navigator:nav,document:doc,setTimer:envTimer,clearTimer:envClear,now:envNow}={}){
    const envNav=nav||(typeof navigator!=='undefined'?navigator:null);
    const envDoc=doc||(typeof document!=='undefined'?document:null);
    const setTimer=envTimer||((fn,ms)=>setTimeout(fn,ms));
    const clearTimer=envClear||((id)=>clearTimeout(id));
    const now=envNow||(()=>globalThis.performance?.now?.());
    const tick=()=>{try{const value=now();return Number.isFinite(value)?value:null;}catch{return null;}};
    const elapsed=(start,end)=>start!==null&&end!==null&&end>=start&&end-start<=30000?Math.round(end-start):null;
    // 임계값은 options 우선, 없으면 localStorage awx.snapshot.* — 비정상·부재 시 공장 기본값으로 되돌린다.
    function optNum(options,name,lsKey,fallback){
      const direct=options&&options[name];if(Number.isFinite(direct))return direct;
      try{const raw=Number(globalThis.localStorage?.getItem?.(lsKey));return Number.isFinite(raw)&&raw>0?raw:fallback;}catch{return fallback;}
    }
    let current=null,cameraMode=false,retained=null;
    function stopTracks(stream){try{stream?.getTracks?.().forEach(t=>{try{t.stop();}catch{}});}catch{}}
    function newJob(){
      const job={cancelled:false,done:false,stream:null,timers:new Set()};
      // 모든 대기 지점이 공유하는 취소 promise. abort() 한 번으로 어떤 await이든 즉시 끝난다.
      job.aborted=new Promise((_,reject)=>{job.abort=reject;});
      job.aborted.catch(()=>{});
      return job;
    }
    function releaseRetained(){
      if(!retained)return;
      stopTracks(retained.stream);retained.video.srcObject=null;retained=null;
    }
    function setCameraMode(enabled){
      const next=enabled===true;
      if(!next&&cameraMode)stop();
      cameraMode=next; // 모드 진입만으로 카메라를 열거나 프레임을 만들지 않는다.
    }
    function stop(){
      cameraMode=false;releaseRetained();
      const job=current;
      if(!job||job.done)return;
      job.cancelled=true;
      stopTracks(job.stream); // 이미 열린 스트림은 다음 await를 기다리지 않고 즉시 해제한다.
      for(const id of job.timers)clearTimer(id);
      job.timers.clear();
      job.abort(new Error('cancelled'));
    }
    async function captureOnce(options={}){
      if(current&&!current.done&&!current.cancelled)return {ok:false,error:'capture_busy'};
      if(!envNav?.mediaDevices?.getUserMedia||!envDoc)return {ok:false,error:'getusermedia_not_supported'};
      // 남은 서버 마감을 넘겨 재부여하지 않는다. 예산이 없으면 카메라를 열지 않는다.
      const timeoutMs=Math.max(0,Math.min(options.timeoutMs??12000,30000));
      if(timeoutMs<=0)return {ok:false,error:'camera_timeout'};
      const facingMode=options.facingMode||'environment';
      const mimeType=options.mimeType||'image/jpeg';
      const maxLongEdge=Math.max(256,Math.min(options.maxLongEdge||1280,4096));
      // 카메라 프로필: 기본 'rear-strict'(기존 폰 동작 그대로). 'single-any'는
      // 카메라가 하나뿐인 장치(회전 카메라 워치)용 — exact 요청·후면 검증을 생략한다.
      const cameraProfile=options.cameraProfile==='single-any'?'single-any':'rear-strict';
      const requestedMaxBytes=Number(options.maxBytes);
      const maxBytes=Number.isFinite(requestedMaxBytes)&&requestedMaxBytes>0?Math.min(409600,requestedMaxBytes):409600;
      const deadline=Date.now()+timeoutMs;
      const job=newJob();current=job;
      const guard=work=>Promise.race([work,job.aborted]);
      const timer=(ms,code)=>{const id=setTimer(()=>job.abort(new Error(code)),ms);job.timers.add(id);return id;};
      let stream=null,video=null,stage='request',rearIdealRetry=false,reusedStream=false;
      const began=tick(),metrics={cameraReadyMs:null,frameReadyMs:null,resizeMs:null,blackCheckMs:null,encodeMs:null,reencodeMs:null,cameraHeldMs:null};
      const progress=next=>{stage=next;try{options.onState?.({stage:next,elapsedMs:elapsed(began,tick())});}catch{}};progress('request');
      try{
        const streamKey=cameraProfile+':'+facingMode;
        if(retained&&(!cameraMode||retained.key!==streamKey||retained.stream.getVideoTracks?.()[0]?.readyState==='ended'))releaseRetained();
        if(cameraMode&&retained){
          ({stream,video,rearIdealRetry}=retained);
          retained=null;job.stream=stream;reusedStream=true;
        }
        if(!stream){
        const grantId=timer(Math.max(0,deadline-Date.now()),'camera_request_timeout');
        try{
        // 후면 요청은 exact로 시작하고, 장치가 exact를 거부하면 ideal로 낮춘 뒤 실제 트랙을 검증한다.
        const exact=cameraProfile==='rear-strict'&&facingMode==='environment';
        // single-any: enumerateDevices로 카메라가 하나뿐이면 deviceId로 직접 연다.
        // 장치 열거가 막혀 있거나 실패하면 facingMode ideal 요청으로 내려간다.
        let singleDeviceId='';
        if(cameraProfile==='single-any'){
          try{
            const devices=await guard(Promise.resolve(envNav.mediaDevices.enumerateDevices?.()||[]));
            const vids=(devices||[]).filter(d=>d&&d.kind==='videoinput');
            if(vids.length===1&&typeof vids[0].deviceId==='string')singleDeviceId=vids[0].deviceId;
          }catch(error){if(job.cancelled||error?.message==='camera_request_timeout')throw error;/* 일반 열거 실패만 무시한다. */}
          if(job.cancelled)return {ok:false,error:'cancelled'};
        }
        // single-any(회전 카메라 워치)는 8MP급 원본을 그대로 열지 않는다 — 긴 변을
        // ideal 1280으로 요청해 메모리·인코딩 비용을 낮춘다. rear-strict 폰 경로는 불변.
        if(Date.now()>=deadline)throw new Error('camera_request_timeout');
        let request=envNav.mediaDevices.getUserMedia(cameraProfile==='single-any'
          ?(singleDeviceId?{video:{deviceId:{exact:singleDeviceId},facingMode:{ideal:facingMode},width:{ideal:1280},height:{ideal:1280}},audio:false}:{video:{facingMode:{ideal:facingMode},width:{ideal:1280},height:{ideal:1280}},audio:false})
          :{video:{facingMode:exact?{exact:'environment'}:{ideal:facingMode}},audio:false});
        // 취소/타임아웃 뒤 늦게 승인되는 권한은 이 job 소유가 아니며 트랙만 즉시 정리한다.
        request.then(late=>{if(job.cancelled||job.done||current!==job)stopTracks(late);else job.stream=late;}).catch(()=>{});
        try{stream=await guard(request);}catch(first){
          const retriable=/overconstrained|notfound|notreadable/i.test(String(first&&first.name||'')+String(first&&first.message||''));
          // deviceId 직접 열기가 사라진 장치로 실패하면 facingMode ideal로 한 번만 재시도한다.
          if((exact||(cameraProfile==='single-any'&&singleDeviceId))&&retriable&&!job.cancelled&&!job.done){
            if(Date.now()>=deadline)throw new Error('camera_request_timeout');
            rearIdealRetry=exact;
            request=envNav.mediaDevices.getUserMedia({video:cameraProfile==='single-any'?{facingMode:{ideal:facingMode},width:{ideal:1280},height:{ideal:1280}}:{facingMode:{ideal:facingMode}},audio:false});
            request.then(late=>{if(job.cancelled||job.done||current!==job)stopTracks(late);else job.stream=late;}).catch(()=>{});
            stream=await guard(request);
          }else throw first;
        }
        if(Date.now()>=deadline)throw new Error('camera_request_timeout');
        }finally{clearTimer(grantId);job.timers.delete(grantId);}
        }
        const opened=tick();metrics.cameraReadyMs=elapsed(began,opened);
        job.stream=stream;progress('video_ready');
        if(job.cancelled)return {ok:false,error:'cancelled'};
        const track=stream.getVideoTracks?.()[0];
        if(!track)return {ok:false,error:'camera_no_video_track'};
        const usableTrack=()=>track.readyState!=='ended'&&track.muted!==true&&track.enabled!==false;
        // A fresh source may unmute during the existing bounded first-frame wait.
        if(track.readyState==='ended'||track.enabled===false||(reusedStream&&track.muted===true))return {ok:false,error:'camera_unavailable'};
        const reported=track.getSettings?.().facingMode;
        // single-any는 방향 보고가 없거나 'user'여도 진행한다 — 진단값만 결과에 남긴다.
        if(cameraProfile==='rear-strict'&&facingMode==='environment'
          &&(rearIdealRetry||reported)&&reported!=='environment'){
          return {ok:false,error:'camera_rear_unverified',reportedFacing:reported??null};
        }
        video=video||envDoc.createElement('video');
        video.muted=true;video.playsInline=true;video.srcObject=stream;
        const frameId=timer(Math.min(5000,Math.max(0,deadline-Date.now())),'camera_frame_timeout');
        try{
          await guard((async()=>{
            await video.play();
            if(video.readyState>=2&&video.videoWidth>0)return;
            if(typeof video.requestVideoFrameCallback==='function')await new Promise(resolve=>video.requestVideoFrameCallback(()=>resolve()));
            else await new Promise((resolve,reject)=>{video.onloadeddata=()=>resolve();video.onerror=()=>reject(new Error('video_load_failed'));});
          })());
        }finally{clearTimer(frameId);job.timers.delete(frameId);}
        if(job.cancelled)return {ok:false,error:'cancelled'};
        if(!usableTrack())return {ok:false,error:'camera_unavailable'};
        const framed=tick();metrics.frameReadyMs=elapsed(opened,framed);progress('frame_ready');
        const w=video.videoWidth,h=video.videoHeight;
        if(!(w>0&&h>0))return {ok:false,error:'camera_frame_invalid'};
        const scale=Math.min(1,maxLongEdge/Math.max(w,h));
        const cw=Math.max(1,Math.round(w*scale)),ch=Math.max(1,Math.round(h*scale));
        progress('snapshot');const canvas=envDoc.createElement('canvas');canvas.width=cw;canvas.height=ch;
        const ctx=canvas.getContext('2d');
        // mirror 0 고정 — 회전 카메라가 facing을 'user'로 보고해도 좌우 반전 없이 저장한다.
        ctx.drawImage(video,0,0,cw,ch);
        const resized=tick();metrics.resizeMs=elapsed(framed,resized);progress('resized');
        // 첫 프레임은 64px 썸네일의 휘도 통계로 판정한다: 검정·주머니 천의 낮은 대비를 인코딩 전에 걸러낸다.
        const statEdge=Math.max(16,Math.min(options.statEdge??64,128));
        const stScale=Math.min(1,statEdge/Math.max(cw,ch)),stW=Math.max(1,Math.round(cw*stScale)),stH=Math.max(1,Math.round(ch*stScale));
        const statCanvas=envDoc.createElement('canvas');statCanvas.width=stW;statCanvas.height=stH;
        const statCtx=statCanvas.getContext('2d');
        const blackMean=optNum(options,'blackMean','awx.snapshot.blackMean',18),blackStd=optNum(options,'blackStd','awx.snapshot.blackStd',6);
        let checked;
        for(let attempt=0;;attempt++){
          statCtx.drawImage(canvas,0,0,stW,stH);
          const pixels=statCtx.getImageData(0,0,stW,stH).data,pxCount=stW*stH;
          let sum=0,sumSq=0;
          for(let i=0;i+2<pixels.length;i+=4){const y=0.299*pixels[i]+0.587*pixels[i+1]+0.114*pixels[i+2];sum+=y;sumSq+=y*y;}
          const mean=sum/pxCount,std=Math.sqrt(Math.max(0,sumSq/pxCount-mean*mean));
          checked=tick();metrics.blackCheckMs=elapsed(resized,checked);progress('black_checked');
          if(job.cancelled)return {ok:false,error:'cancelled'};
          if(mean>=blackMean&&std>=blackStd)break;
          // Startup may expose a black frame before auto-exposure settles. Advance
          // at most two frames on this stream; keep the pixel guard and deadline.
          if(attempt>=2||typeof video.requestVideoFrameCallback!=='function')return {ok:false,error:'camera_black_frame',stats:{mean:Math.round(mean*10)/10,std:Math.round(std*10)/10,ms:metrics.blackCheckMs}};
          const nextId=timer(Math.min(1000,Math.max(0,deadline-Date.now())),'camera_frame_timeout');
          let callbackId,pollId;
          try{await guard(new Promise(resolve=>{
            callbackId=video.requestVideoFrameCallback(resolve);
            // Detached video can advance without compositor callbacks.
            pollId=setTimer(resolve,120);job.timers.add(pollId);
          }));}
          finally{clearTimer(nextId);job.timers.delete(nextId);clearTimer(pollId);job.timers.delete(pollId);if(callbackId!==undefined)video.cancelVideoFrameCallback?.(callbackId);}
          if(job.cancelled)return {ok:false,error:'cancelled'};
          if(!usableTrack())return {ok:false,error:'camera_unavailable'};
          ctx.drawImage(video,0,0,cw,ch);
        }
        const dataUrl=canvas.toDataURL(mimeType,options.quality??0.8);
        const encoded=tick();metrics.encodeMs=elapsed(checked,encoded);
        const base64=dataUrl.substring(dataUrl.indexOf(',')+1);
        if(!base64)return {ok:false,error:'capture_encode_failed'};
        const decodedBytes=encoded=>Math.floor(encoded.length*3/4)-(encoded.endsWith('==')?2:encoded.endsWith('=')?1:0);
        let result={ok:true,base64,mimeType,width:cw,height:ch,bytes:decodedBytes(base64),reportedFacing:reported===undefined?null:reported,cameraProfile};
        // maxBytes 상한 초과 시 같은 프레임에서만 축소 재인코딩한다(재촬영 없음).
        // 첫 단계는 필요 비율 추정, 이후 최대 두 단계는 직전의 0.85배·quality 0.1
        // 하강(하한 0.5)으로 반복하고, 바이트가 줄지 않는 단계에서 즉시 멈춘다.
        if(maxBytes>0&&result.bytes>maxBytes){
          let scale=Math.min(1,Math.sqrt(maxBytes/result.bytes)*0.9);
          let quality=Math.max(0.4,(options.quality??0.8)-0.2),prevBytes=result.bytes;
          for(let step=0;step<3;step++){
            const rw=Math.max(1,Math.round(cw*scale)),rh=Math.max(1,Math.round(ch*scale));
            const smaller=envDoc.createElement('canvas');smaller.width=rw;smaller.height=rh;
            const rctx=smaller.getContext('2d');rctx.drawImage(canvas,0,0,rw,rh);
            const reUrl=smaller.toDataURL(mimeType,quality);
            const reBase64=reUrl.substring(reUrl.indexOf(',')+1);
            if(!reBase64)return {ok:false,error:'capture_encode_failed'};
            const reBytes=decodedBytes(reBase64);
            if(reBytes>=prevBytes)break;
            prevBytes=reBytes;
            result={ok:true,base64:reBase64,mimeType,width:rw,height:rh,bytes:reBytes,reportedFacing:result.reportedFacing,cameraProfile,resized:true};
            metrics.reencodeMs=elapsed(encoded,tick());
            if(result.bytes<=maxBytes)break;
            scale*=0.85;quality=Math.max(0.5,quality-0.1);
          }
          if(result.bytes>maxBytes)return {ok:false,error:'capture_too_large'};
        }
        metrics.encodedChars=result.base64.length;metrics.decodedBytes=result.bytes;progress('encoded');
        if(cameraMode&&!job.cancelled){
          retained={stream,video,key:streamKey,rearIdealRetry};stream=null;video=null;job.stream=null;
          result.metrics=metrics;progress('retained');
        }else{
          stopTracks(stream);stream=null;job.stream=null;
          metrics.cameraHeldMs=elapsed(opened,tick());result.metrics=metrics;progress('released');
        }
        return job.cancelled?{ok:false,error:'cancelled'}:result;
      }catch(error){
        const code=error?.name==='NotAllowedError'?'permission_denied':/^(NotFoundError|OverconstrainedError)$/.test(error?.name||'')?'camera_unavailable':error?.name==='NotReadableError'?'camera_device_failed':/^[a-z][a-z0-9_]{0,39}$/.test(error?.message||'')?error.message:'capture_failed';
        return {ok:false,error:code,stage};
      }finally{
        if(stream)stopTracks(stream);
        if(job.stream&&job.stream!==stream)stopTracks(job.stream);
        if(video)video.srcObject=null;
        for(const id of job.timers)clearTimer(id);
        job.timers.clear();job.done=true;
        if(current===job)current=null;
      }
    }
    return {captureOnce,setCameraMode,stop,get busy(){return current!=null&&!current.done&&!current.cancelled;}};
  }
  // 카메라 프로필 결정 — URL ?cam=이 최우선, 그 다음 localStorage 'awx.display.camProfile',
  // 둘 다 없으면 'rear-strict'(폴드6 후면). 자동 감지는 여기서 적용하지 않고 watchCameraLikely로 추천만 한다.
  // 명시적 워치 선택만 single-any로 본다. 폴드 계열 별칭·알 수 없는 값·미설정·읽기 실패는
  // 전부 폴드6 후면 기본으로 수렴한다 — 자동 감지나 저장값이 폰을 워치로 무단 전향시키지 않는다.
  const WATCH_PROFILE_KEYS=new Set(['watch','single-any','watch-cam','watchcam']);
  const FOLD_PROFILE_KEYS=new Set(['phone','rear','rear-strict','fold','fold6','fold-rear','fold6-rear','fold-rear-strict','phone-rear','galaxy-fold','zfold','zfold6']);
  function resolveCameraProfile({search,read}={}){
    const viaUrl=(/[?&]cam=([a-z0-9-]+)/i.exec(String(search||''))||[])[1]?.toLowerCase()||'';
    if(WATCH_PROFILE_KEYS.has(viaUrl))return 'single-any';
    if(FOLD_PROFILE_KEYS.has(viaUrl))return 'rear-strict';
    let stored='';
    try{stored=String((typeof read==='function'?read('awx.display.camProfile'):'')||'').toLowerCase();}catch{stored='';}
    if(WATCH_PROFILE_KEYS.has(stored))return 'single-any';
    return 'rear-strict';
  }
  // 자동 감지 추천 조건: 화면 짧은 변 600px 이하 + videoinput이 정확히 1개. 결과는 추천 표시에만 쓴다.
  async function watchCameraLikely({nav,shortEdge}={}){
    try{
      if(!(Number(shortEdge)>0&&Number(shortEdge)<=600))return false;
      const devices=await nav?.mediaDevices?.enumerateDevices?.();
      return (devices||[]).filter(d=>d&&d.kind==='videoinput').length===1;
    }catch{return false;}
  }
  // 화면 유지 요청 — 미지원/거부는 조용한 진단값으로만 남긴다.
  async function requestWatchWakeLock({nav}={}){
    if(!nav?.wakeLock?.request)return {state:'unsupported',lock:null};
    try{return {state:'held',lock:await nav.wakeLock.request('screen')};}
    catch(error){return {state:'denied:'+(error?.name||'error'),lock:null};}
  }
  return {createSnapshotter,resolveCameraProfile,watchCameraLikely,requestWatchWakeLock};
});
