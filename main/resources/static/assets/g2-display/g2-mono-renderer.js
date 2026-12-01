// g2-mono-renderer.js — Even Realities G2 전용 컬러→4bpp 모노 그린(16레벨) 변환 유틸.
// Meta(600x600 컬러) 수신기와 완전 분리된 신규 경로(assets/g2-display/). proposal.patch 스테이지 — 라이브 트리 미적용.
// 261103g2판 재절단: 640x400/panel·1bpp 가정 폐기 → 안쪽당 576x288, 4bpp/16레벨(SSOT: devin-g2b-fix576-261103g2b/DESIGN.md §0).
(function(root,factory){
  if(typeof module==='object'&&module.exports)module.exports=factory();
  else root.G2MonoRenderer=factory();
})(typeof globalThis!=='undefined'?globalThis:this,function(){
  'use strict';
  // SDK 앱 컨테이너 = 눈 한쪽당 576x288, 모노 그린 4bit(16레벨), additive: black=off/투명(사실 근거: g2b DESIGN §0).
  // per-eye 의미론: 서버는 한쪽 눈의 576x288만 사전 레이아웃하고 SDK가 양안 합성 — 1152-wide 버퍼 금지.
  // 물리 패널 치수는 벤더 인용 부재로 단정하지 않음(panel 키 삭제 — g2b §2 지시).
  const G2_SPEC={canvas:{width:576,height:288},perEye:true,color:'mono-green',bitsPerPixel:4,levels:16,additiveBlack:true};
  const DEFAULTS={mode:'linear',invert:false,emojiFallback:'',minSep:4,threshold:128,hangulPolicy:'romanize'};
  // 4x4 ordered Bayer — 텍스트/UI는 linear 양자화, 이미지 계열만 ordered dither.
  // Floyd-Steinberg는 프레임 간 오차 확산으로 HUD 잔상/깜빡임 위험이 있어 제외(사실: FS는 결정론이지만 누적 패턴이 프레임 의존).
  const BAYER4=[[0,8,2,10],[12,4,14,6],[3,11,1,9],[15,7,13,5]];
  // BT.601 luma 정수 근사(<<16 스케일, 반올림) — 결정론 보장. Rec.709는 녹채널 가중이 낮아 그린 패널에서 어둡게 나와 기각.
  function luma(r,g,b){return (19595*r+38470*g+7471*b+32768)>>16;}
  function clamp8(v){return v<0?0:v>255?255:v;}
  function clamp15(v){return v<0?0:v>15?15:v;}
  // luma 0..255 → 그린 레벨 0..15 (스텝 17, 최근접).
  function lumaToLevel(lum){return Math.round(lum*15/255);}
  const NAMED={black:[0,0,0],white:[255,255,255],red:[255,0,0],green:[0,128,0],blue:[0,0,255],yellow:[255,255,0],cyan:[0,255,255],magenta:[255,0,255],gray:[128,128,128],grey:[128,128,128],transparent:[0,0,0,0]};
  function parseColor(css){
    if(css==null)return null;const s=String(css).trim().toLowerCase();
    if(!s)return null;
    if(Object.prototype.hasOwnProperty.call(NAMED,s)){const c=NAMED[s];return {r:c[0],g:c[1],b:c[2],a:c.length>3?c[3]:255};}
    let m=/^#([0-9a-f]{3,4})$/.exec(s);
    if(m){const h=m[1];return {r:parseInt(h[0]+h[0],16),g:parseInt(h[1]+h[1],16),b:parseInt(h[2]+h[2],16),a:h.length===4?parseInt(h[3]+h[3],16):255};}
    m=/^#([0-9a-f]{6})([0-9a-f]{2})?$/.exec(s);
    if(m)return {r:parseInt(m[1].slice(0,2),16),g:parseInt(m[1].slice(2,4),16),b:parseInt(m[1].slice(4,6),16),a:m[2]?parseInt(m[2],16):255};
    m=/^rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})(?:\s*,\s*([\d.]+))?\s*\)$/.exec(s);
    if(m)return {r:clamp8(+m[1]),g:clamp8(+m[2]),b:clamp8(+m[3]),a:m[4]!=null?Math.round(Math.min(1,Math.max(0,+m[4]))*255):255};
    return null;
  }
  // additive 디스플레이: 알파는 black(=소등) 위 합성 후 판정 — Meta도 동일 의미론(T0: black=transparent).
  function compositeOverBlack(c){const a=(c.a==null?255:c.a)/255;return {r:c.r*a,g:c.g*a,b:c.b*a};}
  // CSS 색 → 그린 레벨 0..15. 미해석 색은 0(소등) — 모노 HUD에서 오점등보다 소등이 안전.
  function cssToLevel(css,opts){
    const o=Object.assign({},DEFAULTS,opts);
    const c=parseColor(css);
    if(!c)return o.invert?15:0;
    const p=compositeOverBlack(c);
    const lv=lumaToLevel(luma(p.r,p.g,p.b));
    return o.invert?15-lv:lv;
  }
  // 구형 호출자 호환(threshold 의미론 유지) — 신규 코드는 cssToLevel 사용.
  function cssToBit(css,opts){
    const o=Object.assign({},DEFAULTS,opts);
    const c=parseColor(css);
    if(!c)return o.invert?1:0;
    const p=compositeOverBlack(c),on=luma(p.r,p.g,p.b)>=o.threshold;
    return (on!==o.invert)?1:0;
  }
  // RGBA 프레임→4bpp packed(하이 니블 선행, stride=ceil(w/2)).
  // mode:'linear'(텍스트/UI 기본, 최근접 양자화)|'bayer4'(이미지 ordered)|'threshold'(0/15 이진).
  function toMono(rgba,width,height,opts){
    const o=Object.assign({},DEFAULTS,opts);
    if(!rgba||!(width>0)||!(height>0))throw new Error('g2mono: bad frame');
    const stride=(width+1)>>1,bits=new Uint8Array(stride*height);let on=0;
    for(let y=0;y<height;y++)for(let x=0;x<width;x++){
      const i=(y*width+x)*4,a=rgba[i+3]/255;
      const lum=luma(rgba[i]*a,rgba[i+1]*a,rgba[i+2]*a);
      let lv;
      if(o.mode==='bayer4')lv=(lum*16+17*BAYER4[y&3][x&3]+8)/272|0; // level=floor(lum/17+(B+.5)/16)
      else if(o.mode==='threshold')lv=lum>=o.threshold?15:0;
      else lv=lumaToLevel(lum);
      lv=clamp15(o.invert?15-lv:lv);
      if(lv){bits[y*stride+(x>>1)]|=lv<<((x&1)?0:4);on++;}
    }
    return {bits,width,height,stride,levels:16,onCount:on};
  }
  function levelAt(mono,x,y){return (mono.bits[y*mono.stride+(x>>1)]>>((x&1)?0:4))&0xF;}
  // 이모지/아이콘 폴백: G2 SDK 폰트는 컬러 이모지·VS16·ZWJ 미지원 → 알려진 아이콘은 ASCII 치환, 잔여는 제거/fallback 토큰.
  const ICON_FALLBACK={'\u2713':'OK','\u2714':'OK','\u2717':'X','\u2718':'X','\u2192':'->','\u2190':'<-','\u2191':'^','\u2193':'v','\u2605':'*','\u2606':'*','\u25CF':'o','\u25CB':'o','\u25A0':'#','\u25B6':'>','\u25C0':'<','\u2026':'...','\u26A0':'!','\u2764':'<3','\uD83D\uDC4D':'+1','\uD83D\uDC4E':'-1'};
  const EMOJI_RE=/[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}\u{FE0F}\u{200D}]/gu;
  // 한글 정책(devin-g2d-hangul-261103g2d; 기본 romanize 확정 devin-g2g-hangulbmp-261103g2g):
  // 펌웨어 LVGL 폰트표에 한글 블록이 없어 기기가 조용히 드롭(sdkfacts F12/F13, 추정 — 실기기
  // 확인 필요). romanize=국립국어원 로마자 표기(실기기 glyph probe 전 기본·가독 폴백),
  // keep=probe 전용 원문 통과, drop=삭제. 한글 비트맵 경로 = g2-hangul-bitmap.js.
  const RR_L=['g','kk','n','d','tt','r','m','b','pp','s','ss','','j','jj','ch','k','t','p','h'];
  const RR_V=['a','ae','ya','yae','eo','e','yeo','ye','o','wa','wae','oe','yo','u','wo','we','wi','yu','eu','ui','i'];
  const RR_T=['','k','k','k','n','n','n','t','l','l','l','l','l','l','l','l','m','p','p','t','t','ng','t','t','k','t','p','t'];
  function romanizeHangul(ch){
    const cp=ch.codePointAt(0);
    if(cp<0xAC00||cp>0xD7A3)return ch;
    const s=cp-0xAC00;
    return RR_L[(s/588)|0]+RR_V[((s%588)/28)|0]+RR_T[s%28];
  }
  function isHangulCp(cp){return (cp>=0x1100&&cp<=0x11FF)||(cp>=0x3130&&cp<=0x318F)||(cp>=0xAC00&&cp<=0xD7AF);}
  // 기기 표시 예측 모델(S9 표, 추정): 표시 가능 = Latin-1·0x2000-0xFFEF(한글 제외).
  function fwDropped(cp){
    if(cp<0x100)return false;
    return isHangulCp(cp)||cp>=0x1F000||(cp>0xFF&&cp<0x2000)||(cp>0xFFEF&&cp<0x1F000);
  }
  function firmwareVisibleText(s){return [...String(s)].filter(ch=>!fwDropped(ch.codePointAt(0))).join('');}
  function sanitizeText(text,opts){
    const o=Object.assign({},DEFAULTS,opts);
    let s=String(text==null?'':text).normalize('NFC');
    for(const k of Object.keys(ICON_FALLBACK))s=s.split(k).join(ICON_FALLBACK[k]);
    s=s.replace(EMOJI_RE,o.emojiFallback);
    const hp=o.hangulPolicy||'romanize';
    if(hp==='romanize')s=[...s].map(romanizeHangul).join('');
    if(hp==='drop'||hp==='romanize')s=[...s].filter(ch=>!isHangulCp(ch.codePointAt(0))).join('');
    return s.replace(/[ \t]{2,}/g,' ').replace(/ ?\n ?/g,'\n').trim();
  }
  // 16레벨 대비 규칙: fg/bg 레벨 차이가 minSep 미만이면 fg를 밝기 우세 방향으로 minSep만큼 재배정, 완전 동률은 preferOn.
  function contrastFix(fgCss,bgCss,opts){
    const o=Object.assign({minSep:4,preferOn:true},opts);
    const fl=cssToLevel(fgCss),bl=cssToLevel(bgCss);
    if(Math.abs(fl-bl)>=o.minSep)return {level:fl,separated:true};
    const up=clamp15(bl+o.minSep),down=Math.max(0,bl-o.minSep);
    const level=fl>bl?up:fl<bl?down:(o.preferOn?up:down);
    return {level,separated:false};
  }
  // 디버그/검증용 ASCII 미리보기(16단계 램프, ' '=소등 … 'M'=최대).
  const RAMP16=' .:-=+*xX#%@$&WM';
  function asciiPreview(mono){
    const rows=[];
    for(let y=0;y<mono.height;y++){let line='';
      for(let x=0;x<mono.width;x++)line+=RAMP16[levelAt(mono,x,y)];
      rows.push(line);}
    return rows.join('\n');
  }
  return {G2_SPEC,DEFAULTS,BAYER4,RAMP16,luma,clamp8,clamp15,lumaToLevel,parseColor,compositeOverBlack,cssToLevel,cssToBit,toMono,levelAt,sanitizeText,romanizeHangul,isHangulCp,fwDropped,firmwareVisibleText,contrastFix,asciiPreview};
});
