const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),Module=require('node:module');
const fixturePath=path.join(__dirname,'display-focus-client.test.cjs');
const text=fs.readFileSync(fixturePath,'utf8'),fixture=new Module(fixturePath,module);
fixture.filename=fixturePath;fixture.paths=module.paths;
fixture._compile(text.slice(0,text.indexOf('\ntest('))+'\nmodule.exports={settingsMemorySeed,settingsMemoryFixture};',fixturePath);
const {settingsMemorySeed,settingsMemoryFixture}=fixture.exports;
const keys=[['waitForUtteranceEnd','nf-wait-utterance-end'],['followupContextEnabled','nf-followup-context']];
test('actual settings HTML exposes both independent continuity switches',()=>{
 const html=fs.readFileSync(path.resolve(__dirname,'../../../main/resources/static/assets/display/index.html'),'utf8');
 for(const [,id] of keys)assert.match(html,new RegExp('id="'+id+'"[^>]*type="checkbox"'));
});
test('legacy profiles default continuity ON and preserve their existing quiet duration across reopen',async()=>{
 const legacy=settingsMemorySeed();for(const [key]of keys)delete legacy[key];
 const f=settingsMemoryFixture(legacy),p=f.open();await p.ready();
 for(const [,id]of keys)assert.equal(p.element(id).checked,true);
 await p.save();p.dispose();const q=f.open();await q.ready();
 for(const [key,id]of keys){assert.equal(f.server.settings[key],true);assert.equal(q.element(id).checked,true);}
 assert.equal(f.server.settings.utteranceQuietMs,1300);assert.equal(f.server.settings.recentContext.enabled,false);q.dispose();
});
for(const wait of [false,true])for(const context of [false,true])test('save/reload independent wait='+wait+' context='+context,async()=>{
 const f=settingsMemoryFixture(),p=f.open();await p.ready();
 p.edit(keys[0][1],wait,'change');p.edit(keys[1][1],context,'change');await p.save();
 assert.equal(f.server.settings.waitForUtteranceEnd,wait);assert.equal(f.server.settings.followupContextEnabled,context);
 await p.reload();assert.equal(p.element(keys[0][1]).checked,wait);assert.equal(p.element(keys[1][1]).checked,context);
 p.dispose();const q=f.open();await q.ready();assert.equal(q.element(keys[0][1]).checked,wait);assert.equal(q.element(keys[1][1]).checked,context);
 assert.equal(f.server.settings.utteranceQuietMs,1300);assert.equal(f.server.settings.recentContext.enabled,false);q.dispose();
});
test('OFF survives explicit server read and ON restores the same three-to-five-second quiet choice',async()=>{
 for(const ms of [3000,4000,5000]){
  const seed=settingsMemorySeed();seed.waitForUtteranceEnd=false;seed.followupContextEnabled=false;seed.utteranceQuietMs=ms;
  const f=settingsMemoryFixture(seed),p=f.open();await p.ready();
  assert.equal(p.element(keys[0][1]).checked,false);assert.equal(p.element(keys[1][1]).checked,false);
  p.edit(keys[0][1],true,'change');p.edit(keys[1][1],true,'change');await p.save();
  assert.equal(f.server.settings.utteranceQuietMs,ms);p.dispose();
 }
});
test('background refresh retains dirty continuity choices until save',async()=>{
 const f=settingsMemoryFixture(),p=f.open();await p.ready();
 for(const [,id]of keys)p.edit(id,false,'change');
 await p.reload();for(const [,id]of keys)assert.equal(p.element(id).checked,false);
 await p.save();for(const [key]of keys)assert.equal(f.server.settings[key],false);p.dispose();
});
