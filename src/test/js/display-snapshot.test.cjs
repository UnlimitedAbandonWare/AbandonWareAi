const {test}=require('node:test'),assert=require('node:assert/strict');
const {createSnapshotter}=require('../../../main/resources/static/assets/display/display-snapshot.js');

function fakeStream(){
  const tracks=[{stop(){this.stopped=true},stopped:false},{stop(){this.stopped=true},stopped:false}];
  return {tracks,getTracks:()=>tracks,getVideoTracks:()=>tracks};
}
function fakeVideo(){return {muted:false,playsInline:false,srcObject:null,readyState:2,videoWidth:640,videoHeight:480,play:async()=>{},onloadeddata:null,onerror:null};}
function fakeCanvas(lit=true){
  return {width:0,height:0,
    getContext:()=>({drawImage(){},getImageData:(x=0,y=0,w=16,h=16)=>{const d=new Uint8ClampedArray(w*h*4);if(lit)for(let i=0;i<d.length;i+=4){const v=(i/4)%2?32:96;d[i]=v;d[i+1]=v;d[i+2]=v;d[i+3]=255;}return{data:d};}}),
    toDataURL:()=>'data:image/jpeg;base64,QUJD'};
}
function fakeDoc(video,canvas){return {createElement:tag=>tag==='video'?video:canvas};}

test('capture metrics separate monotonic stages and omit payloads after track release',async()=>{
  const stream=fakeStream(),states=[];let ticks=100;
  const s=createSnapshotter({navigator:{mediaDevices:{getUserMedia:async()=>stream}},document:fakeDoc(fakeVideo(),fakeCanvas()),now:()=>ticks+=2});
  const r=await s.captureOnce({onState:event=>states.push({...event,released:stream.tracks.every(t=>t.stopped)})});
  assert.equal(r.ok,true);assert.ok(r.metrics);
  for(const key of ['cameraReadyMs','frameReadyMs','resizeMs','blackCheckMs','encodeMs','cameraHeldMs'])assert.ok(Number.isFinite(r.metrics[key])&&r.metrics[key]>=0,key);
  assert.equal(r.metrics.reencodeMs,null,'unperformed re-encode is not zero latency');
  assert.equal(r.metrics.encodedChars,4);assert.equal(r.metrics.decodedBytes,3);
  assert.deepEqual(states.map(x=>x.stage),['request','video_ready','frame_ready','snapshot','resized','black_checked','encoded','released']);
  assert.equal(states.at(-1).released,true);assert.ok(states.every(x=>Number.isFinite(x.elapsedMs)));
  assert.equal(JSON.stringify(r.metrics).includes('QUJD'),false);assert.equal(JSON.stringify(states).includes('QUJD'),false);
});

test('an unavailable or throwing clock remains unknown without breaking capture',async()=>{
  for(const now of [()=>NaN,()=>{throw Error('synthetic-clock');}]){
    const stream=fakeStream();
    const s=createSnapshotter({navigator:{mediaDevices:{getUserMedia:async()=>stream}},document:fakeDoc(fakeVideo(),fakeCanvas()),now});
    const r=await s.captureOnce({onState:()=>{throw Error('synthetic-observer');}});
    assert.equal(r.ok,true);assert.ok(r.metrics);
    for(const key of ['cameraReadyMs','frameReadyMs','resizeMs','blackCheckMs','encodeMs','cameraHeldMs','reencodeMs'])assert.equal(r.metrics[key],null,key);
    assert.equal(r.metrics.decodedBytes,3);assert.ok(stream.tracks.every(t=>t.stopped));
  }
});

test('captureOnce opens a video-only stream, returns one image, and stops tracks immediately',async()=>{
  const stream=fakeStream(),video=fakeVideo(),calls=[];
  const nav={mediaDevices:{getUserMedia:async c=>{calls.push(c);return stream;}}};
  const s=createSnapshotter({navigator:nav,document:fakeDoc(video,fakeCanvas())});
  const r=await s.captureOnce({facingMode:'environment'});
  assert.equal(r.ok,true);assert.equal(r.base64,'QUJD');assert.equal(r.mimeType,'image/jpeg');
  assert.equal(calls.length,1);assert.equal(calls[0].audio,false);assert.ok(calls[0].video);
  assert.ok(stream.tracks.every(t=>t.stopped),'tracks released before the result resolves');
  assert.equal(video.srcObject,null);
});

test('a second capture while busy is rejected',async()=>{
  const stream=fakeStream();
  const nav={mediaDevices:{getUserMedia:async()=>stream}};
  const s=createSnapshotter({navigator:nav,document:fakeDoc(fakeVideo(),fakeCanvas())});
  const first=s.captureOnce();
  const second=await s.captureOnce();
  assert.equal(second.ok,false);assert.equal(second.error,'capture_busy');
  assert.equal((await first).ok,true);
});

test('unsupported environment reports failure without touching camera',async()=>{
  const s=createSnapshotter({navigator:{mediaDevices:{}},document:{createElement(){throw Error('unused');}}});
  const r=await s.captureOnce();
  assert.equal(r.ok,false);assert.equal(r.error,'getusermedia_not_supported');
});

