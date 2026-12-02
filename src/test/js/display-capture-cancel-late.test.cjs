const {test}=require('node:test'),assert=require('node:assert/strict');
const {mount}=require('../../../main/resources/static/assets/display/display-focus-controls.js');
const DisplaySnapshot=require('../../../main/resources/static/assets/display/display-snapshot.js');
const flush=()=>new Promise(setImmediate);
const deferred=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return{promise,resolve,reject};};
const HOLD=Symbol('hold');

// Late-arrival fences for cancel: every result delivered after close()/cancelCaptureJobs
// must be dropped without touching preview, status text, the job map, or a successor job.
// The real DisplaySnapshot module runs here so getUserMedia/track cleanup is exercised.
function node(tag='div'){
  const n={tagName:String(tag).toUpperCase(),id:'',type:'',value:'',checked:false,disabled:false,hidden:false,textContent:'',children:[],dataset:{},style:{},
    append(...rows){this.children.push(...rows);},replaceChildren(...rows){this.children=[...rows];},
    removeAttribute(name){delete this[name];},setAttribute(name,v){this[name]=v;},
    addEventListener(){},removeEventListener(){},focus(){},remove(){},querySelector(){return null;}};
  n.ownerDocument={createElement:t=>node(t)};return n;
}
function fakeVideo(){return{muted:false,playsInline:false,srcObject:null,readyState:4,videoWidth:640,videoHeight:480,play:async()=>{},onloadeddata:null,onerror:null};}
function fakeCanvas(){
  const ctx={drawImage(){},getImageData:(x,y,w,h)=>{const d=new Uint8ClampedArray(w*h*4);
    for(let i=0;i<w*h;i++){const v=i%2?255:80;d[i*4]=d[i*4+1]=d[i*4+2]=v;d[i*4+3]=255;}return{data:d};}};
  return{width:0,height:0,getContext:()=>ctx,toDataURL:()=>'data:image/jpeg;base64,QUJDQUJD'};
}
function settingsReply(){
  return{settingsVersion:1,cacheScope:'a'.repeat(64),settings:{enabled:true,wakeWord:'노바',cameraWakeWord:'데빈',exitWord:'클린',
    utteranceQuietMs:1200,followupIdleMs:20000,wakeListenTimeoutMs:8000,answerLengthChars:400,quickAnswerEnabled:false,
    answerPreset:'GENERAL',answerInstruction:'',reasoningPreset:'STANDARD',webSearchEnabled:false,
    presentation:{sequentialTextEnabled:false,charIntervalMs:80,maxVisibleLines:6,autoFadeEnabled:false,tailHoldMs:5000,fadeMs:300},
    snapshot:{enabled:true,source:'FOLD_REAR',cameraAllowed:true},
    answerSelection:{mode:'AUTO',modelId:null,routing:{executionTarget:'AUTO',fallbackAllowed:false,allowedFallbackIds:[]}},
    recentContext:{enabled:false,maxAgeSeconds:90,maxUtterances:4,tokenBudget:640},
    memory:{mode:'RECALL',graphMode:'ON',maxEvidence:3,embeddingPrefer:'LOCAL_ONLY',webOnUnknown:false},
    cameraAliases:[],lunaScripts:[]}};
}
function fixture(holdRoutes=[]){
  const elements=new Map(),calls=[],grants=[],tracks=[];
  const hold=new Set(holdRoutes);
  const element=id=>{if(!elements.has(id)){const n=node();n.id=id;n.type='number';n.hidden=true;elements.set(id,n);}return elements.get(id);};
  const doc={hidden:false,body:node('body'),documentElement:node('html'),getElementById:element,
    createElement:tag=>tag==='video'?fakeVideo():tag==='canvas'?fakeCanvas():node(tag),addEventListener(){},removeEventListener(){}};
  const mkStream=()=>{const track={stopped:false,readyState:'live',stop(){this.stopped=true;this.readyState='ended';},getSettings:()=>({facingMode:'environment'})};
    tracks.push(track);return{track,getTracks:()=>[track],getVideoTracks:()=>[track]};};
  const nav={mediaDevices:{getUserMedia:()=>{const d=deferred();grants.push(d);return d.promise;},enumerateDevices:async()=>[]}};
  const host={NovaFocus:{createProjection:()=>({update(){},visibility(){},isActive:()=>false,dispose(){},dismiss(){},reset(){},togglePause:()=>false,replay(){}}),
      receiptSender:()=>()=>{},CLOSE_REASONS:{},closeReasonText:r=>r},
    DisplaySnapshot,navigator:nav,location:{search:''},localStorage:{getItem:()=>null,setItem(){},removeItem(){}},
    screen:{width:1280,height:800},innerWidth:1280,innerHeight:800,Date,console,
    crypto:{randomUUID:()=>'11111111-1111-4111-8111-111111111111'},setTimeout,clearTimeout,setInterval,clearInterval,
    addEventListener(){},removeEventListener(){}};
  const reply=route=>{
    if(route==='settings/read')return settingsReply();
    if(route==='snapshot/claim')return{claimed:true,granted:true};
    if(route==='snapshot/result')return{accepted:true};
    return{};
  };
  const client={state:{epoch:1,connection:'READY'},focusRequest(route,body){
    const call={route,body};calls.push(call);
    if(hold.has(route)){call.gate=deferred();return call.gate.promise;}
    return Promise.resolve(reply(route));}};
  const controls=mount({host,document:doc,client,cache:{read:async()=>({pages:{},outbox:[]}),change:async(scope,fn)=>{const row={pages:{},outbox:[]};fn(row);return row;},clear(){}}});
  assert.ok(controls,'controls must mount');
  const state={assistId:'assist-1',epoch:1,ready:true,connection:'READY',focusProducer:true};
  const command=(id='cap-a',extra={})=>({...state,focusControl:{kind:'snapshot',trigger:'camera_wake',source:'FOLD_REAR',
    requestId:'req-'+id,captureId:id,expiresInMs:12000,claimed:false,...extra}});
  return{controls,element,calls,grants,tracks,mkStream,client,state,command,
    async ready(){controls.update(state);await flush();await flush();},
    byRoute:route=>calls.filter(c=>c.route===route),
    status:()=>element('nova-snapshot-status').textContent,
    preview:()=>element('nf-snapshot-preview')};
}

