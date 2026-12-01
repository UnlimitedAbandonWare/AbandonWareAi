(function(root,factory){if(typeof module==='object'&&module.exports)module.exports=factory();else root.DisplayCompat=factory();})(typeof globalThis!=='undefined'?globalThis:this,function(){
  'use strict';
  // 워치 카메라 경로의 브라우저 호환 1회 진단. 결과는 화면 한 줄 표시와 콘솔 진단에만
  // 쓰이고 서버로 보내지 않는다. Chrome 138(Android 8/9의 마지막 지원 버전)에서도
  // 동작해야 하므로 신규 문법 없이 기능 감지만 사용한다.
  function parseUA(ua){
    const s=String(ua||'');
    const chrome=/Chrome\/(\d+)/.exec(s),android=/Android (\d+)/.exec(s);
    return {chromeMajor:chrome?Number(chrome[1]):null,androidMajor:android?Number(android[1]):null};
  }
  function probe({nav,win,ua,screenObj}={}){
    const n=nav||(typeof navigator!=='undefined'?navigator:null);
    const w=win||(typeof window!=='undefined'?window:null);
    const ver=parseUA(ua!==undefined?ua:(n?n.userAgent:''));
    const scr=screenObj||(w&&w.screen)||(typeof screen!=='undefined'?screen:null);
    const md=n&&n.mediaDevices||null;
    const checks={
      secureContext:w?w.isSecureContext===true:false,
      getUserMedia:!!(md&&typeof md.getUserMedia==='function'),
      enumerateDevices:!!(md&&typeof md.enumerateDevices==='function'),
      wakeLock:!!(n&&n.wakeLock&&typeof n.wakeLock.request==='function'),
      offscreenCanvas:!!((w&&w.OffscreenCanvas)||(typeof OffscreenCanvas!=='undefined'&&OffscreenCanvas)),
    };
    const missing=[];
    if(!checks.secureContext)missing.push('secure-context');
    if(!checks.getUserMedia)missing.push('getUserMedia');
    if(!checks.enumerateDevices)missing.push('enumerateDevices');
    if(!checks.wakeLock)missing.push('wakeLock');
    if(!checks.offscreenCanvas)missing.push('OffscreenCanvas');
    // 카메라 경로의 최소 요건은 보안 컨텍스트 + getUserMedia 뿐이다. 나머지는
    // 없어도 촬영은 진행되므로 ok가 아니라 missing에만 기록한다.
    return {ok:checks.secureContext&&checks.getUserMedia,missing,checks,
      chromeMajor:ver.chromeMajor,androidMajor:ver.androidMajor,
      screen:{width:scr&&Number(scr.width)||0,height:scr&&Number(scr.height)||0}};
  }
  function line(report,{wakeState}={}){
    const r=report||{},c=r.checks||{};
    const wake=wakeState||(c.wakeLock?'지원':'없음');
    const wakeText=wake==='held'?'OK':wake==='released'?'해제됨':String(wake).indexOf('denied')===0?'거부됨(탭 재시도)':wake;
    const parts=['Chrome '+(r.chromeMajor!=null?r.chromeMajor:'?'),
      '카메라 '+(c.getUserMedia?'OK':'없음'),
      '화면유지 '+wakeText];
    if(c.secureContext===false)parts.push('보안연결 아님');
    return parts.join(' · ');
  }
  return {parseUA,probe,line};
});