test('late permission grant after stop is released',async()=>{
  const stream=fakeStream();let resolve;
  const nav={mediaDevices:{getUserMedia:()=>new Promise(r=>resolve=r)}};
  const s=createSnapshotter({navigator:nav,document:fakeDoc(fakeVideo(),fakeCanvas())});
  const job=s.captureOnce({timeoutMs:500});
  s.stop();
  resolve(stream);
  const r=await job;
  assert.equal(r.ok,false);
  assert.ok(stream.tracks.every(t=>t.stopped),'late-granted tracks are released');
});

test('black first frame is rejected and camera released',async()=>{
  const stream=fakeStream();
  const nav={mediaDevices:{getUserMedia:async()=>stream}};
  const s=createSnapshotter({navigator:nav,document:fakeDoc(fakeVideo(),fakeCanvas(false))});
  const r=await s.captureOnce();
  assert.equal(r.ok,false);assert.equal(r.error,'camera_black_frame');
  assert.ok(stream.tracks.every(t=>t.stopped));
});

test('stop during frame wait releases owned tracks immediately',async()=>{
  const stream=fakeStream();
  const video={muted:false,playsInline:false,srcObject:null,readyState:0,videoWidth:0,videoHeight:0,play:async()=>{},onloadeddata:null,onerror:null};
  const nav={mediaDevices:{getUserMedia:async()=>stream}};
  const s=createSnapshotter({navigator:nav,document:fakeDoc(video,fakeCanvas())});
  const job=s.captureOnce({timeoutMs:30000});
  await new Promise(r=>setTimeout(r,20)); // 권한 승인 후 프레임 대기에 진입
  s.stop();
  assert.ok(stream.tracks.every(t=>t.stopped),'tracks released synchronously on stop');
  const r=await job;
  assert.equal(r.ok,false);assert.equal(r.error,'cancelled');
});

test('late grant resolving after a newer job started is released, not captured',async()=>{
  let resolveFirst,calls=0;
  const firstStream=fakeStream(),secondStream=fakeStream();
  const nav={mediaDevices:{getUserMedia:()=>{calls++;return calls===1?new Promise(r=>resolveFirst=r):Promise.resolve(secondStream);}}};
  const s=createSnapshotter({navigator:nav,document:fakeDoc(fakeVideo(),fakeCanvas())});
  const first=s.captureOnce({timeoutMs:500});
  s.stop();
  assert.equal((await first).ok,false,'cancelled job settles');
  const second=s.captureOnce(); // 새 작업이 진행 중
  resolveFirst(firstStream); // 이전 작업의 권한이 뒤늦게 승인됨
  const r2=await second;
  assert.equal(r2.ok,true);
  assert.ok(firstStream.tracks.every(t=>t.stopped),'stale grant tracks released');
  assert.ok(secondStream.tracks.every(t=>t.stopped));
});

test('rear capture requests exact environment facingMode',async()=>{
  const calls=[];const nav={mediaDevices:{getUserMedia:async c=>{calls.push(c);return fakeStream();}}};
  const s=createSnapshotter({navigator:nav,document:fakeDoc(fakeVideo(),fakeCanvas())});
  const r=await s.captureOnce({facingMode:'environment'});
  assert.equal(r.ok,true);
  assert.equal(calls[0].video.facingMode.exact,'environment');assert.equal(calls[0].audio,false);
});

test('a reported front-facing track is rejected and released',async()=>{
  const front={stop(){this.stopped=true},stopped:false,getSettings:()=>({facingMode:'user'})};
  const stream={getTracks:()=>[front],getVideoTracks:()=>[front]};
  const nav={mediaDevices:{getUserMedia:async()=>stream}};
  const s=createSnapshotter({navigator:nav,document:fakeDoc(fakeVideo(),fakeCanvas())});
  const r=await s.captureOnce({facingMode:'environment'});
  assert.equal(r.ok,false);assert.equal(r.error,'camera_rear_unverified');assert.ok(front.stopped);
});

test('an exhausted deadline never opens the camera',async()=>{
  let calls=0;const nav={mediaDevices:{getUserMedia:async()=>{calls++;return fakeStream();}}};
  const s=createSnapshotter({navigator:nav,document:fakeDoc(fakeVideo(),fakeCanvas())});
  const r=await s.captureOnce({timeoutMs:0});
  assert.equal(r.ok,false);assert.equal(r.error,'camera_timeout');assert.equal(calls,0);
});

test('night WP2 unresolved request deadline is distinguished from device timeout and late tracks die',async()=>{
  let resolve;const stream=fakeStream(),timers=[];
  const s=createSnapshotter({navigator:{mediaDevices:{getUserMedia:()=>new Promise(r=>resolve=r)}},document:fakeDoc(fakeVideo(),fakeCanvas()),setTimer:(fn)=>{timers.push(fn);return timers.length;},clearTimer(){}});
  const phases=[];const pending=s.captureOnce({timeoutMs:20000,onState:e=>phases.push(e.stage)});
  await Promise.resolve();timers[0]();const result=await pending;
  assert.equal(result.error,'camera_request_timeout');assert.equal(result.stage,'request');assert.ok(phases.includes('request'));
  resolve(stream);await Promise.resolve();await Promise.resolve();assert.ok(stream.tracks.every(t=>t.stopped));
});
for(const [name,code]of [['NotAllowedError','permission_denied'],['NotFoundError','camera_unavailable'],['NotReadableError','camera_device_failed']])test('night WP2 DOMException '+name+' uses stable reason without raw message',async()=>{
  const error=new Error('synthetic device failure');error.name=name;
  const s=createSnapshotter({navigator:{mediaDevices:{getUserMedia:async()=>{throw error;}}},document:fakeDoc(fakeVideo(),fakeCanvas())});
  const r=await s.captureOnce();assert.equal(r.error,code);assert.equal(r.stage,'request');
});

