(function(root,factory){if(typeof module==='object'&&module.exports)module.exports=factory();else root.NovaFocusFlow=factory();})(typeof globalThis!=='undefined'?globalThis:this,function(){
  'use strict';
  const DEFAULTS=Object.freeze({sequentialTextEnabled:true,charIntervalMs:80,maxVisibleLines:6,autoFadeEnabled:true,tailHoldMs:5000,fadeMs:400});
  function settings(raw={}){
    const out={...DEFAULTS,...raw};
    for(const [key,lo,hi] of [['charIntervalMs',50,160],['maxVisibleLines',4,8],['tailHoldMs',2000,15000],['fadeMs',200,1000]])
      if(!Number.isInteger(out[key])||out[key]<lo||out[key]>hi)throw Error('invalid_focus_presentation');
    for(const key of ['sequentialTextEnabled','autoFadeEnabled'])if(typeof out[key]!=='boolean')throw Error('invalid_focus_presentation');
    return out;
  }
  function segment(text,Segmenter=typeof Intl!=='undefined'?Intl.Segmenter:null){
    if(typeof Segmenter==='function')return {units:Array.from(new Segmenter('ko',{granularity:'grapheme'}).segment(text),s=>s.segment),mode:'grapheme'};
    // A complete sentence is the safe degradation unit. Never split UTF-16 or
    // pretend a code point is a grapheme on a browser without a segmenter.
    return {units:text.match(/[^.!?。！？\n]+(?:[.!?。！？\n]+|$)|[.!?。！？\n]+/gu)||[],mode:'sentence'};
  }
  // Presentation only: wire text remains the source for identity and prefix checks.
  // Only complete, validated web-locator tokens are masked; code/math stays intact.
  function urlFreeText(text,replacement=''){
    const matcher=/https?:\/\/|www\./gi;let out='',last=0,match;
    while((match=matcher.exec(text))){
      const start=match.index;if(start&&/[a-z0-9_]/i.test(text[start-1]))continue;
      let end=matcher.lastIndex;while(end<text.length&&!/[\s<>"'`]/.test(text[end]))end++;
      while(end>start&&/[.,;:!?]/.test(text[end-1]))end--;
      for(const [open,close] of [['(',')'],['[',']'],['{','}']]){
        const count=ch=>Array.from(text.slice(start,end)).filter(value=>value===ch).length;
        while(text[end-1]===close&&count(close)>count(open))end--;
      }
      const value=text.slice(start,end);let url;
      try{url=new URL(/^www\./i.test(value)?'https://'+value:value);}catch{continue;}
      if(!['http:','https:'].includes(url.protocol)||!url.hostname)continue;
      out+=text.slice(last,start)+replacement;last=end;matcher.lastIndex=end;
    }
    return out+text.slice(last);
  }
  // Bound known diagnostic values without deleting surrounding answer/safety sentences.
  function diagnosticText(text,complete){
    const keys=/(?:(?=\[)|(?<![\p{L}\p{N}_]))(?:\*\*)?(\[Plan|\[Mode|TRACE_JSON|TRACE_HTML|evidence_needed|reason_code|disabled_reason|grounding)(?:\*\*)?[^\S\r\n]*[:=][^\S\r\n]*/giu;
    const strings=Array.from(text.matchAll(/"(?:\\.|[^"\\])*(?:"|$)/g),m=>[m.index,m.index+m[0].length]);
    let out='',copied=0,match;
    while((match=keys.exec(text))){
      if(match.index<copied)continue;
      const start=keys.lastIndex,key=match[1].toLowerCase();let end=start;
      const bracket=key.startsWith('[');
      const reason=key==='reason_code'||key==='disabled_reason';
      if(bracket&&(text[start]!=='{'||strings.some(([a,b])=>match.index>=a&&match.index<b)))continue;
      if(key==='grounding'){
        const nil=/^null\b/i.exec(text.slice(start));
        if(nil)end=start+nil[0].length;
        else if(!complete&&'null'.startsWith(text.slice(start).toLowerCase()))end=text.length;
        else continue;
      }else if(start<text.length&&'{["\''.includes(text[start])){
        let depth=0,quote='',escaped=false;
        for(;end<text.length;end++){
          const c=text[end];
          if(quote){if(escaped)escaped=false;else if(c==='\\')escaped=true;else if(c===quote){quote='';if(!depth){end++;break;}}}
          else if(c==='"'||c==="'")quote=c;
          else if(c==='{'||c==='[')depth++;
          else if((c==='}'||c===']')&&!--depth){end++;break;}
        }
      }else{
        const atom=(reason?/^[a-z][a-z0-9_./:-]*(?=\s|[.;；!?。！？]|$)/i.exec(text.slice(start)):null)||/^(?:[A-Z_][A-Z_0-9./:-]*|[a-z][a-z0-9]*_[a-z0-9_./:-]*|-?\d+(?:\.\d+)?(?:e[+-]?\d+)?|true|false|null)(?=\s|[.;；!?。！？]|$)/.exec(text.slice(start));
        if(key!=='evidence_needed'&&atom)end=start+atom[0].length;
        else for(;end<text.length&&!/[\r\n]/.test(text[end]);end++){
          if(/[.!?。！？;；]/.test(text[end])&&(end+1===text.length||/\s/.test(text[end+1]))){end++;break;}
        }
      }
      if(bracket){
        // An unfinished private envelope must never paint its growing JSON body.
        if(text[end]!==']'){out+=text.slice(copied,match.index);copied=text.length;break;}
        try{JSON.parse(text.slice(start,end));}catch{continue;}
        end++;
      }
      if(end<text.length&&/[.!?。！？;；]/.test(text[end])&&(end+1===text.length||/\s/.test(text[end+1])))end++;
      let label='';
      if(reason){
        const lineStart=text.lastIndexOf('\n',match.index-1)+1,lineEnd=text.indexOf('\n',end);
        if(!(text.slice(lineStart,match.index)+text.slice(end,lineEnd<0?text.length:lineEnd)).trim()&&(complete||lineEnd>=0))label='확인이 필요합니다.';
      }
      out+=text.slice(copied,match.index)+label;copied=end;
    }
    return out+text.slice(copied);
  }
  function publicText(text,complete=true){
    const diagnostic=/\b(?:evidence_needed|reason_code|disabled_reason|NOT_RUN|NOT_OBSERVED|RATE_LIMIT(?:ED)?|(?:focus|provider|backend|asr)_[a-z0-9_]+|[a-z][a-z0-9_]*_(?:failed|unavailable|timeout|blocked|not_configured|rate_limited))\b/i;
    // A printed SNAPSHOT token can be prose; verdicts and machine assignments stay private.
    const snapshotControl=/\bsnapshot_(?:(?:un)?usable\b|[a-z0-9_]+(?=\s*[:=|]|\s*[.!]?$))/i;
    const prefixes=['trace_json','trace_html','grounding','evidence_needed','reason_code','disabled_reason','not_run','not_observed','rate_limit','focus_','snapshot_','provider_','backend_','asr_','http','https','www'];
    // Bound structured values and diagnostic sentences before choosing a short label.
    // A partial marker cannot choose a stable label until its final reason arrives.
    const input=String(text||'');
    // These are private channels, never answer prose. Keep incomplete openings
    // behind the same boundary so a split key/tag cannot flash before redaction.
    let safe=input.replace(/<(think|analysis|reasoning)\b[^>]*>[\s\S]*?(?:<\/\1\s*>|$)/gi,'')
      .replace(/\b(?:search_snippets|search_results|raw_snippets|api_key|access_token|client_secret|authorization)\b["']?\s*[:=][^\r\n]*/gi,'')
      .replace(/\bBearer\s+[^\s]+|\bsk-[a-z0-9_-]+/gi,'');
    if(!complete){
      const openings=['[plan:','[mode:','<think','<analysis','<reasoning','search_snippets','search_results','raw_snippets','api_key','access_token','client_secret','authorization','bearer','sk-'];
      for(let i=Math.max(0,safe.length-32);i<safe.length;i++){
        const tail=safe.slice(i).trimEnd().toLowerCase();
        if(tail&&(!i||!/[\p{L}\p{N}_]/u.test(safe[i-1]))&&openings.some(marker=>marker.startsWith(tail))){safe=safe.slice(0,i);break;}
      }
    }
    const projected=diagnosticText(safe,complete);
    if(!complete&&projected!==input&&!projected.trim())return '';
    const marker=complete&&!projected.trim()&&/^[ \t]*evidence_needed[ \t]*[:=][ \t]*([^\r\n]*)$/i.exec(input);
    const labeled=marker?(/실시간/.test(marker[1])?'실시간 정보 확인이 필요합니다.':'확인이 필요합니다.'):complete&&!projected.trim()&&/\b(?:reason_code|disabled_reason)\s*[:=]/i.test(input)?'확인이 필요합니다.':projected;
    return labeled.split('\n').map((line,i,all)=>{
      const value=line.trim(),last=!complete&&i===all.length-1;
      if(last&&/(?:https?:\/{0,2}|www\.)\S*$/i.test(line))return line.replace(/(?:https?:\/{0,2}|www\.)\S*$/i,'');
      // Hold incomplete diagnostic tokens rather than reveal them one glyph at a time.
      const tail=line.match(/[a-z][a-z0-9_]*\s*$/i);
      if(last&&tail&&prefixes.some(prefix=>prefix.startsWith(tail[0].trim().toLowerCase())))return urlFreeText(line.slice(0,tail.index));
      const internal=diagnostic.test(line)||snapshotControl.test(line)||/^(?:[-*]\s*)?[a-z][a-z0-9]*(?:_[a-z0-9]+)+[.!]?$/i.test(value);
      if(internal)return last?null:/evidence_needed/i.test(line)&&/실시간/.test(line)?'실시간 정보 확인이 필요합니다.':'확인이 필요합니다.';
      const clean=urlFreeText(line);
      if(/^(?:출처|참고\s*(?:주소|링크))\s*[:：]?\s*$/.test(value)||/^[-*]\s*$/.test(value)||clean!==line&&/^(?:[-*]\s*)?$/.test(clean.trim()))return null;
      return clean;
    }).filter(line=>line!==null).join('\n');
  }
  function createFlow(options={}){
    const host=options.host||globalThis,element=options.element;
    const raf=options.requestFrame||host.requestAnimationFrame.bind(host),caf=options.cancelFrame||host.cancelAnimationFrame.bind(host);
    let cfg=settings(options.settings),frame=null,disposed=false,paused=false,previous=null,elapsed=0,credit=0,delayedFrame=false;
    let key='',answerText='',answerComplete=true,units=[],index=0,lines=[''],doneAt=null,pendingDone=false,firstPending=false,firstSent=false,shift=null,sentenceScroll=null,mode='grapheme',identity=null,clipped=[];
    const retired=new Set(),retiredScopes=new Set();let highestVersion=-1,server='',activation='',firstUsefulUnits=0,usefulPending=false,firstUsefulSent=false,restorePoint=null;
    const usefulBoundary=text=>{const end=text.match(/[.!?。！？](?=\s|$)/u);return segment(end?text.slice(0,end.index+1):text,options.Segmenter===undefined?Intl.Segmenter:options.Segmenter).units.length;};
    const emit=(event,extra={})=>{try{options.onEvent?.(event,{...identity,...extra});}catch{}};
    const view=()=>({key,index,total:units.length,remaining:units.length-index,lines:[...lines],mode,done:doneAt!==null,paused,elapsed});
    function lineHeight(){try{const style=host.getComputedStyle(element);return parseFloat(style.lineHeight)||parseFloat(style.fontSize)*1.25||32.5;}catch{return 32.5;}}
    function lineLimit(){const height=element?.clientHeight;return height>0?Math.max(4,Math.min(cfg.maxVisibleLines,Math.floor(height/lineHeight())-1)):cfg.maxVisibleLines;}
    function paint(opacity=1,offset=0){
      if(element){
        element.style.opacity=String(opacity);element.style.overflow='hidden';
        const doc=element.ownerDocument;
        while(element.children.length>lines.length)element.lastElementChild.remove();
        while(element.children.length<lines.length){const row=doc.createElement('div');row.style.whiteSpace='pre-wrap';row.style.overflowWrap='anywhere';row.style.minHeight='1.25em';element.appendChild(row);}
        for(let i=0;i<lines.length;i++){const row=element.children[i];const shown=offset!==0&&i===0&&lines.length>1?'':lines[i];if(row.textContent!==shown)row.textContent=shown;row.style.transform='translateY('+(-offset)+'px)';}
        fitRows();
      }
      options.onPaint?.({...view(),opacity,offset});
    }
    // 렌즈 UI는 스크롤 입력에 의존하지 않는다 — 상자가 줄어든 뒤에도 마지막 줄이 조용히 잘리지 않게
    // 넘치는 동안은 이미 지나간 맨 윗줄부터 clipped 에 보관하고, 영역이 다시 커지면 최신 줄부터 되돌린다.
    function fitRows(){
      if(!element||!(element.clientHeight>0)||typeof element.scrollHeight!=='number')return;
      let dropped=false,guard=0;
      while(element.scrollHeight>element.clientHeight&&element.children.length>1&&!shift&&guard++<64){clipped.push(lines.shift());element.firstElementChild.remove();dropped=true;}
      if(dropped){shift=null;for(let i=0;i<element.children.length;i++)element.children[i].style.transform='translateY(0px)';}
      guard=0;
      // 실제 DOM에서 scrollHeight는 clientHeight 아래로 내려가지 않으므로 여유 폭을
      // 미리 재지 않고 후보 행을 넣어 overflow를 측정한다. lineLimit 상한은 유지한다.
      while(clipped.length&&lines.length<lineLimit()&&!shift&&element.scrollHeight<=element.clientHeight&&guard++<64){
        const row=element.ownerDocument.createElement('div');row.style.whiteSpace='pre-wrap';row.style.overflowWrap='anywhere';row.style.minHeight='1.25em';row.textContent=clipped[clipped.length-1];
        element.insertBefore(row,element.firstElementChild);
        if(element.scrollHeight>element.clientHeight){row.remove();break;}
        lines.unshift(clipped.pop());
      }
    }
    function fits(text){
      if(options.fitsLine)return options.fitsLine(text);
      if(!element)return true;
      const row=element.lastElementChild;if(!row)return true;
      const old=row.textContent;row.textContent=text;const ok=row.scrollHeight<=lineHeight()+1;row.textContent=old;return ok;
    }
    function schedule(){if(frame===null&&!disposed&&!paused&&key&&(doneAt===null&&(index<units.length||firstPending||usefulPending||pendingDone||shift||sentenceScroll)||doneAt!==null&&cfg.autoFadeEnabled&&elapsed<doneAt+cfg.tailHoldMs+cfg.fadeMs))frame=raf(tick);}
    function reset(){if(frame!==null)caf(frame);frame=null;previous=null;delayedFrame=false;elapsed=credit=0;answerText='';answerComplete=true;firstUsefulUnits=0;usefulPending=firstUsefulSent=false;units=[];index=0;lines=[''];doneAt=null;pendingDone=firstPending=firstSent=false;shift=sentenceScroll=null;clipped=[];}
    function retire(){if(key){retired.add(key);if(retired.size>32)retired.delete(retired.values().next().value);}}
    function append(unit){
      const last=lines.length-1;
      if(mode==='sentence'){
        // Without Segmenter, disclose a complete sentence and automatically
        // move through its measured wrapped lines before sending completion.
        lines=[unit];paint();
        const height=element?.lastElementChild?.scrollHeight||lineHeight(),visible=element?.clientHeight||height;
        sentenceScroll={start:elapsed,offset:Math.max(0,Math.floor((height-visible)/lineHeight())*lineHeight()),duration:Math.max(1200,Array.from(unit).length*cfg.charIntervalMs)};
        return;
      }
      if(unit==='\n'||unit==='\r\n')lines.push('');
      else if(lines[last]&&!fits(lines[last]+unit))lines.push(unit);
      else lines[last]+=unit;
      if(lines.length>lineLimit())shift={start:elapsed,height:lineHeight()};
      paint();
    }
    function tick(timestamp){
      frame=null;if(disposed||paused||!key)return;
      const delta=previous===null?0:Math.max(0,timestamp-previous);previous=timestamp;
      // Discard the first suspended gap; repeated throttled frames still advance
      // with one glyph's credit, without dumping the animation backlog.
      const delayed=delta>1000,step=delayed?(delayedFrame?cfg.charIntervalMs:0):delta;
      delayedFrame=delayed;elapsed+=step;credit+=step;
      if(firstPending){firstPending=false;firstSent=true;emit('first_visible',{mode});}
      // The first useful sentence is visible only after its overflow row settles.
      if(usefulPending&&!shift){usefulPending=false;firstUsefulSent=true;emit('first_useful_visible',{mode,elapsedMs:elapsed});}
      if(sentenceScroll){
        const ratio=Math.min(1,(elapsed-sentenceScroll.start)/sentenceScroll.duration);paint(1,Math.floor(ratio*sentenceScroll.offset/lineHeight())*lineHeight());
        if(ratio>=1){sentenceScroll=null;credit=0;}schedule();return;
      }
      if(shift){const ratio=Math.min(1,(elapsed-shift.start)/200);paint(1,ratio*shift.height);if(ratio>=1){clipped.push(lines.shift());shift=null;paint();}schedule();return;}
      if(pendingDone){pendingDone=false;doneAt=elapsed;emit('presentation_done',{mode});}
      if(doneAt!==null){
        const fade=cfg.autoFadeEnabled?Math.max(0,elapsed-doneAt-cfg.tailHoldMs)/cfg.fadeMs:0;
        if(fade>0)paint(Math.max(0,1-fade));schedule();return;
      }
      if(index<units.length){
        const wait=mode==='sentence'?1200:cfg.sequentialTextEnabled?cfg.charIntervalMs:0;
        if(credit>=wait){
          credit=0;
          if(mode==='sentence'||cfg.sequentialTextEnabled){append(units[index++]);}
          else{
            // Ready text releases one measured line per frame; scrolling still preserves readability.
            do{const unit=units[index];if(lines[lines.length-1]&&!fits(lines[lines.length-1]+unit))break;append(unit);index++;}while(index<units.length&&!shift&&units[index-1]!=='\n');
            if(index<units.length&&!shift){lines.push('');if(lines.length>lineLimit())shift={start:elapsed,height:lineHeight()};paint();}
          }
          if(!firstSent)firstPending=true;
          if(!firstUsefulSent&&firstUsefulUnits>0&&index>=firstUsefulUnits)usefulPending=true;
          if(index===units.length&&answerComplete)pendingDone=true;
        }
      }
      schedule();
    }
    function accept(focus){
      if(disposed)return false;
      if(!focus||focus.active!==true){restorePoint=null;retire();reset();key='';identity=null;paint();return false;}
      if(typeof focus.serverInstanceId!=='string'||typeof focus.activationId!=='string'||!Number.isSafeInteger(focus.stateVersion))return false;
      const nextScope=JSON.stringify([focus.serverInstanceId,focus.activationId]);
      if(retiredScopes.has(nextScope))return false;
      if(server===focus.serverInstanceId&&focus.stateVersion<highestVersion)return false;
      if(server!==focus.serverInstanceId||activation!==focus.activationId){
        if(server){retiredScopes.add(JSON.stringify([server,activation]));if(retiredScopes.size>32)retiredScopes.delete(retiredScopes.values().next().value);}
        restorePoint=null;retire();reset();key='';highestVersion=-1;if(options.retainAfterPresentation)paint();
      }
      const previousVersion=highestVersion;
      server=focus.serverInstanceId;activation=focus.activationId;highestVersion=focus.stateVersion;
      cfg=settings(focus.presentation||cfg);
      // Lens retention ends at the session boundary, not at animation completion.
      if(options.retainAfterPresentation)cfg.autoFadeEnabled=false;
      const retainEmpty=options.retainAfterPresentation&&(answerComplete||focus.phase!=='WAITING'||!focus.reason);
      if(!focus.answerText&&key&&(retainEmpty||doneAt!==null&&elapsed<doneAt+cfg.tailHoldMs+cfg.fadeMs)){fitRows();schedule();return true;}
      if(!focus.answerText){if(key){restorePoint=null;retire();reset();key='';paint();}return true;}
      if(typeof focus.answerText!=='string'||Array.from(focus.answerText).length>8000||!Number.isSafeInteger(focus.answerVersion)||typeof focus.turnId!=='string')return false;
      if(focus.answerComplete!==undefined&&typeof focus.answerComplete!=='boolean')return false;
      if(focus.answerPrefixStable!==undefined&&typeof focus.answerPrefixStable!=='boolean')return false;
      const complete=focus.answerComplete!==false,stable=focus.answerPrefixStable===true;
      const next=[server,activation,focus.turnId,focus.answerVersion].join('/');
      if(next===key){
        if(focus.renderReceiptTicket&&identity.renderReceiptTicket!==focus.renderReceiptTicket){
          identity={...identity,renderReceiptTicket:focus.renderReceiptTicket};
          if(firstSent)emit('first_visible',{mode});
          if(doneAt!==null)emit('presentation_done',{mode});
        }
        if(focus.answerText===answerText&&complete===answerComplete){fitRows();schedule();return true;}
        if(focus.stateVersion<=previousVersion||answerComplete||!focus.answerText.startsWith(answerText))return false;
        const parts=segment(publicText(focus.answerText,complete),options.Segmenter===undefined?Intl.Segmenter:options.Segmenter);
        if(!complete&&!stable)parts.units.pop();
        const changedRendered=parts.units.length<index||units.slice(0,index).some((unit,i)=>unit!==parts.units[i]);
        let extendTail=false;
        if(changedRendered){
          // A byte-stable prefix can still grow its last grapheme or degraded sentence.
          // Repair only that displayed tail; every earlier unit and byte-prefix guard stays strict.
          const last=index-1,prior=units[last],grown=parts.units[last],line=lines.length-1;
          if(last<0||index!==units.length||parts.mode!==mode||typeof grown!=='string'||grown===prior||!grown.startsWith(prior)
              ||units.slice(0,last).some((unit,i)=>unit!==parts.units[i])||!lines[line]?.endsWith(prior))return false;
          if(mode==='sentence'){if(lines.length!==1||lines[0]!==prior)return false;sentenceScroll=null;}
          lines[line]=lines[line].slice(0,-prior.length);index--;extendTail=true;
        }
        answerText=focus.answerText;answerComplete=complete;units=parts.units;if(complete)restorePoint=null;
        if(extendTail)append(units[index++]);
        if(!firstUsefulUnits&&(complete||stable))firstUsefulUnits=usefulBoundary(publicText(answerText,complete));
        if(!firstUsefulSent&&firstUsefulUnits>0&&index>=firstUsefulUnits)usefulPending=true;
        if(complete&&focus.renderReceiptTicket&&!identity.renderReceiptTicket){
          identity={...identity,renderReceiptTicket:focus.renderReceiptTicket};
          if(firstSent)emit('first_visible',{mode});
        }
        pendingDone=complete&&index===units.length&&(firstSent||firstPending);schedule();return true;
      }if(retired.has(next))return false;
      if(!complete&&key&&answerComplete)restorePoint={key,answerText,answerVersion:identity.answerVersion};
      else if(complete)restorePoint=null;
      retire();reset();key=next;identity={serverInstanceId:server,activationId:activation,turnId:focus.turnId,answerVersion:focus.answerVersion,renderReceiptTicket:focus.renderReceiptTicket};
      // Snapshot the font for this answer. Settings affect the next answer without replay/reflow.
      if(element){element.style.fontSize='';const px=element.ownerDocument?.defaultView?.getComputedStyle?.(element)?.fontSize;if(px)element.style.fontSize=px;}
      const parts=segment(publicText(focus.answerText,complete),options.Segmenter===undefined?Intl.Segmenter:options.Segmenter);units=parts.units;mode=parts.mode;
      answerText=focus.answerText;answerComplete=complete;
      if(complete||stable)firstUsefulUnits=usefulBoundary(publicText(answerText,complete));
      // Keep the growing last grapheme (or degraded sentence) off the lens.
      if(!complete&&!stable)units.pop();
      if(mode!=='grapheme')emit('presentation_degraded',{mode});
      paint();schedule();return true;
    }
    // A newer failed request may explicitly restore only our exact prior complete answer.
    // Ordinary accept() keeps its retired-identity fence, including newer stale replays.
    function restore(focus){
      if(disposed||!restorePoint||answerComplete||!focus||focus.active!==true
          ||focus.serverInstanceId!==server||focus.activationId!==activation
          ||!Number.isSafeInteger(focus.stateVersion)||focus.stateVersion<=highestVersion
          ||focus.phase!=='WAITING'||typeof focus.reason!=='string'||!focus.reason.trim()
          ||focus.answerComplete===false||focus.renderReceiptTicket)return false;
      const next=[server,activation,focus.turnId,focus.answerVersion].join('/');
      if(next!==restorePoint.key||focus.answerText!==restorePoint.answerText
          ||focus.answerVersion!==restorePoint.answerVersion||focus.answerVersion>=identity.answerVersion||!retired.has(next))return false;
      retired.delete(next);const restored=accept(focus);if(!restored)retired.add(next);return restored;
    }
    function pause(value=true){if(paused===value)return;paused=value;previous=null;delayedFrame=false;credit=0;if(frame!==null)caf(frame);frame=null;if(!paused)schedule();}
    function replay(){if(!key||disposed)return;const saved=units,text=answerText,complete=answerComplete,useful=firstUsefulUnits;reset();units=saved;answerText=text;answerComplete=complete;firstUsefulUnits=useful;paint();schedule();}
    function dispose(){retire();reset();key='';disposed=true;identity=null;paint();}
    return {accept,restore,pause,replay,dispose,state:view};
  }
  return {DEFAULTS,settings,segment,createFlow,publicText,urlFreeText};
});
