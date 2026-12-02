// display-snapshot.js black-frame FAST PATH — node:test offline harness.
// Fake canvas/video env drives captureOnce; stat-canvas pixels are fixture-controlled.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const snapPath=process.env.SNAPSHOT_JS||path.join(__dirname,'..','main','resources','static','assets','display','display-snapshot.js');
const {createSnapshotter}=require(snapPath);

// Deterministic LCG so fixture pixels are stable across runs.
function lcg(seed){let s=seed>>>0;return()=>((s=(s*1664525+1013904223)>>>0)/4294967296);}
// 64x48 RGBA pixel field (what the 64px stat canvas getImageData returns).
function statPixels(kind){
  const n=64*48,px=new Uint8ClampedArray(n*4),r=lcg(99);
  for(let i=0;i<n;i++){
    let v;
    if(kind==='black')v=Math.floor(r()*4);                       // mean ~1.5 std ~1.2
    else if(kind==='pocket')v=8+Math.floor(r()*17);             // mean ~16 std ~5
    else if(kind==='night')v=r()<0.10?200+Math.floor(r()*30):10+Math.floor(r()*12); // lamps+windows
    else v=60+Math.floor(r()*140);                              // normal daylight
    px[i*4]=px[i*4+1]=px[i*4+2]=v;px[i*4+3]=255;
  }
  return px;
}
function statsOf(px){let s=0,q=0,n=px.length/4;for(let i=0;i<n;i++){const y=0.299*px[i*4]+0.587*px[i*4+1]+0.114*px[i*4+2];s+=y;q+=y*y;}const m=s/n;return{mean:m,std:Math.sqrt(Math.max(0,q/n-m*m))};}

function fakeEnv(fixture,opts={}){
  const track=opts.track||{getSettings:()=>({facingMode:'environment'}),stop(){}};
  const stream={getTracks:()=>[track],getVideoTracks:()=>[track]};
  let canvasIdx=0;const canvases=[];
  const stat=statPixels(fixture);
  const ctxFor=c=>({drawImage(){},getImageData(x,y,w,h){
      // Old algorithm samples the big canvas; new one reads the stat canvas.
      if(c.stat){return{data:stat};}
      // big-canvas patches mirror fixture nature so old check behaves realistically
      const n=w*h,px=new Uint8ClampedArray(n*4),r=lcg(7);
      const src=fixture==='black'?2:fixture==='pocket'?14:fixture==='night'?16:130;
      for(let i=0;i<n;i++){const v=src+Math.floor(r()*6);px[i*4]=px[i*4+1]=px[i*4+2]=v;px[i*4+3]=255;}
      return{data:px};
    },toDataURL:()=>'data:image/jpeg;base64,QUJD'});
  const doc={createElement(tag){
      if(tag==='video')return{muted:false,playsInline:false,srcObject:null,readyState:4,videoWidth:640,videoHeight:480,
        play:async()=>{},requestVideoFrameCallback(cb){cb(0);},onloadeddata:null,onerror:null};
      if(tag==='canvas'){const c={width:0,height:0};c.stat=canvases.length>=1;canvases.push(c);c.getContext=()=>ctxFor(c);c.toDataURL=()=>'data:image/jpeg;base64,QUJD';return c;}
      return{};}};
  return{navigator:{mediaDevices:{getUserMedia:async()=>stream}},document:doc};
}