// ── watch-cam (single-any 프로필) ──────────────────────────────────────
const {resolveCameraProfile,watchCameraLikely,requestWatchWakeLock}=require('../../../main/resources/static/assets/display/display-snapshot.js');

function facingStream(facing){
  const track={stop(){this.stopped=true},stopped:false,getSettings:()=>({facingMode:facing})};
  return {track,getTracks:()=>[track],getVideoTracks:()=>[track]};
}

test('single-any: reported user facing still captures and records reportedFacing',async()=>{
  const stream=facingStream('user');
  const nav={mediaDevices:{getUserMedia:async()=>stream,enumerateDevices:async()=>[]}};
  const s=createSnapshotter({navigator:nav,document:fakeDoc(fakeVideo(),fakeCanvas())});
  const r=await s.captureOnce({facingMode:'environment',cameraProfile:'single-any'});
  assert.equal(r.ok,true);assert.equal(r.reportedFacing,'user');assert.equal(r.cameraProfile,'single-any');
  assert.ok(stream.track.stopped);
});

test('single-any: empty facing report still captures',async()=>{
  const stream=facingStream(undefined);
  const nav={mediaDevices:{getUserMedia:async()=>stream,enumerateDevices:async()=>[]}};
  const s=createSnapshotter({navigator:nav,document:fakeDoc(fakeVideo(),fakeCanvas())});
  const r=await s.captureOnce({facingMode:'environment',cameraProfile:'single-any'});
  assert.equal(r.ok,true);assert.equal(r.reportedFacing,null);
});

test('single-any: single videoinput opens by deviceId, never requests exact facingMode',async()=>{
  const stream=facingStream('user');const calls=[];
  const nav={mediaDevices:{getUserMedia:async c=>{calls.push(c);return stream;},enumerateDevices:async()=>[{kind:'videoinput',deviceId:'cam-1'},{kind:'audioinput',deviceId:'mic-1'}]}};
  const s=createSnapshotter({navigator:nav,document:fakeDoc(fakeVideo(),fakeCanvas())});
  const r=await s.captureOnce({facingMode:'environment',cameraProfile:'single-any'});
  assert.equal(r.ok,true);
  assert.equal(calls[0].video.deviceId.exact,'cam-1');
  assert.equal(calls[0].video.facingMode.exact,undefined);
  assert.equal(calls[0].audio,false);
});

test('single-any: multiple or unlistable cameras fall back to facingMode ideal only',async()=>{
  for(const devices of [[{kind:'videoinput',deviceId:'a'},{kind:'videoinput',deviceId:'b'}],null]){
    const calls=[];const stream=facingStream('left');
    const nav={mediaDevices:{getUserMedia:async c=>{calls.push(c);return stream;},enumerateDevices:devices?async()=>devices:async()=>{throw new Error('denied');}}};
    const s=createSnapshotter({navigator:nav,document:fakeDoc(fakeVideo(),fakeCanvas())});
    const r=await s.captureOnce({facingMode:'environment',cameraProfile:'single-any'});
    assert.equal(r.ok,true);
    assert.equal(calls[0].video.deviceId,undefined);
    assert.equal(calls[0].video.facingMode.ideal,'environment');
    assert.equal(calls[0].video.facingMode.exact,undefined);
  }
});

test('rear-strict regression: default profile still requests exact and rejects front-facing',async()=>{
  const calls=[];const front=facingStream('user');
  const nav={mediaDevices:{getUserMedia:async c=>{calls.push(c);return front;}}};
  const s=createSnapshotter({navigator:nav,document:fakeDoc(fakeVideo(),fakeCanvas())});
  const r=await s.captureOnce({facingMode:'environment'});
  assert.equal(r.ok,false);assert.equal(r.error,'camera_rear_unverified');assert.equal(r.reportedFacing,'user');
  assert.equal(calls[0].video.facingMode.exact,'environment');
});

test('maxBytes: oversized result is re-encoded one step smaller from the same frame',async()=>{
  const quadratic=()=>({width:0,height:0,
    getContext:()=>({drawImage(){},getImageData:(x=0,y=0,w=16,h=16)=>{const d=new Uint8ClampedArray(w*h*4);for(let i=0;i<d.length;i+=4){const v=(i/4)%2?32:96;d[i]=v;d[i+1]=v;d[i+2]=v;d[i+3]=255;}return{data:d};}}),
    toDataURL(){const n=Math.floor(this.width*this.width/16);return 'data:image/jpeg;base64,'+'A'.repeat(n);}});
  const stream=facingStream('environment');
  const nav={mediaDevices:{getUserMedia:async()=>stream}};
  const s=createSnapshotter({navigator:nav,document:{createElement:t=>t==='video'?fakeVideo():quadratic()}});
  const r=await s.captureOnce({facingMode:'environment',cameraProfile:'single-any',maxBytes:16000,quality:0.75});
  assert.equal(r.ok,true);assert.equal(r.resized,true);
  assert.ok(r.bytes<=16000,'re-encoded bytes '+r.bytes+' <= 16000');
  assert.ok(r.width<640,'shrunk width '+r.width+' < 640');
});

