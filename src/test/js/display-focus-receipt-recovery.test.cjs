const {test}=require('node:test'),assert=require('node:assert/strict'),path=require('node:path');
const {createProjection}=require(process.env.AWX_FOCUS_MODULE||path.resolve(__dirname,'../../../main/resources/static/assets/display/display-focus.js'));
const identity=['serverInstanceId','activationId','turnId','answerVersion','renderReceiptTicket'];
const base={active:true,phase:'ANSWER_READY',serverInstanceId:'fixture-server',activationId:'fixture-activation',turnId:'fixture-turn',stateVersion:1,answerVersion:1,draftText:'',questionText:'fixture question',answerText:'Useful answer.',answerComplete:true,idleRemainingMs:0,renderTarget:'fold',renderReceiptTicket:'a'.repeat(64)};
const settle=async()=>{await new Promise(setImmediate);await new Promise(setImmediate);};
function fixture(send,{grounded=true}={}){
 let id=0,time=0,version=1;const timers=new Map(),frames=new Map(),attempts=[],accepted=[];
 const doc={hidden:false,createElement(tag){const node={tagName:tag.toUpperCase(),style:{},attributes:[],children:[],textContent:'',get lastElementChild(){return this.children.at(-1);},appendChild(child){child.parent=this;this.children.push(child);},append(...nodes){nodes.forEach(n=>this.appendChild(n));},replaceChildren(...nodes){this.children=[];this.append(...nodes);},remove(){if(this.parent)this.parent.children=this.parent.children.filter(n=>n!==this);}};if(tag==='template')Object.defineProperty(node,'innerHTML',{set(){this.content={querySelectorAll:()=>[]};}});return node;}};
 const answer=doc.createElement('div');answer.ownerDocument=doc;
 let value={...base,...(grounded?{grounding:{originalText:base.answerText,model:'fixture-model',metadata:{searchEntryPoint:{renderedContent:'<div>fixture</div>'}}}}:{})};
 const host={setTimeout(fn,ms){timers.set(++id,{fn,at:time+ms});return id;},clearTimeout:key=>timers.delete(key)};
 const projection=createProjection({host,document:doc,target:'fold',answer,panel:{},receipt:async(name,detail)=>{attempts.push({name,detail:{...detail},at:time});await send(name,detail);accepted.push({name,detail:{...detail}});},requestFrame:fn=>{frames.set(++id,fn);return id;},cancelFrame:key=>frames.delete(key),fitsLine:()=>true});
 return {projection,doc,timers,attempts,accepted,get value(){return value;},async update(patch={},connected=true){value={...value,...patch,stateVersion:++version};projection.update(value,connected);await settle();},async advance(ms){const end=time+ms;while(time<end){time=Math.min(end,time+20);for(const [key,timer] of [...timers])if(timer.at<=time){timers.delete(key);timer.fn();}const paint=[...frames.values()];frames.clear();paint.forEach(fn=>fn(time));await settle();}},dispose(){projection.dispose();}};
}
function receiptGate(value){
 let first=false,complete=false;
 return {accept(name,detail){assert.ok(identity.every(key=>detail[key]===value[key]),'ACK must match every current output identity field');if(name==='first_visible')first=true;else if(name==='presentation_done'){assert.equal(first,true,'completion must follow an acknowledged first_visible');complete=true;}},next(){return complete?'next input admitted':null;}};
}

