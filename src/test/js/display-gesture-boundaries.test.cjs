const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const root=process.cwd(),proposal=process.env.GESTURE_PROPOSAL==='1';
const staged=p=>proposal&&fs.existsSync(path.join(process.env.GESTURE_STAGE_ROOT||path.join(__dirname,'proposal'),p))?path.join(process.env.GESTURE_STAGE_ROOT||path.join(__dirname,'proposal'),p):path.join(root,p);
const flush=()=>new Promise(setImmediate);
function lens(){
 let text=fs.readFileSync('src/test/js/display-luna-teleprompter.test.cjs','utf8').split("test('OFF:")[0];
 text=text.replace("getElementById:n=>nodes[n]||null","removeEventListener(name,fn){events[name]=(events[name]||[]).filter(x=>x!==fn);},getElementById:n=>nodes[n]||null");
 text=text.replaceAll("fs.readFileSync('main/resources/static/assets/display/'+path,'utf8')","fs.readFileSync(staged('main/resources/static/assets/display/'+path),'utf8')");
 const p=new Function('require','staged','__dirname','__filename',text+';return lensPage();')(require,staged,__dirname,__filename);
 p.host.removeEventListener=(name,fn)=>{p.events[name]=(p.events[name]||[]).filter(x=>x!==fn);};
 p.event=async(event)=>{let prevented=false;for(const fn of [...(p.events.keydown||[])])fn({preventDefault(){prevented=true;},...event});await flush();return prevented;};
 p.click=async b=>{const e={target:b,detail:0,preventDefault(){}};b?.onclick?.(e);for(const fn of [...(p.events.click||[])])fn(e);await flush();};
 return p;
}
const view=(enabled,luna=null)=>({schemaVersion:1,active:false,phase:'ARMED',serverInstanceId:'boot',activationId:'a',turnId:'t',stateVersion:1,answerVersion:0,draftText:'',questionText:'',answerText:'',idleRemainingMs:0,renderTarget:'lens',gesture:{pick:null,seq:0,enabled},luna});
const script={active:true,scriptIndex:0,scriptCount:2,version:1,title:'fixture',text:'ABCD '.repeat(80),titles:['one','two']};
async function start(p,on=true,luna=null){p.set({conversation:'',hint:'',focus:view(on,luna)});await p.poll();}
test('ON picker -> OFF readback closes picker; old selection sends zero actions',async()=>{
 const p=lens();await start(p);await p.key('Enter');assert.equal(p.nodes['gesture-pick'].hidden,false);
 await start(p,false);assert.equal(p.nodes['gesture-pick'].hidden,true);await p.key('Enter');assert.equal(p.gestureCalls().length,0);
 await start(p,true);await p.key('Enter');assert.equal(p.nodes['gesture-pick'].hidden,false);
});
test('OFF active teleprompter never scrolls or selects a script',async()=>{
 const p=lens();await start(p,false,script);const first=p.nodes['luna-body'].textContent;
 for(const key of ['ArrowLeft','ArrowRight','ArrowDown','ArrowUp','Enter'])await p.key(key);
 assert.equal(p.nodes['luna-body'].textContent,first);assert.equal(p.nodes['luna-scripts'].hidden,true);assert.equal(p.gestureCalls().length,0);
});
test('teleprompter list -> OFF closes list and rejects stale selection',async()=>{
 const p=lens();await start(p,true,script);await p.key('Enter');await p.key('ArrowRight');assert.equal(p.nodes['luna-scripts'].hidden,false);
 await start(p,false,script);assert.equal(p.nodes['luna-scripts'].hidden,true);await p.key('Enter');assert.equal(p.gestureCalls().length,0);
});
for(const [name,event] of Object.entries({repeat:{repeat:true},input:{target:{tagName:'INPUT'}},select:{target:{tagName:'SELECT'}},textarea:{target:{tagName:'TEXTAREA'}},editable:{target:{isContentEditable:true}},ime:{isComposing:true},ime229:{keyCode:229},consumed:{defaultPrevented:true},control:{ctrlKey:true},alt:{altKey:true},meta:{metaKey:true},modal:{target:{closest:()=>({})}}})){
 test(name+' Enter is not interpreted as a gesture',async()=>{const p=lens();await start(p);await p.event({key:'Enter',...event});assert.equal(p.nodes['gesture-pick'].hidden,true);assert.equal(p.gestureCalls().length,0);});
}
test('repeat cannot confirm a selection; a fresh Enter confirms once',async()=>{
 const p=lens();await start(p);await p.key('Enter');await p.event({key:'Enter',repeat:true});assert.equal(p.gestureCalls().length,0);
 await p.key('Enter');assert.equal(p.gestureCalls().length,1);
});
test('focused picker button supports click; Enter plus generated click executes once',async()=>{
 for(const enter of [false,true]){const p=lens();await start(p);await p.key('Enter');const button=p.nodes['gesture-pick'].children[1];
  if(enter){await p.key('ArrowRight');await p.key('Enter');}
  await p.click(button);assert.equal(p.gestureCalls().length,1);assert.equal(p.gestureCalls()[0].body.pick,'devin');}
});
test('teleprompter script button click selects exactly once',async()=>{
 const p=lens();await start(p,true,script);await p.key('Enter');const b=p.nodes['luna-scripts'].children[1];await p.click(b);await p.click(b);
 assert.equal(p.gestureCalls().length,1);assert.equal(p.gestureCalls()[0].body.pick,'luna-script-1');
});
test('Escape closes selection without an action',async()=>{const p=lens();await start(p);await p.key('Enter');await p.key('Escape');assert.equal(p.nodes['gesture-pick'].hidden,true);assert.equal(p.gestureCalls().length,0);});
test('dispose removes the old key listener and closes both selection menus',async()=>{
 const p=lens();await start(p);await p.key('Enter');p.host.DisplayReceiver.current.dispose();await p.key('Enter');
 assert.equal(p.nodes['gesture-pick'].hidden,true);assert.equal(p.gestureCalls().length,0);assert.equal((p.events.keydown||[]).length,0);
});
function fold(enabled=true){
 let text=fs.readFileSync('src/test/js/display-focus-client.test.cjs','utf8').split("test('camera wake")[0];
 text=text.replaceAll("require('../../../main/resources/static/assets/display/display-conversate.js')","require(staged('main/resources/static/assets/display/display-conversate.js'))").replaceAll("require('../../../main/resources/static/assets/display/display-focus-controls.js')","require(staged('main/resources/static/assets/display/display-focus-controls.js'))");
 text=text.replace("let settings={enabled:true,","let settings={gestureTriggerEnabled:"+enabled+",enabled:true,");
 return new Function('require','staged','__dirname','__filename',text+';return cameraControlsFixture();')(require,staged,__dirname,__filename);
}
for(const pick of ['nova','devin','close'])test('Fold drops disabled queued '+pick+' and does not replay it after ON',async()=>{
 const f=fold();try{await f.ready();const s={assistId:'camera-fixture',epoch:1,ready:true,connection:'READY',focusProducer:true,focus:{active:pick==='close',gesture:{enabled:false,pick,seq:7}}};
  f.controls.update(s);await flush();assert.equal(f.calls.filter(c=>['open','close'].includes(c.route)).length,0);
  f.controls.update({...s,focus:{...s.focus,gesture:{enabled:true,pick,seq:7}}});await flush();assert.equal(f.calls.filter(c=>['open','close'].includes(c.route)).length,0);
 }finally{f.controls.dispose();}
});
test('Fold allows manual open when gesture switch is OFF',async()=>{const f=fold();try{await f.ready();await f.element('nova-open').onclick();assert.equal(f.calls.filter(c=>c.route==='open').length,1);}finally{f.controls.dispose();}});
for(const pick of ['nova','close'])test('OFF saves invalidate a late gesture '+pick+' response; reconnect preserves OFF',async()=>{
 const {createClient}=require(staged('main/resources/static/assets/display/display-conversate.js'));
 const {mount}=require(staged('main/resources/static/assets/display/display-focus-controls.js'));
 const elements=new Map(),timers=new Map();let id=0,controls,release,signal;
 const element=n=>{if(!elements.has(n))elements.set(n,{value:'',checked:false,disabled:false,hidden:true,type:'number',textContent:'',append(){},replaceChildren(){},removeAttribute(){}});return elements.get(n);};
 let settings={enabled:true,wakeWord:'nova',cameraWakeWord:'photo',gestureTriggerEnabled:true,answerLengthChars:400,presentation:{},snapshot:{enabled:false,source:'FOLD_REAR',cameraAllowed:true}};
 const idle={...view(true),active:pick==='close'},base={assistId:'12345678-1234-4234-8234-123456789abc',epoch:1,ready:true,version:1,caption:null,card:null,captionTtlMs:0,cardTtlMs:0,audioAvailable:false,audioState:'READY',hintsEnabled:false,role:'STANDALONE',focusProducer:true,focus:idle};
 const client=createClient({transcription:true,standalone:true,setTimer(fn,ms){timers.set(++id,{fn,ms});return id;},clearTimer:n=>timers.delete(n),onChange:s=>controls?.update(s),async fetchImpl(url,opts){
  const body=JSON.parse(opts.body);if(url.endsWith('/focus/'+(pick==='close'?'close':'open'))){assert.equal(body.requestId,'gesture-1');signal=opts.signal;return new Promise(resolve=>{release=()=>resolve({ok:true,json:async()=>({...idle,active:pick!=='close',phase:pick==='close'?'ARMED':'LISTENING',activationId:'late',stateVersion:2})});});}
  if(url.endsWith('/focus/settings/read'))return{ok:true,json:async()=>({settingsVersion:1,settings})};
  if(url.endsWith('/focus/settings')){settings={...settings,...body.settings};return{ok:true,json:async()=>({settingsVersion:2,settings})};}
  return{ok:true,json:async()=>({...base,focus:{...idle,gesture:{enabled:settings.gestureTriggerEnabled,pick:null,seq:1}}})};
 }});
 controls=mount({host:{AbortController,NovaFocus:{createProjection:()=>({update(){},visibility(){},isActive:()=>false,dispose(){}}),receiptSender:()=>()=>{}}},document:{getElementById:element,createElement:()=>({append(){}}),addEventListener(){},removeEventListener(){}},client});
 try{client.start();await flush();await flush();controls.update({...client.state,focus:{...idle,gesture:{enabled:true,pick,seq:1}}});await flush();assert.equal(typeof release,'function');
  element('nf-gesture-trigger').checked=false;await element('nova-settings-form').onsubmit({preventDefault(){}});assert.equal(settings.gestureTriggerEnabled,false,element('nf-status').textContent);assert.equal(signal.aborted,true);
  release();await flush();assert.equal(client.state.focus.active,pick==='close');await client.reconnect();await flush();assert.equal(settings.gestureTriggerEnabled,false);assert.equal(element('nf-gesture-trigger').checked,false);
 }finally{controls.dispose();client.dispose();}
});
test('stored OFF readback rejects a stale enabled Nova pick',async()=>{
 const f=fold(false);try{await f.ready();assert.equal(f.element('nf-gesture-trigger').checked,false);
  f.controls.update({assistId:'camera-fixture',epoch:1,ready:true,connection:'READY',focusProducer:true,focus:{active:false,gesture:{enabled:true,pick:'nova',seq:1}}});await flush();assert.equal(f.calls.filter(c=>c.route==='open').length,0);
 }finally{f.controls.dispose();}
});
test('late ON save never clears newer local OFF intent',async()=>{
 const {mount}=require(staged('main/resources/static/assets/display/display-focus-controls.js'));
 const elements=new Map(),calls=[];let release;
 const element=n=>{if(!elements.has(n))elements.set(n,{value:'',checked:false,disabled:false,hidden:true,type:'number',textContent:'',append(){},replaceChildren(){},removeAttribute(){}});return elements.get(n);};
 const settings={enabled:true,wakeWord:'nova',cameraWakeWord:'photo',gestureTriggerEnabled:true,answerLengthChars:400,presentation:{},snapshot:{enabled:false,source:'FOLD_REAR',cameraAllowed:true}};
 const controls=mount({host:{NovaFocus:{createProjection:()=>({update(){},isActive:()=>false,dispose(){}}),receiptSender:()=>()=>{}}},document:{getElementById:element,createElement:()=>({append(){}}),addEventListener(){},removeEventListener(){}},client:{focusRequest(route){calls.push(route);if(route==='settings')return new Promise(r=>release=()=>r({settingsVersion:2,settings}));return Promise.resolve({settingsVersion:1,settings});}}});
 const state={assistId:'scope',epoch:1,ready:true,connection:'READY',focusProducer:true};
 try{controls.update(state);await flush();const saving=element('nova-settings-form').onsubmit({preventDefault(){}});assert.equal(typeof release,'function');element('nf-gesture-trigger').checked=false;element('nova-settings-form').oninput();release();await saving;
  assert.equal(element('nf-gesture-trigger').checked,false);controls.update({...state,focus:{active:false,gesture:{enabled:true,pick:'nova',seq:1}}});await flush();assert.equal(calls.filter(c=>c==='open').length,0);
 }finally{controls.dispose();}
});
test('card receiver closes teleprompter selection immediately on OFF poll',async()=>{
 let text=fs.readFileSync('src/test/js/display-luna-teleprompter.test.cjs','utf8').split("test('OFF:")[0];
 text=text.replaceAll("fs.readFileSync('main/resources/static/assets/display/'+path,'utf8')","fs.readFileSync(staged('main/resources/static/assets/display/'+path),'utf8')");
 const p=new Function('require','staged','__dirname','__filename',text+';return cardPage();')(require,staged,__dirname,__filename);
 const packet=on=>({serverId:'s1',eventId:on?1:2,generation:1,sentAt:1,enabled:true,producerConnected:true,caption:null,hint:null,focus:view(on,script)});
 p.set(packet(true));await p.poll();await p.key('Enter');assert.equal(p.nodes['luna-scripts'].hidden,false);
 p.set(packet(false));await p.poll();assert.equal(p.nodes['luna-scripts'].hidden,true);
});
