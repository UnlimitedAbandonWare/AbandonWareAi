const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const {createRequire}=require('node:module');
const {spawnSync}=require('node:child_process');
const ROOT=path.resolve(__dirname,'..');
const flush=()=>new Promise(setImmediate);

// Reuse the real HTML settings harness and camera lifecycle harness without
// importing/registering their test cases or changing their assertions.
function fixtureFunction(file,name){
  const text=fs.readFileSync(path.join(ROOT,file),'utf8').replace(/\r\n/g,'\n');
  const start=text.indexOf('function '+name+'('),end=text.indexOf('\n}\n',start);
  assert.ok(start>=0&&end>start,'Existing fixture must remain available: '+name);
  return text.slice(start,end+2);
}
const settingsFile='src/test/js/display-focus-client.test.cjs';
const settingsMemoryFixture=vm.runInNewContext(
  fixtureFunction(settingsFile,'settingsMemorySeed')+'\n'+fixtureFunction(settingsFile,'settingsMemoryFixture')+'\nsettingsMemoryFixture',
  {require:createRequire(path.join(ROOT,settingsFile)),__dirname:path.dirname(path.join(ROOT,settingsFile)),assert,flush,
   mount:require('../main/resources/static/assets/display/display-focus-controls.js').mount});
const cameraFile='src/test/js/display-camera-mode-lifetime.test.cjs';
const cameraControlsFixture=vm.runInNewContext(fixtureFunction(cameraFile,'cameraControlsFixture')+'\ncameraControlsFixture',
  {assert,flush,AbortController,Date,
   mount:require('../main/resources/static/assets/display/display-focus-controls.js').mount});
const focus=(extra={})=>({active:true,serverInstanceId:'server-camera',activationId:'activation-camera',
  turnId:'turn-initial',answerVersion:1,phase:'WAITING',...extra});
const plain=value=>JSON.parse(JSON.stringify(value));
const removeButtons=ui=>ui.element('nf-camera-alias-list').children.flatMap(row=>row.children).filter(row=>row.tagName==='BUTTON');

test('phrase list add/remove saves and restores in a fresh settings mount, retaining the default',async()=>{
  const f=settingsMemoryFixture();f.server.settings.cameraWakeWord='데빈';
  let ui=f.open();
  try{
    await ui.ready();
    for(const phrase of ['사진 봐','카메라']){
      ui.edit('nf-camera-alias-new',phrase);
      ui.element('nf-camera-alias-add').onclick();
    }
    await ui.save();
    assert.equal(f.server.settings.cameraWakeWord,'데빈');
    assert.deepEqual(plain(f.server.settings.cameraAliases),['사진 봐','카메라']);
    ui.dispose();ui=f.open();await ui.ready();
    assert.equal(ui.element('nf-camera-wake').value,'데빈');
    assert.equal(ui.element('nf-camera-aliases').value,'사진 봐\n카메라');
    assert.equal(removeButtons(ui).length,2,'Every restored phrase has a remove button');
    removeButtons(ui)[0].onclick();await ui.save();
    ui.dispose();ui=f.open();await ui.ready();
    assert.equal(ui.element('nf-camera-aliases').value,'카메라');
    assert.equal(removeButtons(ui).length,1);
    removeButtons(ui)[0].onclick();await ui.save();
    ui.dispose();ui=f.open();await ui.ready();
    assert.deepEqual(plain(f.server.settings.cameraAliases),[]);
    assert.equal(ui.element('nf-camera-wake').value,'데빈');
    assert.equal(removeButtons(ui).length,0);
  }finally{ui.dispose();}
});

test('legacy single cameraWakeWord and missing aliases survive save and reload',async()=>{
  const f=settingsMemoryFixture();f.server.settings.cameraWakeWord='옛날 호출';delete f.server.settings.cameraAliases;
  let ui=f.open();try{
    await ui.ready();assert.equal(ui.element('nf-camera-wake').value,'옛날 호출');
    assert.equal(ui.element('nf-camera-aliases').value,'');await ui.save();
    ui.dispose();ui=f.open();await ui.ready();
    assert.equal(ui.element('nf-camera-wake').value,'옛날 호출');
    assert.deepEqual(plain(f.server.settings.cameraAliases),[]);
  }finally{ui.dispose();}
});

test('each of three saved phrases is recognized by the production Java command matcher',async()=>{
  const f=settingsMemoryFixture();f.server.settings.cameraWakeWord='데빈';
  const ui=f.open();let temp;
  try{
    await ui.ready();ui.edit('nf-camera-aliases','사진 봐\n카메라');await ui.save();
    const phrases=[f.server.settings.cameraWakeWord,...f.server.settings.cameraAliases];
    assert.equal(phrases.length,3);
    temp=fs.mkdtempSync(path.join(require('node:os').tmpdir(),'p5h-s1-matcher-'));
    const probe=path.join(temp,'CameraWakeProbe.java');
    fs.writeFileSync(probe,`package com.example.lms.assist;
      public class CameraWakeProbe { public static void main(String[] phrases) {
        for(String phrase:phrases) {
          var match=NovaWakeMatcher.findCommand(phrase+", latest question?",phrase);
          if(match.isEmpty()||!match.get().question().equals("latest question?"))throw new AssertionError("phrase missing");
          if(NovaWakeMatcher.findCommand("prefix "+phrase,phrase).isPresent())throw new AssertionError("noncommand matched");
        }
        System.out.println("MATCHED="+phrases.length);
      } }`, 'utf8');
    const compile=spawnSync('javac',['-encoding','UTF-8','-d',temp,
      path.join(ROOT,'main/java/com/example/lms/assist/NovaWakeMatcher.java'),probe],{encoding:'utf8',timeout:20000});
    assert.equal(compile.status,0,compile.stderr||String(compile.error));
    const run=spawnSync('java',['-cp',temp,'com.example.lms.assist.CameraWakeProbe',...phrases],{encoding:'utf8',timeout:10000});
    assert.equal(run.status,0,run.stderr||String(run.error));assert.match(run.stdout,/MATCHED=3/);
  }finally{ui.dispose();if(temp)fs.rmSync(temp,{recursive:true,force:true});}
});

