const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');

const sourcePath=process.env.SNAPSHOT_MODULE||path.resolve(__dirname,'../../../main/resources/static/assets/display/display-snapshot.js');
const source=fs.readFileSync(sourcePath,'utf8');
const deferred=()=>{let resolve,reject;const promise=new Promise((yes,no)=>{resolve=yes;reject=no;});return {promise,resolve,reject};};
const flush=async()=>{for(let i=0;i<16;i++)await Promise.resolve();};
function stream(){
  const track={stopped:false,stop(){this.stopped=true;},getSettings:()=>({facingMode:'environment'})};
  return {track,getTracks:()=>[track],getVideoTracks:()=>[track]};
}
function harness(enumerate,getMedia){
  const clock={time:0,next:0,timers:new Map(),requests:[]};
  class FakeDate extends Date{static now(){return clock.time;}}
  const module={exports:{}};
  vm.runInNewContext(source,{module,Date:FakeDate});
  const video={readyState:2,videoWidth:640,videoHeight:480,play:async()=>{}};
  const canvas={getContext:()=>({drawImage(){},getImageData:(x,y,w,h)=>{
    const data=new Uint8ClampedArray(w*h*4);
    for(let i=0;i<data.length;i+=4){const value=i%8?32:96;data[i]=value;data[i+1]=value;data[i+2]=value;data[i+3]=255;}
    return {data};
  }}),toDataURL:()=>'data:image/jpeg;base64,QUJD'};
  const capture=module.exports.createSnapshotter({
    navigator:{mediaDevices:{enumerateDevices:enumerate,getUserMedia:options=>{clock.requests.push({time:clock.time,options});return getMedia(options);}}},
    document:{createElement:tag=>tag==='video'?video:canvas},now:()=>clock.time,
    setTimer:(fn,ms)=>{const id=++clock.next;clock.timers.set(id,{at:clock.time+ms,fn});return id;},
    clearTimer:id=>clock.timers.delete(id)
  });
  clock.advance=async time=>{
    clock.time=time;
    for(const [id,timer] of [...clock.timers])if(timer.at<=time){clock.timers.delete(id);timer.fn();}
    await flush();
  };
  return {capture,clock};
}
const options={cameraProfile:'single-any',timeoutMs:50};

test('permanently pending enumeration settles at the total deadline and permits a new explicit attempt',async()=>{
  const enumeration=deferred();let enumerations=0;
  const {capture,clock}=harness(()=>++enumerations===1?enumeration.promise:Promise.resolve([]),async()=>stream());
  let result;const pending=capture.captureOnce(options).then(value=>result=value);
  try{
    assert.equal(capture.busy,true);
    await clock.advance(50);
    assert.ok(result,'deadline must settle the caller while enumeration remains pending');
    assert.equal(result.error,'camera_request_timeout');assert.equal(capture.busy,false);
    assert.equal(clock.requests.length,0);assert.equal(clock.timers.size,0);
    const next=await capture.captureOnce(options);assert.equal(next.ok,true);
    enumeration.resolve([{kind:'videoinput',deviceId:'late-camera'}]);await flush();
    assert.equal(clock.requests.length,1,'stale enumeration cannot open another stream');
    assert.equal(capture.busy,false);assert.equal(clock.timers.size,0);
  }finally{capture.stop();await pending;}
});

test('enumeration resolved after the deadline cannot open media even before the timer callback runs',async()=>{
  const enumeration=deferred();const {capture,clock}=harness(()=>enumeration.promise,async()=>stream());
  const pending=capture.captureOnce(options);
  try{
    clock.time=51;enumeration.resolve([{kind:'videoinput',deviceId:'late-camera'}]);await flush();
    assert.equal(clock.requests.length,0,'no camera request after the total deadline');
    assert.equal((await pending).error,'camera_request_timeout');assert.equal(capture.busy,false);
    assert.equal(clock.timers.size,0);
  }finally{capture.stop();await pending;}
});

test('enumeration just before the deadline still captures and releases its stream',async()=>{
  const enumeration=deferred(),media=stream();const {capture,clock}=harness(()=>enumeration.promise,async()=>media);
  const pending=capture.captureOnce(options);
  clock.time=49;enumeration.resolve([{kind:'videoinput',deviceId:'one-camera'}]);await flush();
  const result=await pending;assert.equal(result.ok,true);assert.equal(clock.requests.length,1);
  assert.equal(clock.requests[0].time,49);assert.equal(media.track.stopped,true);
  assert.equal(capture.busy,false);assert.equal(clock.timers.size,0);
});