test('T1 cancel while getUserMedia pending: late grant releases tracks, uploads nothing',async()=>{
  const f=fixture();try{await f.ready();
    f.controls.update(f.command());await flush();await flush();
    assert.equal(f.byRoute('snapshot/claim').length,1);assert.equal(f.grants.length,1,'claim granted -> camera requested');
    const statusBefore=f.status();await f.controls.close();
    f.grants[0].resolve(f.mkStream());await flush();await flush();
    assert.equal(f.tracks[0].stopped,true,'late-granted track must be stopped');
    assert.equal(f.byRoute('snapshot/result').length,0,'no result POST after cancel');
    assert.equal(f.preview().hidden,true);assert.equal(f.preview().src,undefined);
    assert.equal(f.status(),statusBefore,'cancel must not write a send/success status');
  }finally{f.controls.dispose();}
});

test('T2 cancel while claim POST in flight: late granted claim never starts captureOnce',async()=>{
  const f=fixture(['snapshot/claim']);try{await f.ready();
    f.controls.update(f.command());await flush();await flush();
    assert.equal(f.byRoute('snapshot/claim').length,1);assert.equal(f.grants.length,0,'camera must wait for claim');
    const statusBefore=f.status();await f.controls.close();
    f.byRoute('snapshot/claim')[0].gate.resolve({claimed:true,granted:true});await flush();await flush();
    assert.equal(f.grants.length,0,'late claim must not open the camera');
    assert.equal(f.byRoute('snapshot/result').length,0);
    assert.equal(f.preview().hidden,true);assert.equal(f.preview().src,undefined);
    assert.equal(f.status(),statusBefore);
  }finally{f.controls.dispose();}
});

test('T3 cancel while result upload in flight: 5xx rejection after cancel triggers no retry',async()=>{
  const f=fixture(['snapshot/result']);try{await f.ready();
    f.controls.update(f.command());await flush();await flush();
    f.grants[0].resolve(f.mkStream());await flush();await flush();
    assert.equal(f.byRoute('snapshot/result').length,1,'upload in flight');
    const statusBefore=f.status();await f.controls.close();
    f.byRoute('snapshot/result')[0].gate.reject(Object.assign(new Error('display_http'),{status:503}));
    await flush();await flush();
    assert.equal(f.byRoute('snapshot/result').length,1,'cancelled job must not retry the upload');
    assert.equal(f.byRoute('snapshot/claim').length,1);
    assert.equal(f.status(),statusBefore);
  }finally{f.controls.dispose();}
});

test('T4 late result of cancelled job A cannot stop, clear or overwrite active job B',async()=>{
  const f=fixture(['snapshot/result']);try{await f.ready();
    f.controls.update(f.command('cap-a'));await flush();await flush();
    f.grants[0].resolve(f.mkStream());await flush();await flush();
    assert.equal(f.byRoute('snapshot/result').length,1,'A upload in flight');
    await f.controls.close();
    f.controls.update(f.command('cap-b'));await flush();await flush();
    assert.equal(f.byRoute('snapshot/claim').length,2);assert.equal(f.grants.length,2);
    f.grants[1].resolve(f.mkStream());await flush();await flush();
    assert.equal(f.byRoute('snapshot/result').length,2,'B upload in flight');
    const statusB=f.status();
    f.byRoute('snapshot/result')[0].gate.resolve({accepted:true,duplicate:false});await flush();await flush();
    assert.equal(f.status(),statusB,"A's late completion must not clear B's status");
    assert.equal(f.byRoute('snapshot/result').length,2,'A must not post again');
    assert.equal(f.preview().hidden,true);assert.equal(f.preview().src,undefined);
    f.byRoute('snapshot/result')[1].gate.resolve({accepted:true});await flush();await flush();
    assert.equal(f.byRoute('snapshot/result')[1].body.captureId,'cap-b');
    assert.equal(f.byRoute('snapshot/result')[1].body.imageBase64,'QUJDQUJD','B delivers its own image');
    assert.equal(f.status(),'','B completes normally and clears its status');
    assert.equal(f.tracks[0].stopped,true);assert.equal(f.tracks[1].stopped,true);
  }finally{f.controls.dispose();}
});

test('T5 test-shot cancelled mid-capture: late grant never paints the preview',async()=>{
  const f=fixture();try{await f.ready();
    f.element('nf-camera-allowed').checked=true;
    const shot=f.element('nf-snapshot-test').onclick();await flush();await flush();
    assert.equal(f.grants.length,1,'test-shot opened the camera');
    await f.controls.close();
    f.grants[0].resolve(f.mkStream());await shot;await flush();await flush();
    assert.equal(f.tracks[0].stopped,true);
    assert.equal(f.preview().hidden,true);assert.equal(f.preview().src,undefined,'late shot must not set preview src');
    assert.equal(f.element('nf-snapshot-test-status').textContent.includes('이 기기에서만 확인했습니다'),false,'no success text after cancel');
    assert.equal(f.byRoute('snapshot/claim').length,0);assert.equal(f.byRoute('snapshot/result').length,0,'test-shot never uploads');
  }finally{f.controls.dispose();}
});
