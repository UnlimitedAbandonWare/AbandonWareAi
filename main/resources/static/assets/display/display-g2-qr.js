// Private, on-demand G2 dev QR. Reuses a saved scoped link; never renews it.
(function(root,factory){
  if(typeof module==='object'&&module.exports)module.exports=factory();
  else root.DisplayG2Qr=factory();
})(typeof globalThis!=='undefined'?globalThis:this,function(){
  'use strict';
  const ORIGIN='https://abandonwareai.kro.kr';
  const PAGE=ORIGIN+'/assets/g2-hub/index.html?hangul=bitmap#view=';
  function mount(options){
    const o=options||{},doc=o.doc,host=o.host;
    if(!doc||!host)return null;
    const open=doc.getElementById('g2-qr-open'),close=doc.getElementById('g2-qr-close'),
      panel=doc.getElementById('g2-qr-panel'),canvas=doc.getElementById('g2-qr-canvas'),status=doc.getElementById('g2-qr-status');
    if(!open||!close||!panel||!canvas||!status)return null;
    const now=o.now||Date.now;
    let active=null,timer=null,disposed=false;
    function text(message){status.textContent=message;}
    function cancelTimer(){if(timer!==null){host.clearTimeout(timer);timer=null;}}
    function erase(message){
      cancelTimer();active=null;panel.hidden=true;canvas.width=0;canvas.height=0;
      if(message)text(message);
    }
    function existing(){
      if(disposed||o.origin!==ORIGIN||typeof o.qr?.encode!=='function'||typeof o.read!=='function')return null;
      try{
        const state=o.read(),link=state?.link;
        if(state?.ready!==true||typeof state.assistId!=='string'||!state.assistId||
          link?.assistId!==state.assistId||typeof link.token!=='string'||!/^[a-f0-9]{64}$/.test(link.token)||
          !Number.isFinite(link.expiresAt)||link.expiresAt<=now())return null;
        return {assistId:state.assistId,token:link.token,expiresAt:link.expiresAt};
      }catch{return null;}
    }
    function same(a,b){return a&&b&&a.assistId===b.assistId&&a.token===b.token&&a.expiresAt===b.expiresAt;}
    function schedule(){
      cancelTimer();
      if(active&&!disposed)timer=host.setTimeout(function(){timer=null;sync();},Math.min(1000,Math.max(1,active.expiresAt-now())));
    }
    function sync(){
      const link=existing();open.disabled=!link;
      if(active&&!same(active,link))erase('연결 상태가 바뀌어 QR을 닫았습니다. 기존 연결 주소를 확인해 주세요.');
      if(active)schedule();
      else if(!link)text('현재 세션에서 사용할 수 있는 기존 연결 주소가 필요합니다.');
      else text('G2 개발 QR을 표시하면 Even 앱에서 스캔할 수 있습니다.');
    }
    function reveal(event){
      event?.preventDefault();
      if(disposed||doc.hidden)return;
      const link=existing();
      if(!link){erase();sync();return;}
      if(same(active,link)){schedule();return;}
      erase();
      try{
        // Encode in memory only. No URL text/attributes, clipboard, cache or remote QR service.
        const symbol=o.qr.encode(PAGE+link.token,'M'),quiet=4,scale=4,side=(symbol.size+2*quiet)*scale;
        const ctx=canvas.getContext('2d');if(!ctx)throw Error('canvas unavailable');
        canvas.width=side;canvas.height=side;ctx.fillStyle='#fff';ctx.fillRect(0,0,side,side);
        ctx.fillStyle='#000';
        for(let y=0;y<symbol.size;y++)for(let x=0;x<symbol.size;x++)
          if(symbol.modules[y*symbol.size+x])ctx.fillRect((x+quiet)*scale,(y+quiet)*scale,scale,scale);
        active=link;panel.hidden=false;text('비공개 QR입니다. Even 앱의 Scan QR로 스캔한 뒤 닫아 주세요.');schedule();
      }catch{erase('QR을 표시하지 못했습니다. 연결 상태를 확인한 뒤 다시 눌러 주세요.');}
    }
    function dismiss(event){event?.preventDefault();erase('QR을 닫았습니다.');open.focus();}
    function visibility(){if(doc.hidden)erase('QR을 닫았습니다.');else sync();}
    function pagehide(){erase('QR을 닫았습니다.');}
    function dispose(){
      if(disposed)return;erase();disposed=true;open.disabled=true;open.onclick=null;close.onclick=null;
      doc.removeEventListener?.('visibilitychange',visibility);host.removeEventListener?.('pagehide',pagehide);
    }
    open.onclick=reveal;close.onclick=dismiss;
    doc.addEventListener('visibilitychange',visibility);host.addEventListener('pagehide',pagehide);
    erase();sync();return {sync,dispose};
  }
  return {mount};
});
