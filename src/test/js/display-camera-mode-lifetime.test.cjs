const path=require('node:path');const ROOT=process.env.DEMO1_CAMERA_ROOT||path.resolve(__dirname,'../../..');
const {test}=require('node:test'),assert=require('node:assert/strict');
const {mount}=require(path.join(ROOT,'main/resources/static/assets/display/display-focus-controls.js'));
const flush=()=>new Promise(setImmediate);
// Synthetic camera fixture copied without changed assertions from display-focus-client.test.cjs.
function cameraControlsFixture(auto=false,opts={}){
 const elements=new Map(),calls=[],captures=[],captureOptions=[],claimResolvers=[];const modeCalls=[],events=new Map();let stops=0,failSave=false;
 const node=tag=>{const n={tagName:String(tag).toUpperCase(),id:'',className:'',type:'',value:'',checked:false,disabled:false,hidden:false,textContent:'',children:[],dataset:{},style:{},scrollHeight:0,clientHeight:0,parentNode:null,append(...rows){for(const r of rows)r.parentNode=this;this.children.push(...rows);},appendChild(row){row.parentNode=this;this.children.push(row);return row;},replaceChildren(...rows){for(const r of rows)r.parentNode=this;this.children=[...rows];},removeAttribute(name){delete this[name];},setAttribute(name,v){this[name]=v;},addEventListener(){},removeEventListener(){},focus(){},remove(){const p=this.parentNode;if(p){const i=p.children.indexOf(this);if(i>=0)p.children.splice(i,1);}this.removed=true;},querySelector(sel){const id=String(sel).replace(/^#/,''),stack=[...this.children];while(stack.length){const c=stack.shift();if(c&&c.id===id)return c;stack.push(...(c.children||[]));}return null;}};Object.defineProperty(n,'lastElementChild',{get(){return this.children[this.children.length-1]||null}});n.ownerDocument={createElement:t=>node(t),defaultView:{}};return n;};
 const element=id=>{if(!elements.has(id)){const n=node('div');n.type='number';n.hidden=true;elements.set(id,n);}return elements.get(id);};
 let settings={enabled:true,wakeWord:'노바',cameraWakeWord:'데빈',utteranceQuietMs:1200,followupIdleMs:20000,wakeListenTimeoutMs:8000,answerLengthChars:400,presentation:{},snapshot:{enabled:auto,source:'FOLD_REAR',cameraAllowed:true}};
 const snapshotApi={createSnapshotter:()=>({captureOnce:options=>new Promise((resolve,reject)=>{captureOptions.push(options);resolve.reject=reject;captures.push(resolve);}),setCameraMode(value){modeCalls.push(value);},stop(){stops++;}})};
 if(opts.profile)snapshotApi.resolveCameraProfile=()=>opts.profile;
 const host={NovaFocus:opts.focusModule||{createProjection:()=>({update(){},visibility(){},isActive:()=>false,dispose(){}}),receiptSender:()=>()=>{}},DisplaySnapshot:snapshotApi};
 Object.assign(host,opts.hostExtra||{});
 const document={getElementById:element,createElement:tag=>node(tag),body:node('body'),hidden:false,addEventListener(type,fn){if(!events.has(type))events.set(type,[]);events.get(type).push(fn);},removeEventListener(){}};
 const controls=mount({host,document,client:opts.client||{focusRequest:async(route,body,requestOptions)=>{calls.push({route,body,options:requestOptions});if(route==='snapshot/claim'){if(opts.holdClaim)return new Promise(resolve=>claimResolvers.push(resolve));return opts.claimReply===undefined?{claimed:true,granted:true}:opts.claimReply;}if(route==='snapshot/result'&&opts.holdUpload)return new Promise(resolve=>claimResolvers.push(resolve));if(route==='settings'){if(failSave)throw Error('synthetic_settings_failed');settings={...settings,...body.settings};}return {settingsVersion:1,settings};}}});
 const state={assistId:'camera-fixture',epoch:1,ready:true,connection:'READY',focusProducer:true,...(opts.state||{})};
 const command=(trigger='camera_wake',id='capture-a',extra={})=>({...state,focusControl:{kind:'snapshot',trigger,source:'FOLD_REAR',requestId:'request-'+id,captureId:id,expiresInMs:12000,claimed:false,...extra}});
 return {controls,element,calls,captures,captureOptions,claimResolvers,command,modeCalls,document,hide(){document.hidden=true;for(const fn of events.get("visibilitychange")||[])fn();},get stops(){return stops;},set failSave(value){failSave=value;},async ready(){controls.update(state);await flush();},save:()=>element('nova-settings-form').onsubmit({preventDefault(){}})};
}


const {createSnapshotter}=require(path.join(ROOT,'main/resources/static/assets/display/display-snapshot.js'));
function snapshotFixture({late=false}={}){
 let opens=0,frame=1,pending;const timers=new Map();let sequence=0;
 const streams=[];
 const makeStream=()=>{const track={readyState:'live',stopped:false,getSettings:()=>({facingMode:'environment'}),stop(){this.stopped=true;this.readyState='ended';}};const stream={getTracks:()=>[track],getVideoTracks:()=>[track]};streams.push(stream);return stream;};
 const nav={mediaDevices:{getUserMedia:()=>{opens++;return late?new Promise(resolve=>pending=resolve):Promise.resolve(makeStream());}}};
 const doc={createElement(tag){if(tag==='video')return {muted:false,playsInline:false,srcObject:null,readyState:2,videoWidth:640,videoHeight:480,play:async()=>{},get frame(){return frame;}};
 const canvas={width:0,height:0,frame:0,toDataURL(){return 'data:image/jpeg;base64,'+Buffer.from('frame-'+this.frame).toString('base64');}};
 canvas.getContext=()=>({drawImage(source){canvas.frame=source.frame;},getImageData(x,y,w,h){const d=new Uint8ClampedArray(w*h*4);for(let i=0;i<d.length;i+=4)d[i]=d[i+1]=d[i+2]=(i%8?32:96);return {data:d};}});return canvas;}};
 const camera=createSnapshotter({navigator:nav,document:doc,setTimer(fn,ms){const id=++sequence;timers.set(id,{fn,ms});return id;},clearTimer(id){timers.delete(id);}});
 return {camera,streams,timers,get opens(){return opens;},nextFrame(){frame++;},resolveLate(){const stream=makeStream();pending(stream);return stream;}};
}
test('explicit camera mode keeps one owned stream and captures a fresh frame for the next question',async()=>{
 const f=snapshotFixture();try{f.camera.setCameraMode?.(true);assert.equal(f.opens,0,'mode entry alone must not capture');
 const first=await f.camera.captureOnce();assert.equal(first.ok,true);assert.equal(f.streams[0].getTracks()[0].stopped,false,'camera must stay on after the first explicit camera question');
 assert.equal(f.timers.size,0,'idle camera mode must not schedule captures');f.nextFrame();
 const second=await f.camera.captureOnce();assert.equal(second.ok,true);assert.equal(f.opens,1,'follow-up reuses the owned camera');assert.notEqual(second.base64,first.base64,'follow-up samples the latest frame');
 assert.equal(f.timers.size,0);f.camera.setCameraMode?.(false);assert.equal(f.streams[0].getTracks()[0].stopped,true,'Nova voice switch releases camera immediately');
 }finally{f.camera.stop();}
});
test('default legacy capture remains one-shot and releases video',async()=>{
 const f=snapshotFixture();const result=await f.camera.captureOnce();assert.equal(result.ok,true);assert.equal(f.streams[0].getTracks()[0].stopped,true);assert.equal(f.timers.size,0);
});
test('stop closes an idle retained camera and never reopens it automatically',async()=>{
 const f=snapshotFixture();f.camera.setCameraMode?.(true);await f.camera.captureOnce();assert.equal(f.streams[0].getTracks()[0].stopped,false);f.camera.stop();await flush();assert.equal(f.streams[0].getTracks()[0].stopped,true);assert.equal(f.opens,1);assert.equal(f.timers.size,0);
});
test('Nova switch during pending camera permission rejects the late stream',async()=>{
 const f=snapshotFixture({late:true});f.camera.setCameraMode?.(true);const capture=f.camera.captureOnce();f.camera.setCameraMode?.(false);const late=f.resolveLate();const result=await capture;assert.equal(result.ok,false);assert.equal(result.error,'cancelled');assert.equal(late.getTracks()[0].stopped,true);assert.equal(f.timers.size,0);
});
const cameraFocus=extra=>({active:true,serverInstanceId:'server-a',activationId:'activation-a',turnId:'turn-a',answerVersion:1,phase:'WAITING',cameraMode:true,...extra});
test('control keeps explicit camera mode across answers and switches off for Nova voice mode',async()=>{
 const f=cameraControlsFixture(false,{state:{focus:cameraFocus()}});try{await f.ready();assert.equal(f.modeCalls.at(-1),true);assert.equal(f.captures.length,0,'mode state must not generate an unsolicited capture');
 f.controls.update({...f.command(),focusControl:null,focus:cameraFocus({phase:'ANSWER_READY',answerVersion:2})});assert.equal(f.modeCalls.at(-1),true);
 f.controls.update({...f.command(),focusControl:null,focus:cameraFocus({cameraMode:false,phase:'LISTENING'})});assert.equal(f.modeCalls.at(-1),false);assert.equal(f.captures.length,0);
 }finally{f.controls.dispose();}
});
test('control releases mode on focus end, loss of producer or reconnect',async()=>{
 for(const change of [{focus:cameraFocus({active:false,phase:'OFF'})},{focusProducer:false},{ready:false,connection:'RECONNECTING'}]){
  const f=cameraControlsFixture(false,{state:{focus:cameraFocus()}});try{await f.ready();assert.equal(f.modeCalls.at(-1),true);f.controls.update({...f.command(),focusControl:null,focus:cameraFocus(),...change});assert.equal(f.modeCalls.at(-1),false);}finally{f.controls.dispose();}
 }
});
test('legacy Focus views do not enable persistent camera mode',async()=>{
 const f=cameraControlsFixture(false,{state:{focus:cameraFocus({cameraMode:undefined})}});try{await f.ready();assert.notEqual(f.modeCalls.at(-1),true);assert.equal(f.captures.length,0);}finally{f.controls.dispose();}
});

test('same-activation Nova switch drops late capture and stale camera commands',async()=>{
 const f=cameraControlsFixture(false,{state:{focus:cameraFocus()}});try{await f.ready();
 const state={...f.command(),focus:cameraFocus()};f.controls.update(state);await flush();assert.equal(f.captures.length,1);
 f.controls.update({...state,focus:cameraFocus({cameraMode:false,phase:'LISTENING'})});
 f.captures[0]({ok:true,base64:'SENSITIVE_SYNTHETIC_FRAME',mimeType:'image/jpeg',width:640,height:480,bytes:3});await flush();
 assert.equal(f.calls.filter(c=>c.route==='snapshot/result').length,0,'late frame must not reach voice question');
 f.controls.update({...state,focus:cameraFocus({cameraMode:false,phase:'LISTENING'})});await flush();assert.equal(f.captures.length,1,'stale command must not reopen camera');
 assert.equal(f.modeCalls.at(-1),false);
 }finally{f.controls.dispose();}
});
test('same-activation Nova switch fences late claims before camera opens',async()=>{
 const f=cameraControlsFixture(false,{holdClaim:true,state:{focus:cameraFocus()}});try{await f.ready();const state={...f.command(),focus:cameraFocus()};
 f.controls.update(state);await flush();assert.equal(f.claimResolvers.length,1);f.controls.update({...state,focusControl:null,focus:cameraFocus({cameraMode:false})});
 f.claimResolvers[0]({claimed:true,granted:true});await flush();assert.equal(f.captures.length,0);assert.equal(f.calls.filter(c=>c.route==='snapshot/result').length,0);
 }finally{f.controls.dispose();}
});
test('camera mode follow-up needs a new command but no repeat camera wake or auto-snapshot setting',async()=>{
 const f=cameraControlsFixture(false,{state:{focus:cameraFocus()}});try{await f.ready();
 f.controls.update({...f.command('auto','follow-up'),focus:cameraFocus()});await flush();assert.equal(f.captures.length,1);
 f.captures[0]({ok:true,base64:'Zm9sbG93',mimeType:'image/jpeg',width:640,height:480,bytes:6});await flush();
 assert.equal(f.calls.filter(c=>c.route==='snapshot/result').length,1);
 for(let i=0;i<3;i++)f.controls.update({...f.command(),focusControl:null,focus:cameraFocus({phase:'ANSWER_READY'})});await flush();
 assert.equal(f.captures.length,1,'idle answer polls must not capture');
 }finally{f.controls.dispose();}
});
test('hidden document cancels capture and blocks replay while hidden',async()=>{
 const f=cameraControlsFixture(false,{state:{focus:cameraFocus()}});try{await f.ready();f.controls.update({...f.command(),focus:cameraFocus()});await flush();
 const before=f.stops;f.hide();assert.ok(f.stops>before);f.captures[0]({ok:true,base64:'aGlkZGVu',mimeType:'image/jpeg',width:1,height:1,bytes:6});await flush();
 f.controls.update({...f.command(),focus:cameraFocus()});await flush();assert.equal(f.captures.length,1);assert.equal(f.calls.filter(c=>c.route==='snapshot/result').length,0);
 }finally{f.controls.dispose();}
});
test('explicit camera intent overrides auto snapshot OFF for the following question',async()=>{
 const f=cameraControlsFixture(true,{state:{focus:cameraFocus()}});try{await f.ready();f.element('nf-snapshot-enabled').checked=false;f.failSave=true;await f.save();
 f.controls.update({...f.command('auto','new-camera-question'),focus:cameraFocus()});await flush();assert.equal(f.captures.length,1,'explicit camera session still admits follow-up after auto snapshot OFF');
 }finally{f.controls.dispose();}
});
test('same-activation Nova switch aborts in-flight upload and makes its callback stale',async()=>{
 const f=cameraControlsFixture(false,{holdUpload:true,state:{focus:cameraFocus()}});try{await f.ready();const state={...f.command(),focus:cameraFocus()};f.controls.update(state);await flush();
 f.captures[0]({ok:true,base64:'dXBsb2Fk',mimeType:'image/jpeg',width:1,height:1,bytes:6});await flush();const upload=f.calls.find(c=>c.route==='snapshot/result');assert.ok(upload);assert.equal(upload.options.isCurrent(),true);
 f.controls.update({...state,focusControl:null,focus:cameraFocus({cameraMode:false})});assert.equal(upload.options.signal.aborted,true);assert.equal(upload.options.isCurrent(),false);
 f.claimResolvers[0]({accepted:true});await flush();assert.equal(f.calls.filter(c=>c.route==='snapshot/result').length,1,'late success must not retry');
 }finally{f.controls.dispose();}
});
test('cameraAllowed OFF releases and blocks late result even when settings save fails',async()=>{
 const f=cameraControlsFixture(false,{state:{focus:cameraFocus()}});try{await f.ready();const state={...f.command(),focus:cameraFocus()};f.controls.update(state);await flush();
 const before=f.stops;f.element('nf-camera-allowed').checked=false;f.failSave=true;await f.save();assert.ok(f.stops>before);
 f.captures[0]({ok:true,base64:'bm90dXBsb2Fk',mimeType:'image/jpeg',width:1,height:1,bytes:9});await flush();f.controls.update(state);await flush();
 assert.equal(f.modeCalls.at(-1),false);assert.equal(f.captures.length,1);assert.equal(f.calls.filter(c=>c.route==='snapshot/result').length,0);
 }finally{f.controls.dispose();}
});