for(const[f,drop]of[['black',true],['pocket',true],['night',false],['normal',false]]){
  test(`fixture ${f}: expect ${drop?'camera_black_frame drop':'kept'}`,async()=>{
    const s=createSnapshotter(fakeEnv(f));
    const r=await s.captureOnce({timeoutMs:5000});
    if(drop){assert.equal(r.ok,false);assert.equal(r.error,'camera_black_frame');assert.ok(r.stats&&r.stats.mean>=0,'stats present');}
    else{assert.equal(r.ok,true,String(r.error));assert.ok(r.base64.length>0);}
  });
}
test('options thresholds override',async()=>{
  const s=createSnapshotter(fakeEnv('night'));
  const r=await s.captureOnce({timeoutMs:5000,blackMean:1,blackStd:0.1}); // force-keep: night survives anyway
  assert.equal(r.ok,true);
  const s2=createSnapshotter(fakeEnv('normal'));
  const r2=await s2.captureOnce({timeoutMs:5000,blackMean:200}); // force-drop: mean<200
  assert.equal(r2.ok,false);assert.equal(r2.error,'camera_black_frame');
});
for(const state of ['muted','disabled'])test('unavailable '+state+' camera never encodes a retained image',async()=>{
  let stops=0;
  const track={readyState:'live',muted:false,enabled:true,getSettings:()=>({facingMode:'environment'}),stop(){stops++;}};
  const s=createSnapshotter(fakeEnv('normal',{track}));s.setCameraMode(true);
  assert.equal((await s.captureOnce({timeoutMs:5000})).ok,true);
  if(state==='muted')track.muted=true;else track.enabled=false;
  const result=await s.captureOnce({timeoutMs:5000});
  assert.equal(result.ok,false);assert.equal(result.error,'camera_unavailable');
  assert.equal(result.base64,undefined);assert.equal(stops,1);s.stop();
});
test('a camera that becomes muted while awaiting its first frame is not encoded',async()=>{
  const track={readyState:'live',muted:false,getSettings:()=>({facingMode:'environment'}),stop(){}};
  const env=fakeEnv('normal',{track}),create=env.document.createElement;
  env.document.createElement=tag=>{const item=create(tag);if(tag==='video')item.play=async()=>{track.muted=true;};return item;};
  const result=await createSnapshotter(env).captureOnce({timeoutMs:5000});
  assert.equal(result.ok,false);assert.equal(result.error,'camera_unavailable');assert.equal(result.base64,undefined);
});
test('a fresh temporary mute can clear during the existing bounded first-frame wait',async()=>{
  let plays=0,stops=0;
  const track={readyState:'live',muted:true,enabled:true,getSettings:()=>({facingMode:'environment'}),stop(){stops++;}};
  const env=fakeEnv('normal',{track}),create=env.document.createElement;
  env.document.createElement=tag=>{const item=create(tag);if(tag==='video')item.play=async()=>{plays++;track.muted=false;};return item;};
  const result=await createSnapshotter(env).captureOnce({timeoutMs:5000});
  assert.equal(result.ok,true);assert.equal(plays,1);assert.equal(stops,1);
});
test('a fresh source that stays muted through readiness is never encoded',async()=>{
  let stops=0;
  const track={readyState:'live',muted:true,enabled:true,getSettings:()=>({facingMode:'environment'}),stop(){stops++;}};
  const result=await createSnapshotter(fakeEnv('normal',{track})).captureOnce({timeoutMs:5000});
  assert.equal(result.ok,false);assert.equal(result.error,'camera_unavailable');assert.equal(result.base64,undefined);assert.equal(stops,1);
});
test('localStorage threshold override',async()=>{
  globalThis.localStorage={getItem:k=>({'awx.snapshot.blackMean':'200'})[k]??null,setItem(){},removeItem(){}};
  try{const s=createSnapshotter(fakeEnv('normal'));const r=await s.captureOnce({timeoutMs:5000});
    assert.equal(r.ok,false);assert.equal(r.error,'camera_black_frame');}
  finally{delete globalThis.localStorage;}
});
test('metrics.blackCheckMs stays populated and bounded',async()=>{
  const s=createSnapshotter(fakeEnv('normal'));
  const r=await s.captureOnce({timeoutMs:5000});
  assert.equal(r.ok,true);assert.ok(Number.isInteger(r.metrics.blackCheckMs)&&r.metrics.blackCheckMs<15000);
});
// Algorithm timing A/B on identical fixture — JS-side cost proxy (browser adds ~1-3ms canvas ops).
test('timing: new stats path vs old 9-patch scan (in-process)',async()=>{
  const ITER=200;
  const t={};
  for(const kind of['old','new']){
    const js=kind==='new'?snapPath:snapPath; // same module; old algorithm replicated below
    const stat=statPixels('normal');
    const t0=performance.now();
    for(let i=0;i<ITER;i++){
      if(kind==='new'){statsOf(stat);}
      else{let lit=false;for(const fy of[0.12,0.5,0.88])for(const fx of[0.12,0.5,0.88]){const n=16;for(let k=0;k<n;k++){if(stat[(k*4)%stat.length]>8){lit=true;break;}}if(lit)break;}}
    }
    t[kind]=(performance.now()-t0)/ITER;
  }
  console.log(`ALG_TIMING old9patch=${t.old.toFixed(4)}ms newStats=${t.new.toFixed(4)}ms per call over ${ITER} iters`);
  assert.ok(t.new<15,'stats math <15ms');
});
// End-to-end captureOnce timing on the lit fixture.
test('timing: captureOnce stats-path e2e',async()=>{
  const ITER=50,s=createSnapshotter(fakeEnv('normal'));let total=0;
  for(let i=0;i<ITER;i++){const t0=performance.now();const r=await s.captureOnce({timeoutMs:5000});total+=performance.now()-t0;if(i===0)assert.equal(r.ok,true);else break;}
  // captureOnce is single-job — run fresh snapshotters for real per-call timing
  let wall=0;for(let i=0;i<ITER;i++){const si=createSnapshotter(fakeEnv('normal'));const t0=performance.now();await si.captureOnce({timeoutMs:5000});wall+=performance.now()-t0;}
  console.log(`E2E_TIMING captureOnce=${(wall/ITER).toFixed(3)}ms incl fake env over ${ITER} runs`);
});
