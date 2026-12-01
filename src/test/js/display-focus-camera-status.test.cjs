const {test}=require('node:test'),assert=require('node:assert/strict');
const {mount}=require('../../../main/resources/static/assets/display/display-focus-controls.js');
const flush=()=>new Promise(setImmediate);
// Synthetic camera fixture copied without changed assertions from display-focus-client.test.cjs.
function cameraControlsFixture(auto=false,opts={}){
 const elements=new Map(),calls=[],captures=[],captureOptions=[],claimResolvers=[];let stops=0,failSave=false;
 const node=tag=>{const n={tagName:String(tag).toUpperCase(),id:'',className:'',type:'',value:'',checked:false,disabled:false,hidden:false,textContent:'',children:[],dataset:{},style:{},scrollHeight:0,clientHeight:0,parentNode:null,append(...rows){for(const r of rows)r.parentNode=this;this.children.push(...rows);},appendChild(row){row.parentNode=this;this.children.push(row);return row;},replaceChildren(...rows){for(const r of rows)r.parentNode=this;this.children=[...rows];},removeAttribute(name){delete this[name];},setAttribute(name,v){this[name]=v;},addEventListener(){},removeEventListener(){},focus(){},remove(){const p=this.parentNode;if(p){const i=p.children.indexOf(this);if(i>=0)p.children.splice(i,1);}this.removed=true;},querySelector(sel){const id=String(sel).replace(/^#/,''),stack=[...this.children];while(stack.length){const c=stack.shift();if(c&&c.id===id)return c;stack.push(...(c.children||[]));}return null;}};Object.defineProperty(n,'lastElementChild',{get(){return this.children[this.children.length-1]||null}});n.ownerDocument={createElement:t=>node(t),defaultView:{}};return n;};
 const element=id=>{if(!elements.has(id)){const n=node('div');n.type='number';n.hidden=true;elements.set(id,n);}return elements.get(id);};
 let settings={enabled:true,wakeWord:'노바',cameraWakeWord:'데빈',utteranceQuietMs:1200,followupIdleMs:20000,wakeListenTimeoutMs:8000,answerLengthChars:400,presentation:{},snapshot:{enabled:auto,source:'FOLD_REAR',cameraAllowed:true}};
 const snapshotApi={createSnapshotter:()=>({captureOnce:options=>new Promise((resolve,reject)=>{captureOptions.push(options);resolve.reject=reject;captures.push(resolve);}),stop(){stops++;}})};
 if(opts.profile)snapshotApi.resolveCameraProfile=()=>opts.profile;
 const host={NovaFocus:opts.focusModule||{createProjection:()=>({update(){},visibility(){},isActive:()=>false,dispose(){}}),receiptSender:()=>()=>{}},DisplaySnapshot:snapshotApi};
 Object.assign(host,opts.hostExtra||{});
 const controls=mount({host,document:{getElementById:element,createElement:tag=>node(tag),body:node('body'),hidden:false,addEventListener(){},removeEventListener(){}},client:opts.client||{focusRequest:async(route,body)=>{calls.push({route,body});if(route==='snapshot/claim'){if(opts.holdClaim)return new Promise(resolve=>claimResolvers.push(resolve));return opts.claimReply===undefined?{claimed:true,granted:true}:opts.claimReply;}if(route==='settings'){if(failSave)throw Error('synthetic_settings_failed');settings={...settings,...body.settings};}return {settingsVersion:1,settings};}}});
 const state={assistId:'camera-fixture',epoch:1,ready:true,connection:'READY',focusProducer:true,...(opts.state||{})};
 const command=(trigger='camera_wake',id='capture-a',extra={})=>({...state,focusControl:{kind:'snapshot',trigger,source:'FOLD_REAR',requestId:'request-'+id,captureId:id,expiresInMs:12000,claimed:false,...extra}});
 return {controls,element,calls,captures,captureOptions,claimResolvers,command,get stops(){return stops;},set failSave(value){failSave=value;},async ready(){controls.update(state);await flush();},save:()=>element('nova-settings-form').onsubmit({preventDefault(){}})};
}


const focus=(extra={})=>({active:true,serverInstanceId:'server-a',activationId:'activation-a',turnId:'prior-turn',answerVersion:4,phase:'SNAPSHOT',...extra});
const frame=(f,extra={})=>({...f.command(),focusControl:null,focus:focus(extra)});
async function failCamera(extra={}){
 const f=cameraControlsFixture(false,{state:{focus:focus(extra)}});await f.ready();
 f.controls.update(f.command());await flush();assert.equal(f.captures.length,1);
 f.captures[0]({ok:false,error:'permission_denied'});await flush();
 assert.ok(f.element('nova-snapshot-status').textContent.includes('다시 촬영'));
 assert.equal(f.calls.filter(c=>c.route==='snapshot/result').length,1);
 assert.equal(f.calls.find(c=>c.route==='snapshot/result').body.error,'permission_denied');return f;
}
test('photo failure stays with its first fallback turn, including answer progress',async()=>{
 const f=await failCamera();try{
  for(const change of [{turnId:'photo-turn',phase:'THINKING'}, {turnId:'photo-turn',answerVersion:5,phase:'THINKING',answerComplete:false}, {turnId:'photo-turn',answerVersion:5,phase:'ANSWER_READY',answerComplete:true}]){
   f.controls.update(frame(f,change));assert.ok(f.element('nova-snapshot-status').textContent.includes('다시 촬영'));
  }assert.equal(f.captures.length,1);
 }finally{f.controls.dispose();}
});
test('next ordinary turn clears photo failure without another capture',async()=>{
 const f=await failCamera();try{
  f.controls.update(frame(f,{turnId:'photo-turn',answerVersion:5,phase:'ANSWER_READY',answerComplete:true}));
  f.controls.update(frame(f,{turnId:'ordinary-turn',answerVersion:5,phase:'THINKING'}));
  assert.equal(f.element('nova-snapshot-status').textContent,'');assert.equal(f.captures.length,1);
  assert.equal(f.calls.filter(c=>c.route==='snapshot/result').length,1);
 }finally{f.controls.dispose();}
});
test('same question text in a new turn also clears the old failure',async()=>{
 const f=await failCamera();try{
  f.controls.update(frame(f,{turnId:'photo-turn',answerVersion:5,questionText:'same question'}));
  f.controls.update(frame(f,{turnId:'ordinary-turn',answerVersion:5,questionText:'same question'}));
  assert.equal(f.element('nova-snapshot-status').textContent,'');
 }finally{f.controls.dispose();}
});
test('skipping the photo answer poll still clears at the following answer version',async()=>{
 const f=await failCamera();try{
  f.controls.update(frame(f,{turnId:'ordinary-turn',answerVersion:6,phase:'ANSWER_READY',answerComplete:true}));
  assert.equal(f.element('nova-snapshot-status').textContent,'');assert.equal(f.captures.length,1);
 }finally{f.controls.dispose();}
});
test('retained previous answer does not clear the new photo failure',async()=>{
 const f=await failCamera();try{
  f.controls.update(frame(f,{turnId:'prior-turn',answerVersion:4,phase:'SNAPSHOT'}));
  assert.ok(f.element('nova-snapshot-status').textContent.includes('다시 촬영'));
  f.controls.update(frame(f,{turnId:'photo-turn',answerVersion:5,phase:'ANSWER_READY'}));
  assert.ok(f.element('nova-snapshot-status').textContent.includes('다시 촬영'));
 }finally{f.controls.dispose();}
});
test('close removes the camera failure status',async()=>{
 const f=await failCamera();try{await f.controls.close();assert.equal(f.element('nova-snapshot-status').textContent,'');}finally{f.controls.dispose();}
});
test('producer loss and epoch replacement remove camera failure status',async()=>{
 for(const change of [{ready:false,focusProducer:false,connection:'RECONNECTING'}, {epoch:2}]){
  const f=await failCamera();try{f.controls.update({...frame(f),...change});assert.equal(f.element('nova-snapshot-status').textContent,'');}finally{f.controls.dispose();}
 }
});
test('activation replacement removes camera failure without touching next answer',async()=>{
 const f=await failCamera();try{
  f.controls.update(frame(f,{activationId:'activation-b',turnId:'new-turn',answerVersion:1,answerText:'new answer'}));
  assert.equal(f.element('nova-snapshot-status').textContent,'');assert.equal(f.captures.length,1);
 }finally{f.controls.dispose();}
});
test('new capture status supersedes the failure and successful completion clears it',async()=>{
 const f=await failCamera();try{
  f.controls.update({...f.command('camera_wake','capture-b'),focus:focus({turnId:'photo-turn',answerVersion:5})});await flush();
  assert.equal(f.captures.length,2);assert.equal(f.element('nova-snapshot-status').textContent.includes('다시 촬영'),false);
  f.captures[1]({ok:true,base64:'QUJD',mimeType:'image/jpeg'});await flush();assert.equal(f.element('nova-snapshot-status').textContent,'');
 }finally{f.controls.dispose();}
});
test('review: failed fallback model then ordinary answer clears failed photo status',async()=>{
 const f=await failCamera();try{
  f.controls.update(frame(f,{turnId:'prior-turn',answerVersion:4,phase:'WAITING',reason:'backend_timeout'}));
  f.controls.update(frame(f,{turnId:'ordinary-turn',answerVersion:5,phase:'ANSWER_READY',answerComplete:true}));
  assert.equal(f.element('nova-snapshot-status').textContent,'');
 }finally{f.controls.dispose();}
});
test('review: old capture failure after same-epoch activation replacement stays invisible',async()=>{
 const f=cameraControlsFixture(false,{state:{focus:focus()}});await f.ready();try{
  f.controls.update(f.command());await flush();assert.equal(f.captures.length,1);
  f.controls.update(frame(f,{activationId:'activation-b',turnId:'new-turn',answerVersion:1,phase:'LISTENING'}));
  const before=f.element('nova-snapshot-status').textContent;
  f.captures[0]({ok:false,error:'permission_denied'});await flush();
  assert.equal(f.element('nova-snapshot-status').textContent,before);
 }finally{f.controls.dispose();}
});
test('requestId clears at the next request even when fallback failure poll was skipped',async()=>{
 const f=await failCamera({requestId:'request-capture-a'});try{
  f.controls.update(frame(f,{requestId:'ordinary-next',turnId:'ordinary-turn',answerVersion:5,phase:'ANSWER_READY',answerComplete:true}));
  assert.equal(f.element('nova-snapshot-status').textContent,'');assert.equal(f.captures.length,1);
 }finally{f.controls.dispose();}
});
test('requestId keeps the failure with its fallback while retained question changes',async()=>{
 const f=await failCamera({requestId:'request-capture-a'});try{
  f.controls.update(frame(f,{requestId:'request-capture-a',turnId:'photo-turn',answerVersion:5,phase:'ANSWER_READY',answerComplete:true}));
  assert.ok(f.element('nova-snapshot-status').textContent.includes('다시 촬영'));
  f.controls.update(frame(f,{requestId:'ordinary-next',turnId:'photo-turn',answerVersion:5,phase:'THINKING',answerText:'retained photo fallback'}));
  assert.equal(f.element('nova-snapshot-status').textContent,'');
 }finally{f.controls.dispose();}
});
