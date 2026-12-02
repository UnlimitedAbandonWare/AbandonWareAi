// g2-hangul-bitmap.js — Even Realities G2 한글 비트맵 래스터라이저 (devin-g2g-hangulbmp-261103g2g).
// Meta(600x600 컬러) 수신기와 완전 분리된 신규 경로(assets/g2-display/). proposal.patch 스테이지 — 라이브 트리 미적용.
// g2e-hangulfont의 '플래너만' 상태를 완결: 임베딩된 4bpp 아틀라스(g2-hangul-atlas.js,
// 시스템 폰트 렌더 결과물)로 한글 줄을 직접 래스터 → 4bpp 프레임 → ≤288x144 image 컨테이너.
// 근거(사실/추정 분리): SDK 텍스트 컨테이너 LVGL 폰트에 한글 블록 없음(커뮤니티 표, 추정),
// imageData는 raw gray8 또는 PNG 허용·호스트가 imageToGray4(사실, sdk dist index.d.ts).
// 제약: image 컨테이너 ≤288x144, 페이지당 ≤4, isEventCapture 불가(텍스트 1 필요),
// 순차 전송(≥100ms 페이싱), send당 ~104ms 고정비(추정).
(function(root,factory){
  if(typeof module==='object'&&module.exports){
    module.exports=factory(require('./g2-hangul-atlas.js'));
  } else root.G2HangulBitmap=factory(root.G2HangulAtlas);
})(typeof globalThis!=='undefined'?globalThis:this,function(ATLAS){
  'use strict';
  const TILE_MAX_W=288,TILE_MAX_H=144,IMG_PER_PAGE=4,SEND_OVERHEAD_MS=104;
  // S9 performance 역산(추정): 풀스크린 576x288 raw ≈800ms → 0.0035ms/B + send당 104ms.
  const PER_BYTE_MS=0.0035;
  // 한글 판정: syllables + jamo + compat jamo (g2-mono-renderer.isHangulCp 와 동일 범위).
  const HANGUL_RE=/[ᄀ-ᅿ㄰-㆏가-힯]/;
  function hasHangul(text){return HANGUL_RE.test(String(text==null?'':text));}

  // ---- 아틀라스 디코드 (lazy, 1회) -------------------------------------------
  let _map=null; // cp -> glyph record(4bpp packed 128B) view
  function glyphMap(){
    if(_map)return _map;
    if(!ATLAS||!ATLAS.data||!ATLAS.cps)throw new Error('g2bitmap: atlas missing (load g2-hangul-atlas.js first)');
    const bin=typeof Buffer!=='undefined'
      ?Buffer.from(ATLAS.data,'base64')
      :Uint8Array.from(atob(ATLAS.data),function(c){return c.charCodeAt(0);});
    const gb=ATLAS.glyphBytes;
    if(bin.length<ATLAS.cps.length*gb)throw new Error('g2bitmap: atlas data truncated');
    _map=new Map();
    for(let i=0;i<ATLAS.cps.length;i++)
      _map.set(ATLAS.cps[i],bin.subarray(i*gb,(i+1)*gb));
    return _map;
  }
  function glyphOf(cp){return glyphMap().get(cp)||null;}

  // ---- 폭 모델: 한글/전각=cellW, ASCII/반각=cellW/2 ----------------------------
  function advanceOf(cp){
    if(cp===9)return ATLAS.cellW;                 // tab → 1한글 폭
    if(cp<0x20)return 0;
    if(cp>=0xFF00&&cp<=0xFF60)return ATLAS.cellW; // fullwidth forms
    if(cp>=0x1100&&cp<=0x11FF)return ATLAS.cellW;
    if(cp>=0x3000&&cp<=0x318F)return ATLAS.cellW; // CJK 구두점+호환자모
    if(cp>=0xAC00&&cp<=0xD7AF)return ATLAS.cellW; // syllables
    if(cp>=0x2E80&&cp<=0x9FFF)return ATLAS.cellW;
    return ATLAS.cellW>>1;                        // 반각(Latin 등)
  }
  function textPx(s){let w=0;for(const ch of String(s).normalize('NFC'))w+=advanceOf(ch.codePointAt(0));return w;}

  // ---- 줄 나눔: px 폭 기준 그리디 랩(+단어 내 강제 절단, 내용 손실 없음) ---------
  function layoutBitmap(text,opts){
    const o=Object.assign({width:576,padX:8,pitch:20,height:288},opts);
    const maxW=o.width-2*o.padX;
    const lines=[];let cur='',curPx=0;
    const flush=function(){lines.push(cur);cur='';curPx=0;};
    for(const ch of String(text==null?'':text).normalize('NFC')){
      if(ch==='\n'){flush();continue;}
      const adv=advanceOf(ch.codePointAt(0));
      if(adv===0)continue;
      if(curPx+adv>maxW){
        if(!cur.length){cur=ch;curPx=adv;flush();continue;} // 초폭 글리프 방어
        flush();
      }
      cur+=ch;curPx+=adv;
    }
    if(cur.length||!lines.length)flush();
    const maxLines=Math.floor(o.height/o.pitch);
    return {lines:lines.slice(0,maxLines),dropped:Math.max(0,lines.length-maxLines),
      lineCount:Math.min(lines.length,maxLines),maxLines:maxLines,pitch:o.pitch,
      colsHangul:Math.floor(maxW/ATLAS.cellW),maxWidthPx:maxW};
  }

  // ---- 래스터: 레벨 프레임(0..15) → 4bpp packed → raw gray8 -------------------
  function renderLevels(text,opts){
    const o=Object.assign({width:576,height:288,padX:8,padTop:2,pitch:20},opts);
    const lay=layoutBitmap(text,o);
    const frame=new Uint8Array(o.width*o.height);
    const m=glyphMap(),cw=ATLAS.cellW,chh=ATLAS.cellH,half=cw>>1;
    for(let li=0;li<lay.lines.length;li++){
      const y0=o.padTop+li*o.pitch;
      if(y0+chh>o.height)break;
      let x=o.padX;
      for(const ch of lay.lines[li]){
        const cp=ch.codePointAt(0),adv=advanceOf(cp);
        if(x+adv>o.width-o.padX)break;
        const g=m.get(cp);
        if(g){ // 반각 글리프는 셀 좌측 반만 사용(폰트가 전각 셀 중앙 렌더 — 폭 half로 클립)
          const gx=adv<cw?0:0;
          for(let y=0;y<chh;y++){
            const fy=y0+y;if(fy<0||fy>=o.height)continue;
            for(let x2=0;x2<adv;x2++){
              const sx=gx+x2,b=g[(y*cw+sx)>>1];
              const lv=(sx&1)?b&15:(b>>4)&15;
              if(lv)frame[fy*o.width+x+x2]=lv;
            }
          }
        }
        x+=adv;
      }
    }
    return {frame,width:o.width,height:o.height,lines:lay.lines,dropped:lay.dropped,pitch:o.pitch};
  }
  // 레벨 프레임 → 4bpp packed (하이 니블 선행, stride=ceil(w/2)) — g2-mono-renderer.toMono 와 동일 포맷.
  function pack4bpp(levels,w,h){
    const stride=(w+1)>>1,bits=new Uint8Array(stride*h);let on=0;
    for(let y=0;y<h;y++)for(let x=0;x<w;x++){
      const lv=levels[y*w+x]&15;
      if(lv){bits[y*stride+(x>>1)]|=lv<<((x&1)?0:4);on++;}
    }
    return {bits,width:w,height:h,stride:stride,levels:16,onCount:on};
  }
  function levelAt(mono,x,y){return (mono.bits[y*mono.stride+(x>>1)]>>((x&1)?0:4))&0xF;}
  function levelsToGray8(levels){
    const out=new Uint8Array(levels.length);
    for(let i=0;i<levels.length;i++)out[i]=(levels[i]&15)*17; // 0..15 → 0..255
    return out;
  }
  function renderHangul4bpp(text,opts){
    const r=renderLevels(text,opts);
    const mono=pack4bpp(r.frame,r.width,r.height);
    mono.lines=r.lines;mono.dropped=r.dropped;
    return mono;
  }

  // ---- image 컨테이너 경로 (SDK: ≤288x144, ≤4/page, sequential update) --------
  function planImageGrid(w,h){
    if(!(w>0)||!(h>0))throw new Error('g2bitmap: bad canvas');
    const cols=Math.ceil(w/TILE_MAX_W),rows=Math.ceil(h/TILE_MAX_H);
    if(cols*rows>IMG_PER_PAGE)throw new Error('g2bitmap: canvas exceeds '+IMG_PER_PAGE+' image containers');
    const tiles=[];
    for(let r=0;r<rows;r++)for(let c=0;c<cols;c++)
      tiles.push({x:c*TILE_MAX_W,y:r*TILE_MAX_H,
        width:Math.min(TILE_MAX_W,w-c*TILE_MAX_W),height:Math.min(TILE_MAX_H,h-r*TILE_MAX_H)});
    return tiles;
  }
  function sliceTiles(gray8,w,h,tiles){
    return tiles.map(function(t){
      const px=new Uint8Array(t.width*t.height);
      for(let y=0;y<t.height;y++)
        px.set(gray8.subarray((t.y+y)*w+t.x,(t.y+y)*w+t.x+t.width),y*t.width);
      return {container:{xPosition:t.x,yPosition:t.y,width:t.width,height:t.height},
        imageData:Array.from(px)};
    });
  }
  function estimateImageSendMs(tileCount,totalBytes){
    return Math.round(tileCount*SEND_OVERHEAD_MS+totalBytes*PER_BYTE_MS);
  }
  // RGBA → gray8 (BT.601, 알파는 black 위 합성) — 외부 래스터 입력용 호환 경로.
  function rgbaToGray8(rgba,w,h){
    if(!rgba||rgba.length<w*h*4)throw new Error('g2bitmap: bad frame');
    const out=new Uint8Array(w*h);
    for(let i=0,p=0;i<w*h;i++,p+=4){
      const a=rgba[p+3]/255;
      out[i]=clamp8((19595*(rgba[p]*a)+38470*(rgba[p+1]*a)+7471*(rgba[p+2]*a)+32768)>>16);
    }
    return out;
  }
  function clamp8(v){return v<0?0:v>255?255:v;}

  // ---- 페이지 계획/렌더 --------------------------------------------------------
  // planHangulPage: 래스터 없는 결정/계획만 (g2e-hangulfont 계약 유지).
  function planHangulPage(text,opts){
    const o=Object.assign({canvas:{width:576,height:288},rows:2},opts);
    if(!hasHangul(text))return {mode:'text',text:String(text==null?'':text)};
    const gridH=Math.min(o.canvas.height,o.rows*TILE_MAX_H);
    const tiles=planImageGrid(o.canvas.width,gridH);
    const bytes=tiles.reduce(function(s,t){return s+t.width*t.height;},0);
    return {mode:'bitmap',tiles:tiles,grayBytes:bytes,estSendMs:estimateImageSendMs(tiles.length,bytes),
      eventText:' '}; // isEventCapture용 공백 텍스트 컨테이너
  }
  // renderHangulPage: 한글 줄 → gray8 타일 imageData (호스트 imageToGray4 경로).
  // opts.rows: 렌더 존 높이 = rows*144 (기본 2 → 576x144 힌트 존, 하단은 텍스트/상태 영역).
  function renderHangulPage(text,opts){
    const o=Object.assign({canvas:{width:576,height:288},rows:2,padX:8,pitch:20},opts);
    if(!hasHangul(text))return {mode:'text',text:String(text==null?'':text)};
    const w=o.canvas.width,h=Math.min(o.canvas.height,o.rows*TILE_MAX_H);
    const r=renderLevels(text,{width:w,height:h,padX:o.padX,pitch:o.pitch});
    const tiles=planImageGrid(w,h);
    const gray8=levelsToGray8(r.frame);
    const slices=sliceTiles(gray8,w,h,tiles);
    const bytes=slices.reduce(function(s,t){return s+t.imageData.length;},0);
    return {mode:'bitmap',tiles:slices,grayBytes:bytes,lines:r.lines,dropped:r.dropped,
      estSendMs:estimateImageSendMs(slices.length,bytes),eventText:' '};
  }

  return {TILE_MAX_W,TILE_MAX_H,IMG_PER_PAGE,SEND_OVERHEAD_MS,HANGUL_RE,
    hasHangul,advanceOf,textPx,layoutBitmap,renderLevels,pack4bpp,levelAt,
    levelsToGray8,renderHangul4bpp,planImageGrid,sliceTiles,estimateImageSendMs,
    rgbaToGray8,planHangulPage,renderHangulPage,glyphOf};
});