test('one camera wake keeps the session enabled and two followups upload their newest photo',async()=>{
  const f=cameraControlsFixture(false,{state:{focus:focus()}});
  try{
    await f.ready();
    for(const [i,trigger] of ['camera_wake','auto','auto'].entries()){
      const state={...f.command(trigger,'fresh-'+i),focus:focus({turnId:'turn-'+i})};
      f.controls.update(state);await flush();
      assert.equal(f.modeCalls.at(-1),true,'The first camera wake latches this activation');
      assert.equal(f.captures.length,i+1,'Every question needs a new capture');
      const newest=Buffer.from('latest-photo-'+i).toString('base64');
      f.captures[i]({ok:true,base64:newest,mimeType:'image/jpeg'});await flush();
      const uploads=f.calls.filter(call=>call.route==='snapshot/result');
      assert.equal(uploads.length,i+1);assert.equal(uploads[i].body.imageBase64,newest);
      assert.equal(uploads[i].body.captureId,'fresh-'+i);
      assert.equal(uploads[i].body.requestId,'request-fresh-'+i);
      f.controls.update({...state,focusControl:null,focus:focus({phase:'ANSWER_READY'})});await flush();
      assert.equal(f.captures.length,i+1,'Idle polls never capture');
    }
    assert.equal(new Set(f.calls.filter(c=>c.route==='snapshot/result').map(c=>c.body.imageBase64)).size,3);
  }finally{f.controls.dispose();}
});

test('Nova switch or exit clears a latched camera session and fences a late frame',async()=>{
  for(const terminal of [focus({cameraMode:false}),focus({active:false,phase:'OFF'})]){
    const f=cameraControlsFixture(false,{state:{focus:focus()}});
    try{
      await f.ready();f.controls.update({...f.command(),focus:focus()});await flush();
      assert.equal(f.modeCalls.at(-1),true);
      f.controls.update({...f.command(),focusControl:null,focus:terminal});
      f.captures[0]({ok:true,base64:'cancelled-photo',mimeType:'image/jpeg'});await flush();
      assert.equal(f.modeCalls.at(-1),false);
      assert.equal(f.calls.filter(c=>c.route==='snapshot/result').length,0);
      f.controls.update({...f.command('auto','after-exit'),focus:terminal});await flush();
      assert.equal(f.captures.length,1);
    }finally{f.controls.dispose();}
  }
});

test('hiding cancels the old job but preserves camera intent for the next visible question',async()=>{
  const f=cameraControlsFixture(false,{state:{focus:focus()}});
  try{
    await f.ready();f.controls.update({...f.command(),focus:focus()});await flush();
    f.hide();f.captures[0]({ok:true,base64:'hidden-old-photo',mimeType:'image/jpeg'});await flush();
    f.controls.update({...f.command(),focus:focus()});await flush();
    assert.equal(f.captures.length,1,'Never recapture while hidden');
    assert.equal(f.calls.filter(c=>c.route==='snapshot/result').length,0);
    f.document.hidden=false;
    f.controls.update({...f.command('auto','visible-next'),focus:focus()});await flush();
    assert.equal(f.captures.length,2,'No repeat camera wake after a visibility change');
    f.captures[1]({ok:true,base64:'visible-new-photo',mimeType:'image/jpeg'});await flush();
    assert.equal(f.calls.filter(c=>c.route==='snapshot/result')[0].body.imageBase64,'visible-new-photo');
  }finally{f.controls.dispose();}
});

test('turning automatic snapshots off cancels pending work without forgetting the camera wake',async()=>{
  const f=cameraControlsFixture(true,{state:{focus:focus()}});
  try{
    await f.ready();f.controls.update({...f.command(),focus:focus()});await flush();
    f.element('nf-snapshot-enabled').checked=false;f.failSave=true;await f.save();
    f.captures[0]({ok:true,base64:'cancelled-auto-photo',mimeType:'image/jpeg'});await flush();
    assert.equal(f.calls.filter(c=>c.route==='snapshot/result').length,0);
    f.controls.update({...f.command('auto','after-auto-off'),focus:focus()});await flush();
    assert.equal(f.modeCalls.at(-1),true,'Camera wake is independent of the automatic snapshot preference');
    assert.equal(f.captures.length,2);
    f.captures[1]({ok:true,base64:'new-camera-photo',mimeType:'image/jpeg'});await flush();
    assert.equal(f.calls.filter(c=>c.route==='snapshot/result')[0].body.imageBase64,'new-camera-photo');
  }finally{f.controls.dispose();}
});