test('maxBytes unset keeps original bytes',async()=>{
  const stream=facingStream('environment');
  const nav={mediaDevices:{getUserMedia:async()=>stream}};
  const s=createSnapshotter({navigator:nav,document:fakeDoc(fakeVideo(),fakeCanvas())});
  const r=await s.captureOnce({facingMode:'environment'});
  assert.equal(r.ok,true);assert.equal(r.resized,undefined);
});

// Synthetic encoders test byte accounting only; they are not JPEG quality evidence.
for(const size of [409599,409600])test('maxBytes: decoded '+size+' bytes stays at one encoding',async()=>{
  let encodes=0,opens=0;
  const stream=facingStream('environment'),canvas=fakeCanvas();
  canvas.toDataURL=()=>{encodes++;return 'data:image/jpeg;base64,'+Buffer.alloc(size).toString('base64');};
  const s=createSnapshotter({navigator:{mediaDevices:{getUserMedia:async()=>{opens++;return stream;}}},document:fakeDoc(fakeVideo(),canvas)});
  const r=await s.captureOnce({maxBytes:409600,quality:0.75});
  assert.equal(r.ok,true);assert.equal(r.bytes,size);
  assert.equal(encodes,1,'boundary image is not recompressed');assert.equal(opens,1);
  assert.ok(stream.track.stopped);
});

test('maxBytes: second encoding still oversized fails locally without recapture',async()=>{
  let encodes=0,opens=0;
  const stream=facingStream('environment'),canvas=fakeCanvas();
  canvas.toDataURL=()=>{encodes++;return 'data:image/jpeg;base64,'+Buffer.alloc(409601).toString('base64');};
  const s=createSnapshotter({navigator:{mediaDevices:{getUserMedia:async()=>{opens++;return stream;}}},document:fakeDoc(fakeVideo(),canvas)});
  const r=await s.captureOnce({maxBytes:409600,quality:0.75});
  assert.equal(r.ok,false);assert.equal(r.error,'capture_too_large');
  assert.equal(r.base64,undefined,'no oversized payload reaches the caller');
  assert.equal(encodes,2,'at most one re-encoding');assert.equal(opens,1);
  assert.ok(stream.track.stopped);assert.equal(s.busy,false);
});

test('maxBytes: empty second encoding fails instead of returning original oversized payload',async()=>{
  let encodes=0;
  const stream=facingStream('environment'),canvas=fakeCanvas();
  canvas.toDataURL=()=>++encodes===1?'data:image/jpeg;base64,'+Buffer.alloc(409601).toString('base64'):'data:image/jpeg;base64,';
  const s=createSnapshotter({navigator:{mediaDevices:{getUserMedia:async()=>stream}},document:fakeDoc(fakeVideo(),canvas)});
  const r=await s.captureOnce({maxBytes:409600,quality:0.75});
  assert.equal(r.ok,false);assert.equal(r.error,'capture_encode_failed');assert.equal(r.base64,undefined);
  assert.equal(encodes,2);assert.ok(stream.track.stopped);
});

test('resolveCameraProfile: URL beats storage beats default',async()=>{
  assert.equal(resolveCameraProfile({search:'?cam=watch'}),'single-any');
  assert.equal(resolveCameraProfile({search:'?x=1&cam=watch'}),'single-any');
  assert.equal(resolveCameraProfile({search:'?cam=phone',read:()=>'watch'}),'rear-strict');
  assert.equal(resolveCameraProfile({search:'',read:()=>'watch'}),'single-any');
  assert.equal(resolveCameraProfile({search:'',read:()=>null}),'rear-strict');
  assert.equal(resolveCameraProfile({}),'rear-strict');
});

test('watchCameraLikely: one videoinput and short edge<=600 only',async()=>{
  const one={mediaDevices:{enumerateDevices:async()=>[{kind:'videoinput'}]}};
  const two={mediaDevices:{enumerateDevices:async()=>[{kind:'videoinput'},{kind:'videoinput'}]}};
  const broken={mediaDevices:{enumerateDevices:async()=>{throw new Error('x');}}};
  assert.equal(await watchCameraLikely({nav:one,shortEdge:480}),true);
  assert.equal(await watchCameraLikely({nav:two,shortEdge:480}),false);
  assert.equal(await watchCameraLikely({nav:one,shortEdge:601}),false);
  assert.equal(await watchCameraLikely({nav:broken,shortEdge:480}),false);
  assert.equal(await watchCameraLikely({nav:{},shortEdge:480}),false);
});

test('requestWatchWakeLock: absent API is silent, denial is quiet, held lock returned',async()=>{
  assert.equal((await requestWatchWakeLock({nav:{}})).state,'unsupported');
  const denied={wakeLock:{request:async()=>{const e=new Error('no');e.name='NotAllowedError';throw e;}}};
  const dr=await requestWatchWakeLock({nav:denied});
  assert.equal(dr.state,'denied:NotAllowedError');assert.equal(dr.lock,null);
  const sentinel={released:false,addEventListener(){}};
  const held=await requestWatchWakeLock({nav:{wakeLock:{request:async()=>sentinel}}});
  assert.equal(held.state,'held');assert.equal(held.lock,sentinel);
});

