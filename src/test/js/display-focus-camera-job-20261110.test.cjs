// md40 L16-r2 — startSnapshotJob/cancelCaptureJobs/updateSnapshotNotice lifecycle:
// a cancelled capture must clear its notice and never post a late result,
// consecutive captures serialize on one camera, and error codes map to public copy.
const {test}=require('node:test'),assert=require('node:assert/strict');
const {mount}=require('../../../main/resources/static/assets/display/display-focus-controls.js');
const flush=()=>new Promise(setImmediate);
// Synthetic camera fixture copied without changed assertions from display-focus-camera-status.test.cjs
// (document handle added so the watch camera status line is observable).
function cameraControlsFixture(auto=false,opts={}){
 const elements=new Map(),calls=[],captures=[],captureOptions=[],claimResolvers=[];let stops=0,failSave=false;
 const node=tag=>{const n={tagName:String(tag).toUpperCase(),id:'',className:'',type:'',value:'',checked:false,disabled:false,hidden:false,textContent:'',children:[],dataset:{},style:{},scrollHeight:0,clientHeight:0,parentNode:null,append(...rows){for(const r of rows)r.parentNode=this;this.children.push(...rows);},appendChild(row){row.parentNode=this;this.children.push(row);return row;},replaceChildren(...rows){for(const r of rows)r.parentNode=this;this.children=[...rows];},removeAttribute(name){delete this[name];},setAttribute(name,v){this[name]=v;},addEventListener(){},removeEventListener(){},focus(){},remove(){const p=this.parentNode;if(p){const i=p.children.indexOf(this);if(i>=0)p.children.splice(i,1);}this.removed=true;},querySelector(sel){const id=String(sel).replace(/^#/,''),stack=[...this.children];while(stack.length){const c=stack.shift();if(c&&c.id===id)return c;stack.push(...(c.children||[]));}return null;}};Object.defineProperty(n,'lastElementChild',{get(){return this.children[this.children.length-1]||null}});n.ownerDocument={createElement:t=>node(t),defaultView:{}};return n;};
 const element=id=>{if(!elements.has(id)){const n=node('div');n.type='number';n.hidden=true;elements.set(id,n);}return elements.get(id);};
 let settings={enabled:true,wakeWord:'노바',cameraWakeWord:'데빈',utteranceQuietMs:1200,followupIdleMs:20000,wakeListenTimeoutMs:8000,answerLengthChars:400,presentation:{},snapshot:{enabled:auto,source:'FOLD_REAR',cameraAllowed:true}};
 const snapshotApi={createSnapshotter:()=>({captureOnce:options=>new Promise((resolve,reject)=>{captureOptions.push(options);resolve.reject=reject;captures.push(resolve);}),stop(){stops++;}})};
 if(opts.profile)snapshotApi.resolveCameraProfile=()=>opts.profile;
 const host={NovaFocus:opts.focusModule||{createProjection:()=>({update(){},visibility(){},isActive:()=>false,dispose(){}}),receiptSender:()=>()=>{}},DisplaySnapshot:snapshotApi};
 Object.assign(host,opts.hostExtra||{});
 const document={getElementById:element,createElement:tag=>node(tag),body:node('body'),hidden:false,addEventListener(){},removeEventListener(){}};
 const controls=mount({host,document,client:opts.client||{focusRequest:async(route,body)=>{calls.push({route,body});if(route==='snapshot/claim'){if(opts.holdClaim)return new Promise(resolve=>claimResolvers.push(resolve));return opts.claimReply===undefined?{claimed:true,granted:true}:opts.claimReply;}if(route==='settings'){if(failSave)throw Error('synthetic_settings_failed');settings={...settings,...body.settings};}return {settingsVersion:1,settings};}}});
 const state={assistId:'camera-fixture',epoch:1,ready:true,connection:'READY',focusProducer:true,...(opts.state||{})};
 const command=(trigger='camera_wake',id='capture-a',extra={})=>({...state,focusControl:{kind:'snapshot',trigger,source:'FOLD_REAR',requestId:'request-'+id,captureId:id,expiresInMs:12000,claimed:false,...extra}});
 return {controls,document,element,calls,captures,captureOptions,claimResolvers,command,get stops(){return stops;},set failSave(value){failSave=value;},async ready(){controls.update(state);await flush();},save:()=>element('nova-settings-form').onsubmit({preventDefault(){}})};
}
const focus=(extra={})=>({active:true,serverInstanceId:'server-a',activationId:'activation-a',turnId:'prior-turn',answerVersion:4,phase:'SNAPSHOT',...extra});
const statusOf=f=>f.element('nova-snapshot-status').textContent;
const resultsOf=f=>f.calls.filter(c=>c.route==='snapshot/result');
const novaSwitch=f=>({...f.command(),focusControl:null,focus:focus({cameraMode:false})});

test('cancel during capture clears the progress notice and fences the late frame',async()=>{
 const f=cameraControlsFixture(false,{state:{focus:focus()}});await f.ready();
 try{
  f.controls.update(f.command());await flush();assert.equal(f.captures.length,1);
  assert.notEqual(statusOf(f),'','preparing notice visible while capture is in flight');
  f.controls.update(novaSwitch(f));await flush();
  assert.equal(statusOf(f),'','cancel must clear the capture notice');
  f.captures[0]({ok:true,base64:'bGF0ZS1waG90bw==',mimeType:'image/jpeg'});await flush();
  assert.equal(resultsOf(f).length,0,'cancelled job posts no result');
  assert.equal(statusOf(f),'','late frame must not redraw the notice');
 }finally{f.controls.dispose();}
});

test('cancel while the claim is held starts no capture and leaves no notice',async()=>{
 const f=cameraControlsFixture(false,{state:{focus:focus()},holdClaim:true});await f.ready();
 try{
  f.controls.update(f.command());await flush();
  assert.equal(f.claimResolvers.length,1);assert.equal(f.captures.length,0);
  assert.notEqual(statusOf(f),'','preparing notice shown while claim is held');
  f.controls.update(novaSwitch(f));await flush();
  assert.equal(statusOf(f),'','cancel clears the claim notice');
  f.claimResolvers[0]({claimed:true,granted:true});await flush();
  assert.equal(f.captures.length,0,'cancelled claim never reaches captureOnce');
  assert.equal(resultsOf(f).length,0);
 }finally{f.controls.dispose();}
});

test('a cancelled capture never posts and the next capture owns the notice',async()=>{
 const f=cameraControlsFixture(false,{state:{focus:focus()}});await f.ready();
 try{
  f.controls.update(f.command('camera_wake','cap-a'));await flush();assert.equal(f.captures.length,1);
  f.controls.update(novaSwitch(f));await flush();
  assert.equal(statusOf(f),'','cancel clears the progress notice');
  f.controls.update({...f.command('camera_wake','cap-b'),focus:focus()});await flush();
  assert.equal(f.captures.length,2,'a later command starts a fresh capture after cancel');
  f.captures[0]({ok:true,base64:'b2xkLXBob3Rv',mimeType:'image/jpeg'});await flush();
  assert.equal(resultsOf(f).length,0,'late frame from the cancelled job is dropped');
  f.captures[1]({ok:true,base64:'bmV3LXBob3Rv',mimeType:'image/jpeg'});await flush();
  assert.equal(resultsOf(f).length,1);
  assert.equal(resultsOf(f)[0].body.imageBase64,'bmV3LXBob3Rv');
  assert.equal(resultsOf(f)[0].body.captureId,'cap-b');
  assert.equal(statusOf(f),'','successful upload clears the send notice');
 }finally{f.controls.dispose();}
});

test('a second capture command waits while a capture job is in flight',async()=>{
 const f=cameraControlsFixture(false,{state:{focus:focus()}});await f.ready();
 try{
  f.controls.update(f.command('camera_wake','cap-a'));await flush();assert.equal(f.captures.length,1);
  f.controls.update(f.command('camera_wake','cap-b'));await flush();
  assert.equal(f.captures.length,1,'no second captureOnce while a job is in flight');
  f.captures[0]({ok:true,base64:'Zmlyc3QtcGhvdG8=',mimeType:'image/jpeg'});await flush();
  f.controls.update(f.command('camera_wake','cap-b'));await flush();
  assert.equal(f.captures.length,2,'the deferred command starts once the camera is free');
  f.captures[1]({ok:true,base64:'c2Vjb25kLXBob3Rv',mimeType:'image/jpeg'});await flush();
  assert.deepEqual(resultsOf(f).map(c=>c.body.imageBase64),['Zmlyc3QtcGhvdG8=','c2Vjb25kLXBob3Rv'],'captures upload in command order');
 }finally{f.controls.dispose();}
});

test('watch camera mode clears its shot line when the job finishes',async()=>{
 const f=cameraControlsFixture(false,{profile:'single-any',state:{focus:focus()}});await f.ready();
 try{
  const shot=f.document.body.querySelector('#awx-watch-shot');
  f.controls.update(f.command());await flush();assert.equal(f.captures.length,1);
  assert.notEqual(shot.textContent,'','watch shot line shows capture progress');
  f.captures[0]({ok:true,base64:'d2F0Y2gtc2hvdA==',mimeType:'image/jpeg'});await flush();
  assert.equal(shot.textContent,'','watch shot line clears on completion');
  assert.equal(statusOf(f),'');
 }finally{f.controls.dispose();}
});

test('snapshot error codes map to public copy and result errors',async()=>{
 const cases=[
  ['NotAllowedError: the user denied permission','permission_denied','권한'],
  ['NotFoundError: no camera','camera_unavailable','카메라를 사용할 수 없습니다'],
  ['camera_request_timeout','camera_request_timeout','카메라 요청에 응답이 없습니다'],
  ['!!!','snapshot_failed','사진을 확보하지 못했습니다'],
 ];
 const f=cameraControlsFixture(false,{state:{focus:focus()}});await f.ready();
 try{
  for(const [i,[raw,code,frag]] of cases.entries()){
   f.controls.update(f.command('camera_wake','cap-err-'+i));await flush();assert.equal(f.captures.length,i+1);
   f.captures[i]({ok:false,error:raw});await flush();
   assert.ok(statusOf(f).includes(frag),code+' maps to public copy');
   const results=resultsOf(f);
   assert.equal(results.at(-1).body.error,code);assert.equal(results.at(-1).body.captureId,'cap-err-'+i);
  }
 }finally{f.controls.dispose();}
});
