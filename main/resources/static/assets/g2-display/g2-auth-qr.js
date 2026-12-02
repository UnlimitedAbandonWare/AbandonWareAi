// g2-auth-qr.js — Even Realities G2 전용 OAuth 로그인 QR 카드 렌더러.
// Meta(600x600 컬러) 수신기와 완전 분리된 신규 경로(display/g2/). proposal.patch 스테이지 — 라이브 트리 미적용.
// 576x288/eye, mono green 4bpp(16레벨), additive black=off — g2-mono-renderer.js와 동일 패킹(하이 니블 선행, stride=ceil(w/2)).
// 외부 의존성 없음: 소형 순수 JS QR 인코더 내장(byte mode, ECC L/M/Q/H, version 1..10 — ISO/IEC 18004 표).
// 토큰/실제 로그인 URL은 이 모듈의 입력 경계 밖 — 호출자가 placeholder URL을 포함한 문자열만 넘긴다.
(function(root,factory){
  if(typeof module==='object'&&module.exports)module.exports=factory();
  else root.G2AuthQr=factory();
})(typeof globalThis!=='undefined'?globalThis:this,function(){
'use strict';
const W=576,H=288,BPP=4,LEVELS=16;

// ---------- ISO/IEC 18004 표 (version 1..10, ECC L/M/Q/H) ----------
// 값: [블록당 EC 코드워드 수, [그룹1 블록수,그룹1 데이터CW], ([그룹2 블록수,그룹2 데이터CW])?]
const EC_TABLE={
  1:{L:[7,[[1,19]]],M:[10,[[1,16]]],Q:[13,[[1,13]]],H:[17,[[1,9]]]},
  2:{L:[10,[[1,34]]],M:[16,[[1,28]]],Q:[22,[[1,22]]],H:[28,[[1,16]]]},
  3:{L:[15,[[1,55]]],M:[26,[[1,44]]],Q:[18,[[2,17]]],H:[22,[[2,13]]]},
  4:{L:[20,[[1,80]]],M:[18,[[2,32]]],Q:[26,[[2,24]]],H:[16,[[4,9]]]},
  5:{L:[26,[[1,108]]],M:[24,[[2,43]]],Q:[18,[[2,15],[2,16]]],H:[22,[[2,11],[2,12]]]},
  6:{L:[18,[[2,68]]],M:[16,[[4,27]]],Q:[24,[[4,19]]],H:[28,[[4,15]]]},
  7:{L:[20,[[2,78]]],M:[18,[[4,31]]],Q:[18,[[2,14],[4,15]]],H:[26,[[4,13],[1,14]]]},
  8:{L:[24,[[2,97]]],M:[22,[[2,38],[2,39]]],Q:[22,[[4,18],[2,19]]],H:[26,[[4,14],[2,15]]]},
  9:{L:[30,[[2,116]]],M:[22,[[3,36],[2,37]]],Q:[20,[[4,16],[4,17]]],H:[24,[[4,12],[4,13]]]},
 10:{L:[18,[[2,68],[2,69]]],M:[26,[[4,43],[1,44]]],Q:[24,[[6,19],[2,20]]],H:[28,[[6,15],[2,16]]]}
};
const ALIGN=[null,[],[6,18],[6,22],[6,26],[6,30],[6,34],[6,22,38],[6,24,42],[6,26,46],[6,28,50]];
const FORMAT_ECL={M:0,L:1,H:2,Q:3}; // formatBits 필드(ISO 표 2bit)
const MAX_VERSION=10;

// ---------- GF(2^8), 소인수 0x11D ----------
const EXP=new Uint8Array(512),LOG=new Uint8Array(256);
(function(){let x=1;for(let i=0;i<255;i++){EXP[i]=x;LOG[x]=i;x<<=1;if(x&0x100)x^=0x11D;}for(let i=255;i<512;i++)EXP[i]=EXP[i-255];})();
function gfMul(a,b){return a&&b?EXP[LOG[a]+LOG[b]]:0;}
// 제수 다항식 계수(차수 deg) — nayuki 방식.
function rsDivisor(deg){
  const result=new Array(deg).fill(0);result[deg-1]=1;let root=1;
  for(let i=0;i<deg;i++){
    for(let j=0;j<deg;j++){result[j]=gfMul(result[j],root);if(j+1<deg)result[j]^=result[j+1];}
    root=gfMul(root,2);
  }
  return result;
}
function rsRemainder(data,divisor){
  const result=new Array(divisor.length).fill(0);
  for(const b of data){
    const factor=(b^result.shift())&0xFF;result.push(0);
    for(let j=0;j<result.length;j++)result[j]^=gfMul(divisor[j],factor);
  }
  return result;
}

// ---------- 비트 버퍼 ----------
function BitBuf(){this.bits=[];}
BitBuf.prototype.put=function(val,len){
  if(len<0||len>31||val>>>len)throw new Error('g2authqr: bad bit append');
  for(let i=len-1;i>=0;i--)this.bits.push((val>>>i)&1);
};
BitBuf.prototype.bytes=function(){
  const out=new Uint8Array(Math.ceil(this.bits.length/8));
  for(let i=0;i<this.bits.length;i++)out[i>>3]|=this.bits[i]<<(7-(i&7));
  return out;
};

function utf8Bytes(text){
  if(typeof TextEncoder==='function')return new TextEncoder().encode(text);
  const s=unescape(encodeURIComponent(text));const out=new Uint8Array(s.length);
  for(let i=0;i<s.length;i++)out[i]=s.charCodeAt(i);return out;
}

// ---------- QR 인코더 ----------
// encode(text, ecc, opts) → {version,size,modules:Uint8Array(row-major 0/1),mask,ecc}
function encode(text,ecc,opts){
  ecc=ecc||'M';opts=opts||{};
  const data=utf8Bytes(String(text==null?'':text));
  const minV=opts.minVersion||1,maxV=opts.maxVersion||MAX_VERSION;
  if(!FORMAT_ECL.hasOwnProperty(ecc))throw new Error('g2authqr: bad ecc');
  let version=0,table=null;
  for(let v=minV;v<=maxV;v++){
    const t=EC_TABLE[v][ecc];
    const dataCw=t[1].reduce((s,g)=>s+g[0]*g[1],0);
    const ccBits=v<10?8:16;
    if(4+ccBits+data.length*8<=dataCw*8){version=v;table=t;break;}
  }
  if(!version)throw new Error('g2authqr: payload too large for version<='+maxV+'/'+ecc);
  const size=17+4*version;
  const dataCw=table[1].reduce((s,g)=>s+g[0]*g[1],0);
  // 데이터 비트스트림: byte mode(0100) + 길이 + 데이터 + 종단 + 패딩(0xEC/0x11).
  const bb=new BitBuf();const ccBits=version<10?8:16;
  bb.put(0x4,4);bb.put(data.length,ccBits);
  for(const b of data)bb.put(b,8);
  const capacity=dataCw*8;
  bb.put(0,Math.min(4,capacity-bb.bits.length));
  while(bb.bits.length%8)bb.put(0,1);
  for(let pad=0xEC;bb.bits.length<capacity;pad^=0xEC^0x11)bb.put(pad,8);
  // 블록 분할 + RS + 인터리브.
  const all=bb.bytes(),blocks=[];let off=0;
  for(const group of table[1])for(let i=0;i<group[0];i++){
    const dc=group[1];blocks.push({data:all.slice(off,off+dc)});off+=dc;
  }
  const divisor=rsDivisor(table[0]);
  for(const bl of blocks)bl.ec=rsRemainder(bl.data,divisor);
  const maxData=Math.max.apply(null,blocks.map(b=>b.data.length));
  const maxEc=table[0],codewords=[];
  for(let i=0;i<maxData;i++)for(const bl of blocks)if(i<bl.data.length)codewords.push(bl.data[i]);
  for(let i=0;i<maxEc;i++)for(const bl of blocks)codewords.push(bl.ec[i]);
  // 매트릭스 + 함수 패턴.
  const mods=new Uint8Array(size*size),func=new Uint8Array(size*size);
  function setF(x,y,v){mods[y*size+x]=v?1:0;func[y*size+x]=1;}
  function finder(cx,cy){
    for(let dy=-1;dy<=7;dy++)for(let dx=-1;dx<=7;dx++){
      const x=cx+dx,y=cy+dy;if(x<0||y<0||x>=size||y>=size)continue;
      const on=dx>=0&&dx<=6&&dy>=0&&dy<=6&&(dx===0||dx===6||dy===0||dy===6||(dx>=2&&dx<=4&&dy>=2&&dy<=4));
      setF(x,y,on);
    }
  }
  finder(0,0);finder(size-7,0);finder(0,size-7);
  const align=ALIGN[version];
  for(const ay of align)for(const ax of align){
    const overFinder=(ax===6&&ay===6)||(ax===6&&ay===size-7)||(ax===size-7&&ay===6);
    if(overFinder)continue;
    for(let dy=-2;dy<=2;dy++)for(let dx=-2;dx<=2;dx++)
      setF(ax+dx,ay+dy,Math.max(Math.abs(dx),Math.abs(dy))!==1);
  }
  for(let i=8;i<size-8;i++){setF(6,i,i%2===0);setF(i,6,i%2===0);}
  function formatBits(mask){
    const d=(FORMAT_ECL[ecc]<<3)|mask;let rem=d;
    for(let i=0;i<10;i++)rem=(rem<<1)^(((rem>>>9)&1)*0x537);
    return ((d<<10)|rem)^0x5412;
  }
  function drawFormat(mask){
    const bits=formatBits(mask);
    for(let i=0;i<=5;i++)setF(8,i,(bits>>>i)&1);
    setF(8,7,(bits>>>6)&1);setF(8,8,(bits>>>7)&1);setF(7,8,(bits>>>8)&1);
    for(let i=9;i<15;i++)setF(14-i,8,(bits>>>i)&1);
    for(let i=0;i<8;i++)setF(size-1-i,8,(bits>>>i)&1);
    for(let i=8;i<15;i++)setF(8,size-15+i,(bits>>>i)&1);
    setF(8,size-8,1); // dark module
  }
  function drawVersion(){
    if(version<7)return;
    let rem=version;
    for(let i=0;i<12;i++)rem=(rem<<1)^(((rem>>>11)&1)*0x1F25);
    const bits=(version<<12)|rem;
    for(let i=0;i<18;i++){
      const bit=(bits>>>i)&1,a=size-11+i%3,b=(i/3)|0;
      setF(a,b,bit);setF(b,a,bit);
    }
  }
  function drawData(){
    let i=0;const bits=codewords.length*8;
    for(let right=size-1;right>=1;right-=2){
      if(right===6)right=5;
      for(let vert=0;vert<size;vert++){
        for(let j=0;j<2;j++){
          const x=right-j,up=((right+1)&2)===0,y=up?size-1-vert:vert;
          if(!func[y*size+x]&&i<bits){mods[y*size+x]=(codewords[i>>>3]>>>(7-(i&7)))&1;i++;}
        }
      }
    }
  }
  const MASKS=[
    (x,y)=>(x+y)%2===0,(x,y)=>y%2===0,(x,y)=>x%3===0,(x,y)=>(x+y)%3===0,
    (x,y)=>(((x/3)|0)+((y/2)|0))%2===0,(x,y)=>(x*y)%2+(x*y)%3===0,
    (x,y)=>((x*y)%2+(x*y)%3)%2===0,(x,y)=>((x+y)%2+(x*y)%3)%2===0
  ];
  function penalty(){
    let pen=0;
    for(let y=0;y<size;y++){let run=1;for(let x=1;x<size;x++){if(mods[y*size+x]===mods[y*size+x-1])run++;else{if(run>=5)pen+=run-2;run=1;}}if(run>=5)pen+=run-2;}
    for(let x=0;x<size;x++){let run=1;for(let y=1;y<size;y++){if(mods[y*size+x]===mods[(y-1)*size+x])run++;else{if(run>=5)pen+=run-2;run=1;}}if(run>=5)pen+=run-2;}
    for(let y=0;y<size-1;y++)for(let x=0;x<size-1;x++){
      const v=mods[y*size+x];
      if(v===mods[y*size+x+1]&&v===mods[(y+1)*size+x]&&v===mods[(y+1)*size+x+1])pen+=3;
    }
    for(let y=0;y<size;y++)for(let x=0;x+6<size;x++){
      let ok=true;for(let k=0;k<7;k++)if(mods[y*size+x+k]!==[1,0,1,1,1,0,1][k]){ok=false;break;}
      if(!ok)continue;
      let pre=x>=4,post=x+11<=size;
      if(pre)for(let k=1;k<=4;k++)if(mods[y*size+x-k]){pre=false;break;}
      if(post)for(let k=7;k<=10;k++)if(mods[y*size+x+k]){post=false;break;}
      if(pre||post)pen+=40;
    }
    for(let x=0;x<size;x++)for(let y=0;y+6<size;y++){
      let ok=true;for(let k=0;k<7;k++)if(mods[(y+k)*size+x]!==[1,0,1,1,1,0,1][k]){ok=false;break;}
      if(!ok)continue;
      let pre=y>=4,post=y+11<=size;
      if(pre)for(let k=1;k<=4;k++)if(mods[(y-k)*size+x]){pre=false;break;}
      if(post)for(let k=7;k<=10;k++)if(mods[(y+k)*size+x]){post=false;break;}
      if(pre||post)pen+=40;
    }
    let dark=0;for(let i=0;i<size*size;i++)dark+=mods[i];
    pen+=Math.floor(Math.abs(dark*20-size*size*10)/(size*size))*10;
    return pen;
  }
  drawVersion();drawFormat(0);drawData(); // 포맷 셀을 데이터 배치 전 함수 모듈로 선점 — 이후 drawFormat이 덮어씀
  const snapshot=mods.slice();
  let bestMask=0,bestPen=Infinity;
  for(let m=0;m<8;m++){
    mods.set(snapshot);
    for(let y=0;y<size;y++)for(let x=0;x<size;x++)
      if(!func[y*size+x]&&MASKS[m](x,y))mods[y*size+x]^=1;
    drawFormat(m);
    const p=penalty();if(p<bestPen){bestPen=p;bestMask=m;}
  }
  mods.set(snapshot);
  for(let y=0;y<size;y++)for(let x=0;x<size;x++)
    if(!func[y*size+x]&&MASKS[bestMask](x,y))mods[y*size+x]^=1;
  drawFormat(bestMask);
  return {version,size,modules:mods,mask:bestMask,ecc,formatBits:formatBits(bestMask)};
}

// ---------- 5x7 폰트 (A-Z 0-9 + 소수 기호, 열 방향 아님: 7행×5열 비트맵) ----------
// 각 글자 = 35비트 문자열(위 행부터). 소문자는 대문자로 매핑 — 상태 라벨은 대문자만 쓴다.
const FONT={
 'A':"01110100011000111111100011000110001",'B':"11110100011000111110100011000111110",
 'C':"01110100011000010000100001000101110",'D':"11110100011000110001100011000111110",
 'E':"11111100001000011110100001000011111",'F':"11111100001000011110100001000010000",
 'G':"01110100011000010111100011000101111",'H':"10001100011000111111100011000110001",
 'I':"01110001000010000100001000010001110",'J':"00111000100001000010000101001001100",
 'K':"10001100101010011000101001001010001",'L':"10000100001000010000100001000011111",
 'M':"10001110111010110101100011000110001",'N':"10001100011100110101100111000110001",
 'O':"01110100011000110001100011000101110",'P':"11110100011000111110100001000010000",
 'Q':"01110100011000110001101011001001101",'R':"11110100011000111110101001001010001",
 'S':"01111100001000001110000010000111110",'T':"11111001000010000100001000010000100",
 'U':"10001100011000110001100011000101110",'V':"10001100011000110001100010101000100",
 'W':"10001100011000110101101011010101010",'X':"10001100010101000100010101000110001",
 'Y':"10001100010101000100001000010000100",'Z':"11111000010001000100010001000011111",
 '0':"01110100011001110101110011000101110",'1':"00100011000010000100001000010001110",
 '2':"01110100010000100110010001000011111",'3':"11111000100010000010000011000101110",
 '4':"00010001100101010010111110001000010",'5':"11111100001111000001000011000101110",
 '6':"00110010001000011110100011000101110",'7':"11111000010001000100010000100001000",
 '8':"01110100011000101110100011000101110",'9':"01110100011000101111000010001001100",
 ' ':"00000000000000000000000000000000000",'.':"00000000000000000000000000110001100",
 ',':"00000000000000000000011000010001000",':':"00000011000110000000011000110000000",
 ';':"00000011000110000000011000010001000",'-':"00000000000000011111000000000000000",
 '_':"00000000000000000000000000000011111",'/':"00001000100001000100010000100010000",
 '%':"11001110100001000100010000101110011",'!':"00100001000010000100001000000000100",
 '?':"01110100010000100010001000000000100",'+':"00000001000010011111001000010000000",
 '=':"00000000001111100000111110000000000",'(':"00010001000100001000010000010000010",
 ')':"01000001000001000010000100010001000","'":"00100001000100000000000000000000000"
};
function glyph(ch){return FONT[ch]||FONT[ch.toUpperCase()]||null;}
function textWidth(text,scale){let w=0;for(const ch of text)w+=glyph(ch)?6*scale:0;return w>0?w-scale:0;}

// ---------- 카드 렌더 ----------
// renderAuthCard({url,ecc,lines,quietZone,minModulePx,maxVersion,polarity,cardLevel,padX,padY,textScale})
// → {width:576,height:288,bpp:4,stride,bits,levels:16,meta:{version,size,scale,mask,card:{x,y,w,h},lines}}
// polarity 'card'(기본): 밝은 카드 배경(15) + 어두운 QR/텍스트(0) — 카메라 스캔이 표준 QR과 동일하게 읽힘.
// polarity 'bare': 소등 배경 + 점등 QR 모듈(역상 QR) — 일부 스캐너 미지원, 실기기 A/B용 옵션.
function renderAuthCard(opts){
  opts=opts||{};
  const url=String(opts.url||'');
  const qr=encode(url,opts.ecc||'M',{maxVersion:opts.maxVersion||MAX_VERSION});
  const quiet=opts.quietZone==null?4:opts.quietZone;
  const sym=qr.size+quiet*2;
  const lines=(opts.lines||[]).slice(0,2).map(s=>sanitizeLine(s));
  const textScale=opts.textScale||2,lineH=7*textScale+2,lineGap=2;
  const padX=opts.padX==null?6:opts.padX,padY=opts.padY==null?4:opts.padY;
  const textBlockH=lines.length?4+lines.length*lineH+(lines.length-1)*lineGap:0;
  const minPx=opts.minModulePx||3;
  let scale=Math.floor((H-textBlockH-2*padY)/sym);
  if(opts.maxModulePx)scale=Math.min(scale,opts.maxModulePx);
  if(scale<minPx)throw new Error('g2authqr: symbol does not fit (version '+qr.version+', need '+minPx+'px modules)');
  const qrPx=sym*scale;
  const cardW=qrPx+2*padX,cardH=qrPx+2*padY+textBlockH;
  const cardX=((W-cardW)/2)|0,cardY=((H-cardH)/2)|0;
  const polarity=opts.polarity||'card';
  const cardLv=opts.cardLevel==null?15:opts.cardLevel;
  const px=new Uint8Array(W*H);
  if(polarity==='card'){
    for(let y=cardY;y<cardY+cardH;y++)for(let x=cardX;x<cardX+cardW;x++)px[y*W+x]=cardLv;
  }
  const mark=polarity==='card'?0:cardLv; // 카드 모드: 모듈=소등(0), bare: 모듈=점등
  const ox=cardX+padX,oy=cardY+padY;
  for(let my=0;my<qr.size;my++)for(let mx=0;mx<qr.size;mx++){
    if(!qr.modules[my*qr.size+mx])continue;
    for(let dy=0;dy<scale;dy++)for(let dx=0;dx<scale;dx++)
      px[(oy+(quiet+my)*scale+dy)*W+ox+(quiet+mx)*scale+dx]=mark;
  }
  let ty=oy+qrPx+4;
  for(const line of lines){
    let tx=cardX+(((cardW-textWidth(line,textScale))/2)|0);
    for(const ch of line){
      const g=glyph(ch);if(!g)continue;
      for(let gy=0;gy<7;gy++)for(let gx=0;gx<5;gx++){
        if(g[gy*5+gx]!=='1')continue;
        for(let dy=0;dy<textScale;dy++)for(let dx=0;dx<textScale;dx++)
          px[(ty+gy*textScale+dy)*W+tx+gx*textScale+dx]=mark;
      }
      tx+=6*textScale;
    }
    ty+=lineH+lineGap;
  }
  const stride=(W+1)>>1,bits=new Uint8Array(stride*H);
  for(let y=0;y<H;y++)for(let x=0;x<W;x++){
    const lv=px[y*W+x];if(lv)bits[y*stride+(x>>1)]|=lv<<((x&1)?0:4);
  }
  return {width:W,height:H,bpp:BPP,stride,bits,levels:LEVELS,
    meta:{version:qr.version,size:qr.size,scale,mask:qr.mask,ecc:qr.ecc,quiet,
      card:{x:cardX,y:cardY,w:cardW,h:cardH},polarity,lines}};
}
// 상태 라벨 정규화: 대문자화, 폰트 미지원 글자 제거, 32자 캡.
function sanitizeLine(s){
  const out=[];for(const ch of String(s==null?'':s).toUpperCase())if(glyph(ch))out.push(ch);else if(ch!==' ')out.push(' ');
  return out.join('').replace(/\s+/g,' ').trim().slice(0,32);
}
// 디버그/리포트용 ASCII 덤프(██/공백) — 4bpp 버퍼가 아닌 모듈 매트릭스용.
function dumpModules(qr){let out='';for(let y=0;y<qr.size;y++){for(let x=0;x<qr.size;x++)out+=qr.modules[y*qr.size+x]?'##':'  ';out+='\n';}return out;}

// ---------- /api/display/g2/auth 연동 (devin-g2g-authurl-261103g2g) ----------
// 서버 계약 awx.g2.auth-url.v1: {operationId,phase,state,reasonCode,operationUrl,surfaceUrl,qrUrl,expiresAt,expiresInSec}
// qrUrl만 QR payload로 쓴다 — 토큰·verifier·authorize URL은 서버 계약상 이 필드에 오지 않는다.
// base가 ''이면 same-origin 호출(서빙된 18180/g2 페이지 기본). 호출 실패는 throw 대신 상태 라벨로 렌더.
async function fetchAuthCardState(base,fetchImpl){
  const f=fetchImpl||(typeof fetch==='function'?fetch:null);
  if(!f)throw new Error('g2authqr: fetch unavailable');
  const ep=String(base==null?'':base).replace(/\/+$/,'');
  const res=await f(ep+'/api/display/g2/auth',{headers:{Accept:'application/json'},credentials:'same-origin'});
  if(!res.ok)return{url:'',lines:['AUTH '+res.status,'RETRY LATER'],status:res.status,operationId:null};
  const s=await res.json();
  return{url:String((s&&s.qrUrl)||''),lines:authCardLines(s),status:res.status,operationId:(s&&s.operationId)||null};
}
// 카드 상태 라벨 1-2줄 — 내장 폰트가 대문자/숫자/기호뿐이라 ASCII 대문자만 쓴다(sanitizeLine이 재정규화).
function authCardLines(s){
  s=s||{};
  if(!s.operationId)return['OPEN TO LOGIN','NO OPERATION'];
  const sec=s.expiresInSec==null?null:Math.max(0,s.expiresInSec|0);
  if(sec==null)return['SCAN TO LOGIN',String(s.phase||'PENDING').replace(/_/g,' ').slice(0,32)];
  const mm=String(Math.floor(sec/60)).padStart(2,'0'),ss=String(sec%60).padStart(2,'0');
  return['SCAN TO LOGIN','EXPIRES '+mm+':'+ss];
}
// 엔드포인트 → 카드 한 번에: state.url이 비면 qr 인코더가 빈 심볼을 그리므로 그대로 넘긴다(호출측이 표시 여부 판정).
async function renderAuthCardFromEndpoint(base,opts,fetchImpl){
  const state=await fetchAuthCardState(base,fetchImpl);
  let card;
  try{
    card=renderAuthCard(Object.assign({},opts,{url:state.url,lines:state.lines}));
  }catch(err){ // qrUrl 과대(>인코더 용량) 시 카드 전체 사망 대신 오류 라벨 카드로 폴백 — meta.authError에 사유.
    card=renderAuthCard(Object.assign({},opts,{url:'',lines:['URL TOO LONG','RETRY LATER']}));
    card.meta.authError=String(err&&err.message||err);
  }
  card.meta.authState={operationId:state.operationId,status:state.status};
  return card;
}
return {encode,renderAuthCard,renderAuthCardFromEndpoint,fetchAuthCardState,authCardLines,sanitizeLine,dumpModules,W,H,
  _test:{EC_TABLE,ALIGN,rsDivisor,rsRemainder,gfMul,EXP,LOG,formatEcl:FORMAT_ECL}};
});
