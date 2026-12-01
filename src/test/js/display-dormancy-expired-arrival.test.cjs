"use strict";
const {test}=require("node:test");
const assert=require("node:assert/strict");
const {createLensReceiver}=require("../../../main/resources/static/assets/display/meta/receiver.js");
const flush=()=>new Promise(setImmediate);
for(const field of ["conversation","hint"])test("fresh post-resume "+field+" expiring in transit must never be published",async t=>{
 let now=1000,id=0,assertions=0;
 const requests=[],timers=new Map(),published=[];
 const check=(value,expected,label)=>{assertions++;assert.deepEqual(value,expected,label);};
 const receiver=createLensReceiver({token:"a".repeat(64),host:{AbortController},now:()=>now,
  setTimer:(fn,ms)=>{const key=++id;timers.set(key,{fn,ms});return key;},clearTimer:key=>timers.delete(key),
  fetchImpl:(url,options)=>new Promise((resolve,reject)=>requests.push({url,options,resolve,reject})),
  onChange:state=>published.push({connection:state.connection,conversation:state.conversation,hint:state.hint})});
 try{
  receiver.start();check(requests.length,1,"initial read");receiver.pause();check(requests[0].options.signal.aborted,true,"old read retired");
  now+=20*60*1000;receiver.start();check(requests.length,2,"fresh generation resumes synchronously");
  await flush();
  const expiresAt=now+100,payload={conversation:"",hint:"",[field]:"synthetic expired "+field,[field+"ExpiresAt"]:expiresAt};
  if(field==="hint")payload.hintId="synthetic-fresh-in-transit";
  now+=200;requests[1].resolve({ok:true,status:200,json:async()=>payload});await flush();
  check(receiver.state.connection,"CONNECTED","current response reached apply");
  check(requests.length,2,"no extra read or generation");
  check(requests[1].url,"/api/assist/display/lens/text","fake READ route only");
  check(published.some(x=>x[field]===payload[field]),false,"expired current-generation "+field+" leaked through onChange before expiry timer");
  check(receiver.state[field],"","expired field must not occupy current public state");
 }finally{
  t.diagnostic("DORMANCY_RED "+JSON.stringify({field,assertions,requests:requests.length,expiredPublished:published.some(x=>x[field]!==""),realHttp:0,modelCalls:0}));
  receiver.dispose();await flush();
 }
});


// Adjacent controls for the same expiry contract; all READs and clocks are synthetic.
function expiryProbe(){
 let now=1000,id=0;
 const requests=[],timers=new Map(),published=[],events=[];
 const receiver=createLensReceiver({token:"a".repeat(64),host:{AbortController},now:()=>now,
  setTimer:(fn,ms)=>{const key=++id;timers.set(key,{fn,ms});return key;},clearTimer:key=>timers.delete(key),
  fetchImpl:(url,options)=>new Promise(resolve=>requests.push({url,options,resolve})),
  diagnostic:event=>events.push(event),
  onChange:state=>published.push({connection:state.connection,conversation:state.conversation,hint:state.hint})});
 return {receiver,requests,timers,published,events,get now(){return now;},setNow(value){now=value;},
  async read(payload){const pending=receiver.poll();requests.at(-1).resolve({ok:true,status:200,json:async()=>payload});await pending;await flush();}};
}
for(const field of ["conversation","hint"])for(const arrivalOffsetMs of [-1,0,1])
 test("post-resume "+field+" publication at expiry "+(arrivalOffsetMs<0?"-1":arrivalOffsetMs===0?"boundary":"+1")+"ms",async t=>{
  const f=expiryProbe(),text="synthetic boundary "+field,shownName=field==="hint"?"hint_shown":"transcript_shown";
  let assertions=0,expiresAt;
  const check=(value,expected,label)=>{assertions++;assert.deepEqual(value,expected,label);};
  try{
   f.receiver.start();f.receiver.pause();f.setNow(f.now+20*60*1000);f.receiver.start();await flush();
   expiresAt=f.now+100;f.setNow(expiresAt+arrivalOffsetMs);
   const payload={conversation:"",hint:"",[field]:text,[field+"ExpiresAt"]:expiresAt};
   if(field==="hint")payload.hintId="synthetic-boundary-"+arrivalOffsetMs;
   f.requests[1].resolve({ok:true,status:200,json:async()=>payload});await flush();
   const expected=arrivalOffsetMs<0?1:0;
   check(f.requests.length,2,"initial and current READ only");
   check(f.requests[0].options.signal.aborted,true,"pre-pause generation retired");
   check(f.receiver.state.connection,"CONNECTED","fresh response accepted");
   check(f.published.length,1,"one transport notification");
   check(f.published.filter(x=>x[field]===text).length,expected,"content publications at the expiry boundary");
   check(f.events.filter(x=>x===shownName).length,expected,"shown event matches validity");
   check(f.receiver.state[field],expected?text:"","only valid text enters public state");
   check(f.receiver.state[field+"ExpiresAt"],expected?expiresAt:0,"expired arrival installs no hold");
   check(f.requests.every(x=>x.url==="/api/assist/display/lens/text"&&Object.keys(JSON.parse(x.options.body)).join()==="token"),true,"mocked READ only");
   check([...f.timers.values()].filter(x=>x.ms<=1).length,expected,"only valid arrival owns the 1ms expiry timer");
  }finally{
   t.diagnostic("DORMANCY_BOUNDARY "+JSON.stringify({field,arrivalOffsetMs,now:f.now,expiresAt,contentPublications:f.published.filter(x=>x[field]===text).length,shownEvents:f.events.filter(x=>x===shownName).length,totalChangeEvents:f.published.length,assertions,requests:f.requests.length,realHttp:0,modelCalls:0}));
   f.receiver.dispose();await flush();
  }
 });