// ── M99 compat: ideal 1280 constraints + mirror 0 (WP3/WP4) ────────────

test('single-any: camera request caps long edge via width/height ideal 1280',async()=>{
  for(const devices of [[{kind:'videoinput',deviceId:'cam-1'}],[],null]){
    const calls=[];const stream=facingStream('user');
    const nav={mediaDevices:{getUserMedia:async c=>{calls.push(c);return stream;},enumerateDevices:devices===null?async()=>{throw new Error('denied');}:async()=>devices}};
    const s=createSnapshotter({navigator:nav,document:fakeDoc(fakeVideo(),fakeCanvas())});
    const r=await s.captureOnce({facingMode:'environment',cameraProfile:'single-any'});
    assert.equal(r.ok,true);
    assert.equal(calls[0].video.width.ideal,1280);assert.equal(calls[0].video.height.ideal,1280);
    assert.ok(stream.track.stopped,'track released after capture');
  }
});

test('single-any: reported user facing saves unmirrored frame (mirror 0) and stops track',async()=>{
  let transformed=false,drawn=0;
  const ctx={drawImage(){drawn++;},setTransform(){transformed=true},transform(){transformed=true},scale(){transformed=true},translate(){transformed=true},rotate(){transformed=true},
    getImageData:(x=0,y=0,w=16,h=16)=>{const d=new Uint8ClampedArray(w*h*4);for(let i=0;i<d.length;i+=4){const v=(i/4)%2?32:96;d[i]=v;d[i+1]=v;d[i+2]=v;d[i+3]=255;}return{data:d};}};
  const canvas={width:0,height:0,getContext:()=>ctx,toDataURL:()=>'data:image/jpeg;base64,QUJD'};
  const stream=facingStream('user');
  const nav={mediaDevices:{getUserMedia:async()=>stream,enumerateDevices:async()=>[]}};
  const s=createSnapshotter({navigator:nav,document:fakeDoc(fakeVideo(),canvas)});
  const r=await s.captureOnce({facingMode:'environment',cameraProfile:'single-any'});
  assert.equal(r.ok,true);assert.equal(r.reportedFacing,'user');
  assert.equal(drawn,2,'frame drawn once to canvas plus once to stat thumbnail');assert.equal(transformed,false,'no mirror/flip transform applied');
  assert.ok(stream.track.stopped,'camera released immediately after capture');
});

test('single-any: retry after deviceId miss also carries ideal 1280',async()=>{
  const calls=[];const stream=facingStream('left');
  const miss=new Error('gone');miss.name='NotFoundError';
  const nav={mediaDevices:{getUserMedia:async c=>{calls.push(c);if(calls.length===1)throw miss;return stream;},enumerateDevices:async()=>[{kind:'videoinput',deviceId:'cam-1'}]}};
  const s=createSnapshotter({navigator:nav,document:fakeDoc(fakeVideo(),fakeCanvas())});
  const r=await s.captureOnce({facingMode:'environment',cameraProfile:'single-any'});
  assert.equal(r.ok,true);assert.equal(calls.length,2);
  assert.equal(calls[1].video.width.ideal,1280);assert.equal(calls[1].video.height.ideal,1280);
});

test('rear-strict: phone path still omits resolution hints',async()=>{
  const calls=[];const nav={mediaDevices:{getUserMedia:async c=>{calls.push(c);return facingStream('environment');}}};
  const s=createSnapshotter({navigator:nav,document:fakeDoc(fakeVideo(),fakeCanvas())});
  const r=await s.captureOnce({facingMode:'environment'});
  assert.equal(r.ok,true);
  assert.equal(calls[0].video.width,undefined);assert.equal(calls[0].video.height,undefined);
});

// WP2 shared-source regressions (ported from codex isolated candidate 7da4f389).
// Synthetic encoders measure byte contracts, not JPEG quality.
function wp2Stream(){
  const stream=fakeStream();
  for(const track of stream.tracks){const stop=track.stop;track.readyState='live';track.stop=function(){stop.call(this);this.readyState='ended';};}
  return stream;
}
function wp2Fixture(sizes,{width=640,height=480,onEncode}={}){
  const stream=wp2Stream(),video={...fakeVideo(),videoWidth:width,videoHeight:height};
  const encodes=[],draws=[];let opens=0;
  const doc={createElement:tag=>{
    if(tag==='video')return video;
    const canvas=fakeCanvas(),base=canvas.getContext();
    canvas.getContext=()=>({...base,drawImage(input,x,y,w,h){draws.push({input,w,h});},rotate(){throw Error('unexpected rotation');},scale(){throw Error('unexpected mirroring');}});
    canvas.toDataURL=(mime,quality)=>{const bytes=sizes[Math.min(encodes.length,sizes.length-1)];encodes.push({bytes,width:canvas.width,height:canvas.height,quality});onEncode?.();return 'data:'+mime+';base64,'+Buffer.alloc(bytes).toString('base64');};
    return canvas;
  }};
  const snapshotter=createSnapshotter({navigator:{mediaDevices:{getUserMedia:async()=>{opens++;return stream;}}},document:doc});
  return {snapshotter,stream,video,encodes,draws,get opens(){return opens;}};
}

