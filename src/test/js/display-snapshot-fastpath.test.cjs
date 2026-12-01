// Black/worthless snapshot FAST PATH contract (ADR-0002).
// Behavior-level tests through captureOnce only — implementation internals are not probed.
// Fixture scenes are 64x64 RGB recipes sampled at ANY requested rect, so they validate
// whichever downscale strategy the implementation chooses.
const {test}=require('node:test'),assert=require('node:assert/strict');
const {createSnapshotter}=require('../../../main/resources/static/assets/display/display-snapshot.js');

function fakeStream(){const t={stop(){this.stopped=true},stopped:false};return {getTracks:()=>[t],getVideoTracks:()=>[t]};}
function fakeVideo(){return {muted:false,playsInline:false,srcObject:null,readyState:2,videoWidth:1280,videoHeight:720,play:async()=>{},onloadeddata:null,onerror:null};}

// A deterministic PRNG so fixture statistics are reproducible across runs.
function lcg(seed){let s=seed>>>0;return()=>((s=(s*1664525+1013904223)>>>0)/4294967296);}
function scene(fn){const data=new Uint8Array(64*64*3),r=lcg(20261013);for(let i=0;i<64*64;i++){const v=fn(i%64,(i/64)|0,r);data[i*3]=v[0];data[i*3+1]=v[1];data[i*3+2]=v[2];}return{w:64,h:64,data};}
const clamp=v=>Math.max(0,Math.min(255,Math.round(v)));
const gauss=(r,m,s)=>clamp(m+s*(r()+r()+r()-1.5)*2);

const SCENES={
  // black: sensor noise only, all channels 0..3.
  black:(()=>{const r=lcg(7);return scene(()=>{const v=Math.floor(r()*4);return[v,v,v];});})(),
  // pocket-dark: cloth leak mean ~13 with a bright speckle inside the legacy
  // 9-patch centre sample (fx=fy=0.5 -> canvas 638,358 4x4 -> scene cells 30..34,30..34):
  // the OLD check lights on any channel>8, the NEW check must drop mean<18.
  'pocket-dark':(()=>{const r=lcg(11),s=scene((x,y)=>{const speck=x>=30&&x<=34&&y>=30&&y<=34;const v=speck?30:gauss(r,13,6);return[v,v,v];});return s;})(),
  // night-valid: street at mean ~29, lamp block -> high contrast. MUST be kept.
  'night-valid':(()=>{const r=lcg(13);return scene((x,y)=>{const lamp=x>=21&&x<36&&y>=6&&y<22;const v=gauss(r,lamp?185:20,7);return[v,v,v];});})(),
  // normal: daylight gradient.
  normal:(()=>{const r=lcg(17);return scene((x,y)=>{const v=gauss(r,100+x*0.8+y*0.3,18);return[v,v,v];});})(),
};

function fakeCanvas(sc){return {width:1280,height:720,
  getContext:()=>({drawImage(){},
    getImageData:(x,y,sw,sh)=>{const out=new Uint8ClampedArray(sw*sh*4);
      for(let j=0;j<sh;j++)for(let i=0;i<sw;i++){
        const sx=Math.min(sc.w-1,Math.floor((x+i)*sc.w/1280)),sy=Math.min(sc.h-1,Math.floor((y+j)*sc.h/720));
        const s=(sy*sc.w+sx)*3,d=(j*sw+i)*4;out[d]=sc.data[s];out[d+1]=sc.data[s+1];out[d+2]=sc.data[s+2];out[d+3]=255;}
      return{data:out};}}),
  toDataURL:()=>'data:image/jpeg;base64,QUJD'};}
function fakeDoc(name){const canvas=fakeCanvas(SCENES[name]);return {createElement:tag=>tag==='video'?fakeVideo():canvas};}

for(const name of Object.keys(SCENES)){
  test('fastpath fixture '+name,async()=>{
    const stream=fakeStream();
    const s=createSnapshotter({navigator:{mediaDevices:{getUserMedia:async()=>stream}},document:fakeDoc(name)});
    const r=await s.captureOnce();
    if(name==='black'||name==='pocket-dark'){
      assert.equal(r.ok,false,name+' must be dropped before upload');
      assert.equal(r.error,'camera_black_frame');
      // stats contract from the directive: {mean,std,ms} numbers on drop.
      assert.ok(r.stats&&Number.isFinite(r.stats.mean)&&Number.isFinite(r.stats.std),name+' drop must carry pixel stats');
      if(name==='black')assert.ok(r.stats.mean<18);
      if(name==='pocket-dark')assert.ok(r.stats.mean<18,'pocket-dark mean below 18 despite bright speckle');
    }else{
      assert.equal(r.ok,true,name+' must survive the fastpath: '+JSON.stringify(r));
      assert.ok(r.base64,'survivor still uploads bytes');
    }
    assert.ok(stream.getTracks()[0].stopped,'camera released either way');
  });
}

test('fastpath drop stats include bounded check timing',async()=>{
  const stream=fakeStream();
  const s=createSnapshotter({navigator:{mediaDevices:{getUserMedia:async()=>stream}},document:fakeDoc('pocket-dark')});
  const r=await s.captureOnce();
  assert.equal(r.error,'camera_black_frame');
  assert.ok(r.stats.ms===null||Number.isFinite(r.stats.ms),'stats.ms records the check cost');
});

// Guard rail: thresholds must keep the night-valid band per ADR-0002.
test('ADR-0002 thresholds keep night-valid band (mean 20..40, high contrast)',()=>{
  for(const [name,expect]of[['black','drop'],['pocket-dark','drop'],['night-valid','keep'],['normal','keep']]){
    const px=SCENES[name].data;let sum=0,sq=0;const n=64*64;
    for(let i=0;i<px.length;i+=3){const y=0.299*px[i]+0.587*px[i+1]+0.114*px[i+2];sum+=y;sq+=y*y;}
    const mean=sum/n,std=Math.sqrt(Math.max(0,sq/n-mean*mean));
    const verdict=(mean<18||std<6)?'drop':'keep';
    assert.equal(verdict,expect,name+' mean='+mean.toFixed(1)+' std='+std.toFixed(1)+' — if you changed thresholds, see ADR-0002 (fixture-tuned)');
  }
});