for(const field of ["conversation","hint"])test("expired incoming "+field+" preserves the current valid card and accepts its next revision",async t=>{
 const f=expiryProbe(),valid="synthetic valid "+field,rejected="synthetic expired replacement "+field,revised=valid+" revised";
 const shownName=field==="hint"?"hint_shown":"transcript_shown";
 let assertions=0,validKeptAtSecond=false,revisedDelivered=false;
 const check=(value,expected,label)=>{assertions++;assert.deepEqual(value,expected,label);};
 const payload=(text,expiresAt,id)=>({conversation:"",hint:"",[field]:text,[field+"ExpiresAt"]:expiresAt,...(field==="hint"?{hintId:id}:{})});
 try{
  const validExpiry=f.now+10000;await f.read(payload(valid,validExpiry,"synthetic-valid"));
  check(f.requests.length,1,"initial valid READ");check(f.receiver.state[field],valid,"valid card delivered");check(f.receiver.state[field+"ExpiresAt"],validExpiry,"valid server cap");
  f.setNow(f.now+1000);await f.read(payload(rejected,f.now,"synthetic-expired"));validKeptAtSecond=f.receiver.state[field]===valid;
  check(f.receiver.state[field],valid,"expired incoming card must not overwrite a valid card");
  check(f.receiver.state[field+"ExpiresAt"],validExpiry,"expired incoming card must not change existing hold");
  check(f.published.filter(x=>x[field]===rejected).length,0,"expired replacement never published");
  check(f.events.filter(x=>x===shownName).length,1,"expired replacement creates no shown event");
  f.setNow(f.now+1000);await f.read(payload(revised,validExpiry,"synthetic-valid"));revisedDelivered=f.receiver.state[field]===revised;
  check(f.receiver.state[field],revised,"valid original identity remains usable");
  check(f.published.filter(x=>x[field]===rejected).length,0,"no later expired publication");check(f.requests.length,3,"three explicit mocked READs");
  check(f.events.filter(x=>x===shownName).length,field==="hint"?1:2,"existing revision semantics unchanged");
 }finally{
  t.diagnostic("DORMANCY_PRESERVATION "+JSON.stringify({field,validKeptAtSecond,revisedDelivered,rejectedPublications:f.published.filter(x=>x[field]===rejected).length,assertions,requests:f.requests.length,realHttp:0,modelCalls:0}));
  f.receiver.dispose();await flush();
 }
});