for(const [label,maxBytes] of [['omitted',undefined],['zero',0],['negative',-1],['NaN',NaN],['Infinity',Infinity],['819200',819200],['numeric-string','819200'],['invalid-string','invalid']])test('WP2 hard 400KiB cap: '+label+' cannot return 409601 bytes',async()=>{
  const f=wp2Fixture([409601]),r=await f.snapshotter.captureOnce(maxBytes===undefined?{}:{maxBytes});
  assert.equal(r.ok,false,'an over-cap result must be rejected after bounded encoding');
  assert.equal(r.error,'capture_too_large');assert.equal(r.base64,undefined);
  assert.ok(f.encodes.length<=4,'one initial encode plus at most three shrink steps');assert.equal(f.opens,1);
  assert.ok(f.stream.tracks.every(t=>t.readyState==='ended'));
});

for(const bytes of [409599,409600])test('WP2 default boundary '+bytes+' uses one encode',async()=>{
  const f=wp2Fixture([bytes]),r=await f.snapshotter.captureOnce();
  assert.equal(r.ok,true);assert.equal(r.bytes,bytes);assert.equal(Buffer.from(r.base64,'base64').length,bytes);
  assert.equal(f.encodes.length,1);assert.equal(f.opens,1);assert.ok(f.stream.tracks.every(t=>t.readyState==='ended'));
});

test('WP2 2MiB frame with default cap shrinks same frame to 400000 bytes',async()=>{
  const f=wp2Fixture([2*1024*1024,400000]),r=await f.snapshotter.captureOnce();
  assert.equal(r.ok,true);assert.equal(r.bytes,400000);assert.equal(Buffer.from(r.base64,'base64').length,400000);
  assert.ok(f.encodes.length>1&&f.encodes.length<=4);assert.equal(f.opens,1);
  assert.ok(f.stream.tracks.every(t=>t.readyState==='ended'));
});

test('WP2 explicit-cap 2MiB rejection terminates within three shrink steps',async()=>{
  const f=wp2Fixture([2*1024*1024]),r=await f.snapshotter.captureOnce({maxBytes:409600});
  assert.equal(r.ok,false);assert.equal(r.error,'capture_too_large');assert.equal(r.base64,undefined);
  assert.ok(f.encodes.length<=4);assert.equal(f.opens,1);assert.ok(f.stream.tracks.every(t=>t.readyState==='ended'));
});

test('WP2 decoded portrait video retains orientation through same-frame reduction',async()=>{
  const f=wp2Fixture([2*1024*1024,400000],{width:720,height:1280}),r=await f.snapshotter.captureOnce({maxBytes:409600});
  assert.equal(r.ok,true);assert.equal(f.draws[0].input,f.video);
  assert.deepEqual([f.encodes[0].width,f.encodes[0].height],[720,1280]);assert.ok(r.height>r.width);
  assert.ok(Math.abs(r.width/r.height-720/1280)<0.003,'rounding preserves the portrait aspect ratio');
  assert.equal(r.bytes,400000);assert.equal(f.opens,1);assert.ok(f.stream.tracks.every(t=>t.readyState==='ended'));
  console.log('WP2_FIXTURE portrait '+JSON.stringify({input:[720,1280],output:[r.width,r.height],bytes:r.bytes,encodes:f.encodes.length,opens:f.opens}));
});

test('WP2 duplicate capture opens camera once and releases all owned tracks',async()=>{
  let grant,opens=0;const stream=wp2Stream();
  const s=createSnapshotter({navigator:{mediaDevices:{getUserMedia:()=>{opens++;return new Promise(resolve=>grant=resolve);}}},document:fakeDoc(fakeVideo(),fakeCanvas())});
  const pending=s.captureOnce(),duplicate=await s.captureOnce();
  assert.equal(duplicate.error,'capture_busy');assert.equal(opens,1);grant(stream);
  assert.equal((await pending).ok,true);assert.ok(stream.tracks.every(t=>t.readyState==='ended'));
});

test('WP2 Stop on video-ready returns no payload and ends owned tracks',async()=>{
  const f=wp2Fixture([3]),r=await f.snapshotter.captureOnce({onState:event=>{if(event.stage==='video_ready')f.snapshotter.stop();}});
  assert.equal(r.ok,false);assert.equal(r.error,'cancelled');assert.equal(r.base64,undefined);
  assert.equal(f.encodes.length,0);assert.ok(f.stream.tracks.every(t=>t.readyState==='ended'));
});

for(const stage of ['black_checked','encoded','released'])test('WP2 Stop at '+stage+' cannot return an uploadable payload',async()=>{
  const f=wp2Fixture([3]),r=await f.snapshotter.captureOnce({onState:event=>{if(event.stage===stage)f.snapshotter.stop();}});
  assert.equal(r.ok,false,'Stop must win over a synchronously completing capture');
  assert.equal(r.error,'cancelled');assert.equal(r.base64,undefined);assert.ok(f.stream.tracks.every(t=>t.readyState==='ended'));
});

test('WP2 late permission after Stop ends tracks and never reaches upload continuation',async()=>{
  let grant,uploads=0;const stream=wp2Stream();
  const s=createSnapshotter({navigator:{mediaDevices:{getUserMedia:()=>new Promise(resolve=>grant=resolve)}},document:fakeDoc(fakeVideo(),fakeCanvas())});
  const pending=s.captureOnce().then(result=>{if(result.ok)uploads++;return result;});
  s.stop();assert.equal((await pending).error,'cancelled');grant(stream);await Promise.resolve();await Promise.resolve();
  assert.ok(stream.tracks.every(t=>t.readyState==='ended'));assert.equal(uploads,0);
});

