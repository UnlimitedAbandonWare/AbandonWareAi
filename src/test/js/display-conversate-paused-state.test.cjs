'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const DisplayConversate=require(path.resolve(process.cwd(),'main/resources/static/assets/display/display-conversate.js'));
const flush=()=>new Promise(setImmediate);
const BASE={assistId:'11111111-1111-1111-1111-111111111111',epoch:1,version:1,captionTtlMs:8000,cardTtlMs:0,hintsEnabled:true,processing:false,card:null,caption:null,role:'STANDALONE',audioAvailable:false,audioState:'WAITING'};
async function observe(view){
  const routes=[];
  const client=DisplayConversate.createClient({transcription:true,standalone:true,
    fetchImpl:async route=>{routes.push(route);return {ok:true,status:200,headers:{get:()=>null},json:async()=>({...BASE,...view})};},
    setTimer:()=>1,clearTimer:()=>{}});
  client.start();await flush();await flush();
  return {client,routes};
}
test('a healthy poll of a paused session reports PAUSED rather than a connection still preparing',async()=>{
  const {client,routes}=await observe({state:'PAUSED',ready:false,reason:'PROCESSING_FAILED'});
  assert.equal(client.state.connection,'PAUSED');
  assert.equal(client.state.ready,false,'paused sessions must not become usable');
  assert.equal(client.state.error?.code,'processing_failed','status correction must preserve the reported error');
  assert.deepEqual(routes,['/api/assist/display/phone-test'],'no capture, takeover, input, settings, or model request');
});
test('a genuinely unprepared session retains PREPARING',async()=>{
  const {client}=await observe({state:'STARTING',ready:false,reason:'READY'});
  assert.equal(client.state.connection,'PREPARING');
});
test('a running session remains READY',async()=>{
  const {client}=await observe({state:'RUNNING',ready:true,reason:'READY'});
  assert.equal(client.state.connection,'READY');
});
