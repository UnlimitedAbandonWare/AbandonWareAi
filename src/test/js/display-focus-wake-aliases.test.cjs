const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),Module=require('node:module');
const fixturePath=path.join(__dirname,'display-focus-client.test.cjs');
const text=fs.readFileSync(fixturePath,'utf8'),fixture=new Module(fixturePath,module);
fixture.filename=fixturePath;fixture.paths=module.paths;
fixture._compile(text.slice(0,text.indexOf('\ntest('))+'\nmodule.exports={settingsMemorySeed,settingsMemoryFixture};',fixturePath);
const {settingsMemorySeed,settingsMemoryFixture}=fixture.exports;
const html=fs.readFileSync(path.resolve(__dirname,'../../../main/resources/static/assets/display/index.html'),'utf8');
const WAKE_ALIAS_MESSAGE='노바 호출 별칭은 8개 이하, 각 16자 이하이며 다른 호출어와 겹칠 수 없습니다.';

test('actual settings HTML has a nf-wake-aliases textarea next to the wake word field',()=>{
 const wake=html.indexOf('id="nf-wake"'),aliases=html.indexOf('id="nf-wake-aliases"');
 assert.ok(wake>0,'nf-wake input must exist');
 assert.ok(aliases>wake,'nf-wake-aliases must be placed after the wake word field');
 const open=html.slice(html.lastIndexOf('<',aliases),html.indexOf('>',aliases)+1);
 assert.match(open,/^<textarea\b/,'nf-wake-aliases must be a textarea');
});

test('load paints stored settings.wakeAliases into the textarea',async()=>{
 const seed=settingsMemorySeed();seed.wakeAliases=['알파','beta'];
 const f=settingsMemoryFixture(seed),ui=f.open();
 try{await ui.ready();assert.equal(ui.element('nf-wake-aliases').value,'알파\nbeta');}
 finally{ui.dispose();}
});

test('save payload carries the trimmed NFC wakeAliases array',async()=>{
 const f=settingsMemoryFixture(),ui=f.open();
 try{
  await ui.ready();ui.edit('nf-wake-aliases','  nova two  \ncafé');await ui.save();
  const call=ui.calls.filter(c=>c.route==='settings').at(-1);
  assert.deepEqual(call.body.settings.wakeAliases,['nova two','café']);
  assert.deepEqual(f.server.settings.wakeAliases,['nova two','café']);
 }finally{ui.dispose();}
});

test('wakeAliases survive save, dispose and a fresh DOM mount; clearing sends []',async()=>{
 const f=settingsMemoryFixture(),ui=f.open();let reopened;
 try{
  await ui.ready();ui.edit('nf-wake-aliases','nova one\n노바야');await ui.save();
  assert.deepEqual(f.server.settings.wakeAliases,['nova one','노바야']);
  ui.dispose();reopened=f.open();await reopened.ready();
  assert.equal(reopened.element('nf-wake-aliases').value,'nova one\n노바야');
  reopened.edit('nf-wake-aliases','  \n ');await reopened.save();
  assert.deepEqual(f.server.settings.wakeAliases,[]);
 }finally{ui.dispose();reopened?.dispose();}
});

for(const[name,text]of[
 ['more than eight aliases','a1\na2\na3\na4\na5\na6\na7\na8\na9'],
 ['longer than sixteen graphemes','별칭'.repeat(9)],
 ['blank line inside the list','alpha\n\nbeta'],
 ['case-insensitive duplicate','Nova\nnova'],
 ['collides with the wake word','Wake'],
 ['collides with the exit word','exit'],
 ['collides with the luna word','LUNA'],
 ['collides with the camera wake word','camera'],
 ['collides with a camera alias','PHOTO HELPER'],
 ['control character inside','bad\talias']
])test('invalid wake aliases rejected with invalid_nova_wake_aliases: '+name,async()=>{
 const seed=settingsMemorySeed();seed.cameraAliases=['photo helper'];
 const f=settingsMemoryFixture(seed),ui=f.open();
 try{
  await ui.ready();ui.edit('nf-wake-aliases',text);await ui.save();
  assert.equal(ui.element('nf-status').textContent,WAKE_ALIAS_MESSAGE);
  assert.equal(ui.calls.filter(c=>c.route==='settings').length,0,'Rejected draft must not reach the settings route');
  assert.equal(ui.element('nf-wake-aliases').value,text,'Invalid draft must remain editable');
 }finally{ui.dispose();}
});

test('dirty nf-wake-aliases draft survives a background settings refresh',async()=>{
 const f=settingsMemoryFixture(),ui=f.open();
 try{
  await ui.ready();ui.edit('nf-wake-aliases','draft alias');await ui.reload();
  assert.equal(ui.element('nf-wake-aliases').value,'draft alias');
 }finally{ui.dispose();}
});