test('WP2 shrink escalates a second and third step while every step still exceeds cap',async()=>{
  const f=wp2Fixture([2*1024*1024,500000,450000,400000]),r=await f.snapshotter.captureOnce({maxBytes:409600});
  assert.equal(r.ok,true,'third shrink step lands under cap: '+JSON.stringify(r));assert.equal(r.bytes,400000);
  assert.equal(f.encodes.length,4,'one initial encode plus three shrink steps');
  assert.ok(f.encodes[1].width<f.encodes[0].width&&f.encodes[2].width<f.encodes[1].width&&f.encodes[3].width<f.encodes[2].width,'each shrink step is strictly smaller');
  assert.equal(f.opens,1);assert.ok(f.stream.tracks.every(t=>t.readyState==='ended'));
});

test('WP2 three improving shrink steps still over cap ends as capture_too_large',async()=>{
  const f=wp2Fixture([2*1024*1024,500000,450000,430000]),r=await f.snapshotter.captureOnce({maxBytes:409600});
  assert.equal(r.ok,false);assert.equal(r.error,'capture_too_large');assert.equal(r.base64,undefined);
  assert.equal(f.encodes.length,4,'bounded at three shrink steps');assert.equal(f.opens,1);
  assert.ok(f.stream.tracks.every(t=>t.readyState==='ended'));
});

function startupFixture({dark=false,hold=false,poll=false}={}){
 let frames=0,opens=0,stopped=false,encoded=0,frameCallback=null,cancelledFrames=0;
 const track={stop(){stopped=true;},getSettings:()=>({facingMode:'environment'})};
 const stream={getTracks:()=>[track],getVideoTracks:()=>[track]};
 const video={readyState:2,videoWidth:640,videoHeight:480,play:async()=>{},srcObject:null,
 requestVideoFrameCallback(callback){frameCallback=callback;if(!hold)queueMicrotask(()=>{frames++;callback(0,{});});return 1;},
 cancelVideoFrameCallback(){cancelledFrames++;}};
 const canvas=()=>({width:0,height:0,getContext:()=>({drawImage(){},getImageData:(x,y,w,h)=>{
  const data=new Uint8ClampedArray(w*h*4);for(let i=0;i<data.length;i+=4){const v=!dark&&frames>0?((i/4)%2?32:96):0;data[i]=data[i+1]=data[i+2]=v;data[i+3]=255;}return{data};
 }}),toDataURL(){encoded++;return 'data:image/jpeg;base64,QUJD';}});
 const snapshotter=createSnapshotter({navigator:{mediaDevices:{getUserMedia:async()=>{opens++;return stream;}}},document:{createElement:tag=>tag==='video'?video:canvas()},setTimer:(fn,ms)=>setTimeout(()=>{if(poll&&ms===120)frames++;fn();},ms)});
 return {snapshotter,get frames(){return frames},get opens(){return opens},get stopped(){return stopped},get encoded(){return encoded},get cancelledFrames(){return cancelledFrames},get waiting(){return frameCallback!==null},video};
}
test('startup black frame advances to a usable frame on the same camera before upload',async()=>{
 const f=startupFixture();const r=await f.snapshotter.captureOnce({timeoutMs:1000});
 assert.equal(r.ok,true,'first black startup frame must not discard the following usable frame');
 assert.equal(r.base64,'QUJD');assert.equal(f.frames,1);assert.equal(f.opens,1);assert.equal(f.encoded,1);assert.equal(f.stopped,true);assert.equal(f.video.srcObject,null);
});
test('persistently black camera remains rejected after bounded same-stream frames',async()=>{
 const f=startupFixture({dark:true});const r=await f.snapshotter.captureOnce({timeoutMs:1000});
 assert.equal(r.ok,false);assert.equal(r.error,'camera_black_frame');assert.equal(f.frames,2);assert.equal(f.opens,1);assert.equal(f.encoded,0);assert.equal(f.stopped,true);
});
test('Stop while waiting for a startup replacement frame returns no uploadable image',async()=>{
 const f=startupFixture({hold:true});const pending=f.snapshotter.captureOnce({timeoutMs:1000});
 await new Promise(setImmediate);assert.equal(f.waiting,true,'capture should await the next frame');f.snapshotter.stop();
 const r=await pending;assert.equal(r.ok,false);assert.equal(r.error,'cancelled');assert.equal(r.base64,undefined);assert.equal(f.stopped,true);assert.equal(f.cancelledFrames,1);assert.equal(f.encoded,0);
});

test('unpresented video still samples a usable next frame when its frame callback does not fire',async()=>{
 const f=startupFixture({hold:true,poll:true});const r=await f.snapshotter.captureOnce({timeoutMs:500});
 assert.equal(r.ok,true,'off-DOM video must not depend solely on compositor callbacks');assert.equal(r.base64,'QUJD');assert.equal(f.frames,1);assert.equal(f.opens,1);assert.equal(f.encoded,1);assert.equal(f.stopped,true);assert.equal(f.cancelledFrames,1);
});