test('exhausted receipts recover after network return and only exact ordered ACK admits next input',async()=>{
 let online=false;const gate=receiptGate(base),f=fixture(async(name,detail)=>{if(!online)throw Error('fixture offline');gate.accept(name,detail);});
 try{await f.update();await f.update();assert.equal(f.attempts.filter(x=>x.name==='first_visible').length,2);assert.equal(gate.next(),null);online=true;await f.advance(1600);assert.deepEqual(f.accepted.map(x=>x.name),['first_visible','presentation_done']);assert.equal(gate.next(),'next input admitted');const count=f.attempts.length;await f.advance(20000);await f.update();assert.equal(f.attempts.length,count,'successful ACK is not repeated');}finally{f.dispose();}
});
test('an exhausted first_visible never allows presentation_done to overtake it',async()=>{
 const f=fixture(async()=>{throw Error('fixture offline');});try{await f.update();await f.update();assert.equal(f.attempts.filter(x=>x.name==='presentation_done').length,0);await f.advance(20000);assert.equal(f.attempts.filter(x=>x.name==='presentation_done').length,0);assert.ok(f.attempts.filter(x=>x.name==='first_visible').length>2,'bounded retries continue after the first budget');assert.ok(f.attempts.length<18,'no tight retry loop during a long outage');}finally{f.dispose();}
});
test('successful first_visible and exhausted completion retry without duplicate first ACK',async()=>{
 let online=false;const gate=receiptGate(base),f=fixture(async(name,detail)=>{if(name==='presentation_done'&&!online)throw Error('fixture offline');gate.accept(name,detail);});try{await f.update();await f.update();assert.equal(gate.next(),null);assert.equal(f.accepted.filter(x=>x.name==='first_visible').length,1);online=true;await f.advance(1600);assert.equal(gate.next(),'next input admitted');assert.deepEqual(f.accepted.map(x=>x.name),['first_visible','presentation_done']);}finally{f.dispose();}
});
test('disconnect and hidden page pause receipt retries until a fresh visible snapshot',async()=>{
 let online=false;const f=fixture(async()=>{if(!online)throw Error('fixture offline');});try{await f.update();await f.update();await f.update({},false);online=true;const count=f.attempts.length;await f.advance(12000);assert.equal(f.attempts.length,count);f.doc.hidden=true;f.projection.visibility();await f.update();await f.advance(12000);assert.equal(f.attempts.length,count);f.doc.hidden=false;f.projection.visibility();await f.advance(2000);assert.equal(f.attempts.length,count,'visibility alone cannot ACK an unconfirmed snapshot');await f.update();await f.advance(1600);assert.deepEqual(f.accepted.map(x=>x.name),['first_visible','presentation_done']);}finally{f.dispose();}
});
for(const action of ['dismiss','reset','dispose','inactive'])test(action+' cancels every outstanding receipt retry',async()=>{
 const f=fixture(async()=>{throw Error('fixture offline');});try{await f.update();await f.update();if(action==='inactive')await f.update({active:false,phase:'ARMED',answerText:''});else f.projection[action]();const count=f.attempts.length;await f.advance(30000);assert.equal(f.attempts.length,count);assert.equal(f.timers.size,0);}finally{f.dispose();}
});
test('a new server with otherwise identical IDs and ticket receives its own ordered ACKs',async()=>{
 let release;const waiting=new Promise(resolve=>release=resolve);let initial=true;const f=fixture(async()=>{if(initial)await waiting;});try{await f.update();initial=false;await f.update({serverInstanceId:'fixture-new-server'});release();await settle();await f.advance(1600);const current=f.accepted.filter(x=>x.detail.serverInstanceId==='fixture-new-server');assert.deepEqual(current.map(x=>x.name),['first_visible','presentation_done']);assert.equal(f.attempts.filter(x=>x.detail.serverInstanceId===base.serverInstanceId&&x.name==='presentation_done').length,0,'late old callback cannot complete the retired output');}finally{release();f.dispose();}
});
test('replaced turn, answer version and ticket retire old retries and late callbacks',async()=>{
 let release;const waiting=new Promise(resolve=>release=resolve);let initial=true;const f=fixture(async()=>{if(initial)await waiting;});try{await f.update();initial=false;await f.update({activationId:'fixture-new-activation',turnId:'fixture-new-turn',answerVersion:2,renderReceiptTicket:'b'.repeat(64)});release();await settle();await f.advance(1600);assert.deepEqual(f.accepted.filter(x=>x.detail.turnId==='fixture-new-turn').map(x=>x.name),['first_visible','presentation_done']);assert.equal(f.attempts.filter(x=>x.detail.turnId===base.turnId&&x.name==='presentation_done').length,0);}finally{release();f.dispose();}
});
test('elapsed time and rejected ACK never imply presentation completion',async()=>{
 const gate=receiptGate({...base,renderReceiptTicket:'b'.repeat(64)}),f=fixture(async(name,detail)=>gate.accept(name,detail));try{await f.update();await f.update();await f.advance(120000);assert.equal(gate.next(),null);assert.equal(f.accepted.length,0);assert.ok(f.attempts.length<42,'backoff caps the request rate');await f.update({renderReceiptTicket:'b'.repeat(64)});await f.advance(1600);assert.equal(gate.next(),'next input admitted');assert.deepEqual(f.accepted.map(x=>x.name),['first_visible','presentation_done']);}finally{f.dispose();}
});
test('normal sequential text completion recovers after a failed done receipt',async()=>{
 let online=false;const gate=receiptGate(base),f=fixture(async(name,detail)=>{if(name==='presentation_done'&&!online)throw Error('fixture offline');gate.accept(name,detail);},{grounded:false});try{await f.update();await f.advance(1800);await f.update();assert.equal(gate.next(),null);online=true;await f.advance(2400);assert.equal(gate.next(),'next input admitted');assert.deepEqual(f.accepted.map(x=>x.name),['first_visible','presentation_done']);}finally{f.dispose();}
});
