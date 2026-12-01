const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const banner = require('../../../main/resources/static/demo/nova/banner.js');
const demo = require('../../../main/resources/static/demo/nova/app.js');
const flush = () => new Promise(resolve=>setImmediate(resolve));
function node() { return {hidden:true,disabled:true,value:'',textContent:'',events:{},addEventListener(name,fn){this.events[name]=fn;}}; }
function bannerHost(storage = {}) {
  const nodes = {'nova-guest-banner':node(),'nova-guest-banner-close':node()};
  let requests = 0;
  return {nodes,storage,document:{getElementById:id=>nodes[id]},localStorage:{getItem:k=>storage[k],setItem:(k,v)=>{storage[k]=v;}},
    fetch:async()=>{requests++;return {ok:true,json:async()=>({enabled:true})};},requests:()=>requests};
}
test('banner close persists on a fresh page',async()=>{
  const host=bannerHost();banner(host);await flush();assert.equal(host.nodes['nova-guest-banner'].hidden,false);
  host.nodes['nova-guest-banner-close'].events.click();assert.equal(host.nodes['nova-guest-banner'].hidden,true);
  const reload=bannerHost(host.storage);banner(reload);await flush();assert.equal(reload.nodes['nova-guest-banner'].hidden,true);assert.equal(reload.requests(),0);
});
test('disabled or missing config never displays banner',async()=>{
  for(const reply of [{ok:false},{ok:true,json:async()=>({enabled:false})}]){
    const host=bannerHost();host.fetch=async()=>reply;banner(host);await flush();assert.equal(host.nodes['nova-guest-banner'].hidden,true);
  }
});
function demoHost() {
  const nodes=Object.fromEntries(['note','send','save-settings','nova-focus','nova-status','nova-draft','nova-question','nova-answer','quota','question-form','question','settings-form','answer-length','leave'].map(k=>[k,node()]));
  nodes['answer-length'].value='400';const calls=[],scheduled=[];
  const state={csrf:'synthetic-form-nonce',questionsUsed:0,settingsVersion:0,settings:{answerLengthChars:400},focus:null};
  const host={nodes,calls,document:{getElementById:id=>nodes[id]},crypto:{randomUUID:()=> 'synthetic-question-id'},
    NovaFocus:{createProjection:()=>({update(){},dispose(){}}),closeReasonText:()=> 'closed'},
    setTimeout:fn=>{scheduled.push(fn);return scheduled.length;},clearTimeout(){},addEventListener(){},location:{assign(){}},
    fetch:async(url,options)=>{calls.push({url,options});return {ok:true,status:200,json:async()=>({...state})};}};
  return host;
}
test('guest settings save uses only its temporary endpoint with session CSRF',async()=>{
  const host=demoHost();demo(host);await flush();await flush();
  await host.nodes['settings-form'].events.submit({preventDefault(){}});
  const request=host.calls.find(c=>c.url==='/demo/nova/settings');
  assert.equal(request.options.method,'POST');assert.equal(request.options.headers['X-Nova-Demo-CSRF'],'synthetic-form-nonce');
  assert.deepEqual(JSON.parse(request.options.body),{settingsVersion:0,answerLengthChars:400});
  assert.equal(host.calls.some(c=>c.url.includes('/api/assist')||c.url.includes('/api/settings')),false);
});
test('quota rejection stops polling and never retries question',async()=>{
  const host=demoHost();const fetch=host.fetch;
  host.fetch=async(url,options)=>url.endsWith('/question')?(host.calls.push({url,options}),{ok:false,status:429,json:async()=>({reasonCode:'guest_quota'})}):fetch(url,options);
  demo(host);await flush();await flush();host.nodes.question.value='question';
  await host.nodes['question-form'].events.submit({preventDefault(){}});
  assert.equal(host.calls.filter(c=>c.url.endsWith('/question')).length,1);
  assert.equal(host.nodes.send.disabled,true);assert.match(host.nodes.note.textContent,/10회/);
});
test('renewed mutation bootstraps once with a fresh nonce and never replays the question',async()=>{
  const host=demoHost(),original=host.fetch;let bootstraps=0;
  host.fetch=async(url,options)=>{
    if(url.endsWith('/question')){host.calls.push({url,options});return {ok:false,status:409,json:async()=>({reasonCode:'guest_session_renewed'})};}
    const response=await original(url,options);
    if(url.endsWith('/session')&&++bootstraps>1)return {ok:true,status:200,json:async()=>({csrf:'fresh-guest-nonce',questionsUsed:0,settingsVersion:0,focus:null})};
    return response;
  };
  demo(host);await flush();await flush();host.nodes.question.value='keep my question';
  await host.nodes['question-form'].events.submit({preventDefault(){}});await flush();
  assert.equal(host.calls.filter(c=>c.url.endsWith('/question')).length,1);
  assert.equal(bootstraps,2);assert.equal(host.nodes.question.value,'keep my question');
  await host.nodes['settings-form'].events.submit({preventDefault(){}});
  assert.equal(host.calls.find(c=>c.url.endsWith('/settings')).options.headers['X-Nova-Demo-CSRF'],'fresh-guest-nonce');
});
test('state recovery replaces the nonce before the next mutation',async()=>{
  const host=demoHost(),original=host.fetch;
  host.fetch=async(url,options)=>{const response=await original(url,options);return url.endsWith('/state')?{ok:true,status:200,json:async()=>({csrf:'recovered-state-nonce',focus:null})}:response;};
  demo(host);await flush();await flush();
  await host.nodes['settings-form'].events.submit({preventDefault(){}});
  assert.equal(host.calls.find(c=>c.url.endsWith('/settings')).options.headers['X-Nova-Demo-CSRF'],'recovered-state-nonce');
});
test('preview reuses Nova projection and does not load a device, microphone, or camera client',()=>{
  const html=fs.readFileSync('main/resources/static/demo/nova/index.html','utf8');
  assert.match(html,/display-focus-flow\.js/);assert.match(html,/display-focus\.js/);
  assert.doesNotMatch(html,/display-conversate\.js|meta\/receiver\.js|display-focus-controls\.js/);
  const source=fs.readFileSync('main/resources/static/demo/nova/app.js','utf8');
  assert.doesNotMatch(source,/getUserMedia|MediaRecorder|\/api\/assist|localStorage|sessionStorage/);
});