// ── fold6 rear-strict 기본 고정 (2026-11-26 브리프) ─────────────────────
// 워치(single-any)는 명시 선택일 때만. 폴드 계열 별칭·미지 값·읽기 실패는
// 모두 폴드6 후면(rear-strict)으로 수렴하고 자동 감지는 프로필을 바꾸지 않는다.
const fs=require('node:fs'),path=require('node:path');
const DISPLAY_DIR=path.join(__dirname,'..','..','..','main','resources','static','assets','display');
const SNAP_SRC=fs.readFileSync(path.join(DISPLAY_DIR,'display-snapshot.js'),'utf8');
const FOCUS_SRC=fs.readFileSync(path.join(DISPLAY_DIR,'display-focus-controls.js'),'utf8');
const INDEX_SRC=fs.readFileSync(path.join(DISPLAY_DIR,'index.html'),'utf8');

for(const key of ['watch-cam','watchcam'])
  test(`fold6-default: ?cam=${key} still means explicit watch`,()=>{
    assert.equal(resolveCameraProfile({search:`?cam=${key}`}),'single-any');
  });
for(const key of ['fold','fold6','fold-rear','fold6-rear','fold-rear-strict','phone-rear','galaxy-fold','zfold','zfold6'])
  test(`fold6-default: ?cam=${key} normalizes to rear-strict`,()=>{
    assert.equal(resolveCameraProfile({search:`?cam=${key}`}),'rear-strict');
  });
test('fold6-default: an explicit fold URL wins over stored watch',()=>{
  for(const key of ['fold6','fold','phone','rear-strict'])
    assert.equal(resolveCameraProfile({search:`?cam=${key}`,read:()=>'watch'}),'rear-strict');
});
test('fold6-default: stored watch aliases still select single-any',()=>{
  for(const v of ['watch','single-any','watch-cam','watchcam','WATCH'])
    assert.equal(resolveCameraProfile({read:()=>v}),'single-any');
});
test('fold6-default: unknown/empty/auto stored values stay rear-strict',()=>{
  for(const v of ['fold6','phone','auto','','junk',null,undefined,7])
    assert.equal(resolveCameraProfile({read:()=>v}),'rear-strict');
});
test('fold6-default: a throwing storage read can never yield watch',()=>{
  assert.equal(resolveCameraProfile({read:()=>{throw Error('denied');}}),'rear-strict');
});
test('fold6-default: a watch-looking device does not self-promote without an explicit setting',async()=>{
  const nav={mediaDevices:{enumerateDevices:async()=>[{kind:'videoinput'}]}};
  assert.equal(await watchCameraLikely({nav,shortEdge:360}),true,'watch-like hints are allowed');
  assert.equal(resolveCameraProfile({search:'',read:()=>null}),'rear-strict','profile stays fold6 rear');
});

// 정적 계약 — UI 기본 선택과 프로필 결정의 SSOT.
test('fold6-default: index.html nf-snapshot-source first option is selected 폴드6 후면 (기본)',()=>{
  const m=INDEX_SRC.match(/<select id="nf-snapshot-source"[^>]*>\s*<option value="FOLD_REAR"([^>]*)>([^<]*)</);
  assert.ok(m,'FOLD_REAR must be the first option');
  assert.match(m[1],/selected/);
  assert.match(m[2],/폴드6 후면 카메라 \(기본\)/);
});
test('fold6-default: only one snapshot-source option is pre-selected',()=>{
  const sel=INDEX_SRC.match(/<select id="nf-snapshot-source"[\s\S]*?<\/select>/);
  assert.ok(sel);assert.equal((sel[0].match(/selected/g)||[]).length,1);
});
test('fold6-default: index.html nf-watch-camera ships unchecked',()=>{
  const m=INDEX_SRC.match(/<input id="nf-watch-camera"[^>]*>/);
  assert.ok(m);assert.ok(!/checked/.test(m[0]));
});
test('fold6-default: controls claim source maps the non-watch profile to phone',()=>{
  assert.match(FOCUS_SRC,/cameraProfile==='single-any'\?'watch':'phone'/);
});
test('fold6-default: the watch profile stays device-local under awx.display.camProfile',()=>{
  assert.match(FOCUS_SRC,/camProfileKey='awx\.display\.camProfile'/);
});
test('fold6-default: the watch toggle mirrors the explicit profile only',()=>{
  assert.match(FOCUS_SRC,/watchToggle\.checked=watchMode/);
});
test('fold6-default: snapshot source normalizes to FOLD_REAR on paint and save',()=>{
  assert.match(FOCUS_SRC,/normSnapSource/);
  assert.match(FOCUS_SRC,/'FOLD_REAR','DUAL','META_GLASSES'/);
});
test('fold6-default: the resolver cannot auto-detect (no enumerateDevices inside)',()=>{
  const i=SNAP_SRC.indexOf('function resolveCameraProfile'),j=SNAP_SRC.indexOf('function watchCameraLikely');
  assert.ok(i>=0&&j>i);assert.ok(!SNAP_SRC.slice(i,j).includes('enumerateDevices'));
});
test('fold6-default: fold aliases are explicit literals next to the rear-strict default',()=>{
  assert.match(SNAP_SRC,/'fold6'/);assert.match(SNAP_SRC,/'zfold6'/);assert.match(SNAP_SRC,/return 'rear-strict'/);
});
