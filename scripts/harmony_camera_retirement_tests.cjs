const {test}=require('node:test');
const assert=require('node:assert/strict');
const {createSession}=require('../main/resources/static/assets/dabark/camera-session.js');

function fixture(){
  const timers=new Map(),states=[],errors=[],calls=[];
  let timerId=0,serial=0,epoch=1,blocked=false,activation=0;
  const client=createSession({autoPoll:false,visible:()=>true,uuid:()=>String(++serial),
    setTimer(fn,ms){const id=++timerId;timers.set(id,{fn,ms});return id;},
    clearTimer(id){timers.delete(id);},snapshotter:{stop(){}},
    onState:state=>states.push(state.phase),onError:error=>errors.push(error.message),
    fetchImpl:async(url,options)=>{
      const route=url.replace('/api/assist/display/','');calls.push(route);
      if(blocked&&route==='poll')return {ok:false,status:403,json:async()=>({})};
      let value={assistId:'synthetic-assist',epoch,ready:true,focusProducer:true};
      if(route==='focus/settings/read')value={settingsVersion:1,settings:{}};
      if(route==='focus/open')value={serverInstanceId:'synthetic-server',activationId:'activation-'+(++activation),answerVersion:0};
      if(route==='focus/input')value={turnId:'turn-'+activation};
      if(route==='link/join')value={confirmation:'4321'};
      return {ok:true,status:200,json:async()=>value};
    }});
  return {client,timers,states,errors,calls,block:()=>blocked=true,advanceEpoch:()=>epoch++,
    deadline:()=>[...timers.values()].find(row=>row.ms===45000)};
}

test('blocked polling retires a waiting answer and cannot overwrite BLOCKED later',async()=>{
  const f=fixture();try{
    await f.client.connect();await f.client.ask('old question');const old=f.deadline();assert.ok(old);
    f.block();await f.client.poll();assert.ok(f.states.includes('BLOCKED'));
    assert.equal(f.client.busy,false,'a blocked lane must release its waiting answer');
    assert.equal(f.deadline(),undefined,'the retired 45-second timer must be cleared');
    const before=f.states.length;old.fn();assert.equal(f.states.length,before);assert.deepEqual(f.errors,[]);
    const calls=f.calls.length;await f.client.poll();assert.equal(f.calls.length,calls,'403 is never retried');
  }finally{f.client.dispose();}assert.equal(f.timers.size,0);
});

test('joining another camera session retires the old answer and admits the new question',async()=>{
  const f=fixture();try{
    await f.client.connect();await f.client.ask('old question');const old=f.deadline();assert.ok(old);
    await f.client.join('123456');assert.equal(f.client.busy,false);assert.equal(f.deadline(),undefined);
    await f.client.ask('new question');assert.equal(f.client.busy,true);
    const before=f.states.length;old.fn();assert.equal(f.states.length,before);assert.deepEqual(f.errors,[]);
    assert.equal(f.client.busy,true,'an old callback cannot retire the new answer');
  }finally{f.client.dispose();}assert.equal(f.timers.size,0);
});

test('authoritative epoch changes still report SESSION_CHANGED exactly once',async()=>{
  const f=fixture();try{
    await f.client.connect();await f.client.ask('old question');const old=f.deadline();
    f.advanceEpoch();await f.client.poll();assert.equal(f.client.busy,false);
    assert.equal(f.states.filter(phase=>phase==='SESSION_CHANGED').length,1);
    assert.equal(f.deadline(),undefined);const before=f.states.length;old.fn();assert.equal(f.states.length,before);
  }finally{f.client.dispose();}assert.equal(f.timers.size,0);
});