test('enumeration time is deducted from the pending media grant budget',async()=>{
  const enumeration=deferred(),grant=deferred();const {capture,clock}=harness(()=>enumeration.promise,()=>grant.promise);
  let result;const pending=capture.captureOnce(options).then(value=>result=value);
  try{
    clock.time=40;enumeration.resolve([]);await flush();assert.equal(clock.requests.length,1);
    await clock.advance(49);assert.equal(result,undefined);
    await clock.advance(50);assert.ok(result,'grant does not receive a fresh 50ms');
    assert.equal(result.error,'camera_request_timeout');assert.equal(capture.busy,false);
    assert.equal(clock.timers.size,0);
    const late=stream();grant.resolve(late);await flush();assert.equal(late.track.stopped,true);
  }finally{capture.stop();await pending;}
});

test('Stop while enumeration is pending settles cancellation and blocks stale enumeration',async()=>{
  const enumeration=deferred();let count=0;
  const {capture,clock}=harness(()=>++count===1?enumeration.promise:Promise.resolve([]),async()=>stream());
  const pending=capture.captureOnce(options);capture.stop();
  assert.equal((await pending).error,'cancelled');assert.equal(capture.busy,false);
  assert.equal(clock.timers.size,0);enumeration.resolve([{kind:'videoinput',deviceId:'stale'}]);await flush();
  assert.equal(clock.requests.length,0);assert.equal((await capture.captureOnce(options)).ok,true);
  assert.equal(clock.requests.length,1);assert.equal(capture.busy,false);
});

test('immediate enumeration failure keeps the existing ideal media fallback',async()=>{
  const {capture,clock}=harness(async()=>{throw Error('synthetic_enumeration_failure');},async()=>stream());
  const result=await capture.captureOnce(options);assert.equal(result.ok,true);
  assert.equal(clock.requests.length,1);assert.equal(clock.requests[0].options.video.deviceId,undefined);
  assert.equal(clock.requests[0].options.video.facingMode.ideal,'environment');assert.equal(clock.timers.size,0);
});

test('late grant from a timed out attempt is stopped while the next explicit attempt succeeds',async()=>{
  const enumeration=deferred(),firstGrant=deferred(),secondGrant=deferred();let enumerations=0,grants=0;
  const {capture,clock}=harness(()=>++enumerations===1?enumeration.promise:Promise.resolve([]),()=>++grants===1?firstGrant.promise:secondGrant.promise);
  let firstResult;const first=capture.captureOnce(options).then(value=>firstResult=value);
  let second;
  try{
    clock.time=40;enumeration.resolve([]);await flush();await clock.advance(50);
    assert.ok(firstResult,'first attempt settles at its original deadline');
    assert.equal(firstResult.error,'camera_request_timeout');assert.equal(capture.busy,false);
    second=capture.captureOnce(options);await flush();assert.equal(clock.requests.length,2);
    const late=stream();firstGrant.resolve(late);await flush();assert.equal(late.track.stopped,true);
    assert.equal(capture.busy,true,'old result must not end the new attempt');
    const current=stream();secondGrant.resolve(current);assert.equal((await second).ok,true);
    assert.equal(current.track.stopped,true);assert.equal(capture.busy,false);assert.equal(clock.timers.size,0);
  }finally{capture.stop();await first;if(second)await second;}
});

test('a deviceId failure at the deadline cannot start an ideal retry',async()=>{
  const firstGrant=deferred();
  const {capture,clock}=harness(async()=>[{kind:'videoinput',deviceId:'one-camera'}],()=>firstGrant.promise);
  const pending=capture.captureOnce(options);await flush();assert.equal(clock.requests.length,1);
  try{
    clock.time=50;const error=Error('synthetic device mismatch');error.name='OverconstrainedError';firstGrant.reject(error);await flush();
    assert.equal(clock.requests.length,1,'the ideal retry must also check the original deadline');
    assert.equal((await pending).error,'camera_request_timeout');assert.equal(capture.busy,false);assert.equal(clock.timers.size,0);
  }finally{capture.stop();await pending;}
});
