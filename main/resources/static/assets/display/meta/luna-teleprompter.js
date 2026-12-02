(function(root,factory){if(typeof module==='object'&&module.exports)module.exports=factory();else root.LunaTeleprompter=factory();})(typeof globalThis!=='undefined'?globalThis:this,function(){
  'use strict';
  // 루나 텔레프롬프터 — 페이지 분할·키 해석은 순수 함수, DOM 접근은 주입된 document만 사용한다.
  // 서버 상태는 state.focus.luna 블록으로만 들어온다(새 채널 없음). 대본 렌더는 textContent만 쓴다.
  const LIST_IDLE_MS=3000,LIST_WIN=7; // 창 크기는 #luna-scripts max-height:60% 안에 들어가는 항목 수

  function normalize(raw){return String(raw||'').replace(/\r\n?/g,'\n').split('\n').map(s=>s.trimEnd()).join('\n').trim();}

  // 한 페이지에 들어가는 가장 긴 접두 길이. 공백·개행 경계를 우선으로 자른다.
  function longestFittingPrefix(text,fits){
    const arr=Array.from(text);
    let lo=1,hi=arr.length,best=0;
    while(lo<=hi){const mid=(lo+hi)>>1;if(fits(arr.slice(0,mid).join(''))){best=mid;lo=mid+1;}else hi=mid-1;}
    if(best<=0)return 1;
    const prefix=arr.slice(0,best);
    const space=Math.max(prefix.lastIndexOf(' '),prefix.lastIndexOf('\n'));
    return space>=(best>>1)?space:best;
  }

  // 문단(\n\n) 경계를 우선으로 페이지를 나누고, 페이지보다 큰 문단만 측정 분할한다.
  // fits(text)===false면 그 텍스트는 한 페이지를 넘친다. 어떤 본문도 버리지 않는다.
  function splitScriptPages(text,fits){
    const raw=normalize(text);if(!raw)return[];
    const fitsFn=typeof fits==='function'?fits:()=>true;
    const paragraphs=raw.split(/\n{2,}/).map(p=>p.trim()).filter(Boolean);
    const pages=[];let cur='';let guard=0;
    for(const para of paragraphs){
      let rest=para;
      while(rest&&guard++<96){
        const next=cur?cur+'\n\n'+rest:rest;
        if(fitsFn(next)){cur=next;rest='';break;}
        if(cur){pages.push(cur);cur='';continue;}
        const cut=longestFittingPrefix(rest,fitsFn),chars=Array.from(rest);
        const piece=chars.slice(0,cut).join('').trimEnd();
        if(piece)pages.push(piece);
        rest=chars.slice(cut).join('').trimStart();
      }
      if(rest){if(cur){pages.push(cur);cur='';}pages.push(rest);} // 측정 한계 방어 — 본문은 절대 버리지 않는다
    }
    if(cur)pages.push(cur);
    return pages;
  }

  // 텔레프롬프터가 떠 있는 동안 방향키·핀치는 전부 여기서 소비한다(기존 moveHint/card.move로 새지 않게).
  // 반환: null(이 기능과 무관한 키) | 'pagePrev'|'pageNext'|'openList'|'listPrev'|'listNext'|'listPick'|'listClose'|'noop'
  function resolveKey(key,ctx){
    if(!ctx||ctx.active!==true)return null;
    if(ctx.listOpen===true){
      if(key==='ArrowLeft')return 'listPrev';
      if(key==='ArrowRight'||key==='ArrowDown')return 'listNext';
      if(key==='Enter')return 'listPick';
      return 'listClose'; // 위·기타 키는 목록만 닫는다(텔레프롬프터는 닫지 않는다)
    }
    if(key==='ArrowLeft'||key==='ArrowUp')return 'pagePrev';
    if(key==='ArrowRight'||key==='ArrowDown')return 'pageNext';
    if(key==='Enter')return (ctx.scriptCount|0)>1?'openList':'noop';
    return null;
  }

  // 핀치 선택창 항목 — picker 기존 목록을 확장한다. '루나'는 띄우기(launcher) 전용.
  function pickItems(focusActive,lunaAvailable){
    if(focusActive===true)return ['close'];
    const items=['nova','devin'];
    if(lunaAvailable===true)items.push('luna');
    return items;
  }

  // 안경 쪽 얇은 컨트롤러 — sync()는 서버 luna 블록을 받아 화면을 맞추고,
  // handleKey()는 활성 중의 손짓을 페이지 이동·대본 목록으로만 해석한다.
  function createController(options={}){
    const doc=options.document||globalThis.document||{};
    const setTimer=options.setTimer||setTimeout,clearTimer=options.clearTimer||clearTimeout;
    const send=typeof options.gesture==='function'?options.gesture:()=>null;
    const diagnostic=(event,data)=>{try{options.diagnostic?.(event,data);}catch{}};
    const panel=doc.getElementById?.('luna-tp'),titleEl=doc.getElementById?.('luna-title'),
          bodyEl=doc.getElementById?.('luna-body'),pageEl=doc.getElementById?.('luna-page'),
          listEl=doc.getElementById?.('luna-scripts');
    let view=null,pages=[],page=0,renderKey='',list={open:false,index:0,timer:null},disposed=false,recheckTimer=null;
    const active=()=>view?.active===true;
    // display:none은 clientHeight/scrollHeight가 0 — paint()가 먼저 unhide한 뒤 호출한다.
    const measureKey=()=>{if(!bodyEl)return'';let f='',lh='';try{const cs=typeof getComputedStyle==='function'?getComputedStyle(bodyEl):null;if(cs){f=cs.fontSize||'';lh=cs.lineHeight||'';}}catch{}return f+'/'+lh+'/'+bodyEl.clientHeight;};
    function measure(text){
      if(!bodyEl)return true;
      bodyEl.textContent=text;
      let lh=44;
      try{const cs=typeof getComputedStyle==='function'?getComputedStyle(bodyEl):null;
        if(cs){const v=parseFloat(cs.lineHeight),f=parseFloat(cs.fontSize);
          if(Number.isFinite(v)&&v>0)lh=v;else if(Number.isFinite(f)&&f>0)lh=f*1.3;}
      }catch{}
      const limit=(bodyEl.clientHeight>0?bodyEl.clientHeight:lh*10)+0.75;
      return !(bodyEl.scrollHeight>limit);
    }
    function listPaint(){
      if(!listEl)return;listEl.hidden=!list.open;
      if(!list.open){listEl.replaceChildren?.();return;}
      const titles=Array.isArray(view?.titles)?view.titles:[],count=view?.scriptCount||0;
      // 렌즈 UI는 스크롤 입력에 의존하지 않는다 — is-pick 중심 창만 그려 항목이 찌그러지지 않게 한다.
      const start=Math.max(0,Math.min(list.index-(LIST_WIN>>1),count-LIST_WIN)),end=Math.min(count,start+LIST_WIN);
      const buttons=[];
      for(let i=start;i<end;i++){
        const b=doc.createElement('button');b.type='button';
        b.className='gesture-item'+(i===list.index?' is-pick':'');
        b.dataset.pick='luna-script-'+i;b.onclick=()=>listPick(i);
        b.textContent=(i+1)+'. '+Array.from(titles[i]||('대본 '+(i+1))).slice(0,14).join('');
        buttons.push(b);
      }
      listEl.replaceChildren?.(...buttons);
    }
    function listArm(){clearTimer(list.timer);list.timer=setTimer(()=>listClose(),LIST_IDLE_MS);}
    function listClose(){if(!list.open)return;list.open=false;clearTimer(list.timer);list.timer=null;listPaint();}
    function paint(){
      if(!panel)return;
      if(!active()){panel.hidden=true;renderKey='';pages=[];page=0;listClose();return;}
      const next=(view.scriptIndex|0)+':'+(view.version|0)+':'+(view.title||'');
      if(next!==renderKey){renderKey=next;page=0;panel.hidden=false;pages=splitScriptPages(view.text||'',measure);if(!pages.length)pages=[''];
        // --hint-font·라벨 높이는 이 sync 직후 수신기 paint()에서 확정된다 — 메트릭이 바뀌었으면 한 틱 뒤 다시 나눈다.
        const v=view,mk=measureKey();clearTimer(recheckTimer);
        recheckTimer=setTimer(()=>{recheckTimer=null;if(disposed||view!==v||!active()||measureKey()===mk)return;
          pages=splitScriptPages(v.text||'',measure);if(!pages.length)pages=[''];page=Math.max(0,Math.min(page,pages.length-1));paint();},0);
        diagnostic('luna_render',{pages:pages.length,index:view.scriptIndex|0});}
      page=Math.max(0,Math.min(page,pages.length-1));
      const count=view.scriptCount||0;
      if(titleEl)titleEl.textContent=count>0?'루나 · '+(view.title||'대본')+' · '+((view.scriptIndex|0)+1)+'/'+count:'루나';
      if(bodyEl){const text=count>0?(pages[page]||''):'등록된 대본이 없습니다. Fold6 설정에서 대본을 추가하세요.';if(bodyEl.textContent!==text)bodyEl.textContent=text;}
      if(pageEl)pageEl.textContent=pages.length>1&&count>0?(page+1)+'/'+pages.length:'';
      panel.hidden=false;
    }
    function sync(lunaView){
      if(disposed)return;
      const next=lunaView&&typeof lunaView==='object'?lunaView:null;
      const changed=JSON.stringify(next)!==JSON.stringify(view);
      view=next;
      if(changed)paint();
      if(list.open&&(!active()||(view?.scriptCount||0)<2))listClose();
    }
    function listPick(pick){if(disposed||!list.open||!active())return;listClose();if(pick!==(view?.scriptIndex|0)){page=0;void send('luna-script-'+pick);}}
    function handleKey(event){
      if(disposed||!active())return false;
      if(list.open&&['Escape','Backspace','BrowserBack'].includes(event?.key)){listClose();return true;}
      const action=resolveKey(event?.key,{active:true,scriptCount:view?.scriptCount||0,listOpen:list.open});
      if(!action)return false;
      switch(action){
        case 'pagePrev':if(page>0){page--;paint();}diagnostic('luna_page',{page:page+1,pages:pages.length});break;
        case 'pageNext':if(page<pages.length-1){page++;paint();}diagnostic('luna_page',{page:page+1,pages:pages.length});break;
        case 'openList':if((view?.scriptCount||0)>1){list.open=true;list.index=Math.max(0,Math.min(view.scriptIndex|0,(view.scriptCount||1)-1));listPaint();listArm();}break;
        case 'listPrev':list.index=(list.index+((view?.scriptCount||1)-1))%(view?.scriptCount||1);listPaint();listArm();break;
        case 'listNext':list.index=(list.index+1)%(view?.scriptCount||1);listPaint();listArm();break;
        case 'listPick':listPick(list.index);break;
        case 'listClose':listClose();break;
        case 'noop':break;
      }
      return true;
    }
    function hide(){if(panel)panel.hidden=true;listClose();} // focus 활성 등 상위 화면이 뷰 상태를 바꾸지 않고 덮을 때
    function dispose(){listClose();disposed=true;clearTimer(list.timer);clearTimer(recheckTimer);}
    return {sync,handleKey,active,hide,dispose,cancelInput:listClose,state:()=>({page,pages:pages.length,listOpen:list.open,index:list.index})};
  }
  return {normalize,longestFittingPrefix,splitScriptPages,resolveKey,pickItems,createController,LIST_IDLE_MS};
});
