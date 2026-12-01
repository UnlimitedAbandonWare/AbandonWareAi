const {test}=require('node:test');
const assert=require('node:assert/strict');
const {createReceiver,createPresentation}=require('../../../main/resources/static/assets/display/meta/receiver.js');
function fixture(options={}){let reply;const calls=[];const receiver=createReceiver({clientId:'a'.repeat(32),channel:'test-1234567890abcdef',setTimer:options.setTimer||(()=>1),clearTimer:options.clearTimer||(()=>{}),now:()=>100,fetchImpl:async(url,options)=>{calls.push({url,options});return {ok:true,json:async()=>reply};}});return {receiver,calls,set(v){reply=v;}};}
const event=(id,extra={})=>({serverId:'server-one',eventId:id,generation:1,sentAt:100,enabled:true,producerConnected:true,caption:null,hint:null,...extra});

test('relay processing flag drives receiver pending state like the direct lens path',async()=>{
 const f=fixture();f.set(event(1,{processing:true}));await f.receiver.poll();
 assert.equal(f.receiver.state.pending,true);
 f.set(event(2,{processing:true,hint:{text:'cue',expiresAt:10100}}));await f.receiver.poll();
 assert.equal(f.receiver.state.pending,true);assert.equal(f.receiver.state.hint,'cue');
 f.set(event(3,{hint:null}));await f.receiver.poll();
 assert.equal(f.receiver.state.pending,false);f.receiver.dispose();
});

test('relay event with non-boolean processing fails the display contract',async()=>{
 const f=fixture();f.set(event(1,{processing:'yes'}));await f.receiver.poll();
 assert.equal(f.receiver.state.errorCode,'contract');f.receiver.dispose();
});

test('presentation status mirrors the lens answer-in-progress cue on the fold path',()=>{
 let view;const card=createPresentation({onChange:v=>view=v});
 card.update({connection:'CONNECTED',enabled:true,producerConnected:true,pending:true,caption:'',hint:''});
 assert.equal(view.status,'답변 생성 중…');
 card.update({connection:'CONNECTED',enabled:true,producerConnected:true,pending:true,caption:'',hint:'힌트'});
 assert.notEqual(view.status,'답변 생성 중…');
 card.update({connection:'CONNECTED',enabled:false,producerConnected:true,pending:true,caption:'',hint:''});
 assert.equal(view.status,'송출 꺼짐');
 card.dispose();
});
