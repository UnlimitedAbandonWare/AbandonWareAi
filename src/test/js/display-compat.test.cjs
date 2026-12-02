const {test}=require('node:test'),assert=require('node:assert/strict');
const {parseUA,probe,line}=require('../../../main/resources/static/assets/display/display-compat.js');

const UA138='Mozilla/5.0 (Linux; Android 9; M99) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Mobile Safari/537.36';
const UA150='Mozilla/5.0 (Linux; Android 13; M99 Mini) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/150.0.0.0 Mobile Safari/537.36';
const UA_WEBVIEW='Mozilla/5.0 (Linux; Android 8.1.0; M99 Build/O11019) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Safari/537.36';

function fullEnv(overrides={}){
  const env={nav:{userAgent:UA138,mediaDevices:{getUserMedia:async()=>({}),enumerateDevices:async()=>[]},wakeLock:{request:async()=>({})}},
    win:{isSecureContext:true,screen:{width:490,height:580},OffscreenCanvas:function(){}}};
  return Object.assign(env,overrides);
}

test('parseUA: Chrome 138/Android 9 and Chrome 150/Android 13 majors',()=>{
  assert.deepEqual(parseUA(UA138),{chromeMajor:138,androidMajor:9});
  assert.deepEqual(parseUA(UA150),{chromeMajor:150,androidMajor:13});
  assert.deepEqual(parseUA(''),{chromeMajor:null,androidMajor:null});
  assert.equal(parseUA(UA_WEBVIEW).chromeMajor,null,'WebView UA without Chrome token reports null, not a guess');
});

test('probe: capable Chrome 138 watch reports ok with empty missing',()=>{
  const r=probe(fullEnv());
  assert.equal(r.ok,true);assert.deepEqual(r.missing,[]);
  assert.equal(r.chromeMajor,138);assert.equal(r.androidMajor,9);
  assert.equal(r.screen.width,490);assert.equal(r.screen.height,580);
  assert.equal(r.checks.wakeLock,true);assert.equal(r.checks.offscreenCanvas,true);
});

test('probe: missing wakeLock is recorded but capture stays ok',()=>{
  const env=fullEnv();delete env.nav.wakeLock;
  const r=probe(env);
  assert.equal(r.ok,true);assert.ok(r.missing.includes('wakeLock'));
});

test('probe: insecure context fails with secure-context missing',()=>{
  const r=probe({nav:{mediaDevices:{getUserMedia:async()=>({}),enumerateDevices:async()=>[]},wakeLock:{request:async()=>({})}},win:{isSecureContext:false,screen:{width:0,height:0}}});
  assert.equal(r.ok,false);assert.ok(r.missing.includes('secure-context'));
});

test('probe: no getUserMedia fails and lists every gap',()=>{
  const r=probe({nav:{mediaDevices:{}},win:{isSecureContext:true}});
  assert.equal(r.ok,false);
  assert.ok(r.missing.includes('getUserMedia'));assert.ok(r.missing.includes('enumerateDevices'));
  assert.ok(r.missing.includes('wakeLock'));assert.ok(r.missing.includes('OffscreenCanvas'));
});

test('line: Chrome 138 · 카메라 OK · 화면유지 상태 형식',()=>{
  const r=probe(fullEnv());
  assert.equal(line(r),'Chrome 138 · 카메라 OK · 화면유지 지원');
  assert.equal(line(r,{wakeState:'held'}),'Chrome 138 · 카메라 OK · 화면유지 OK');
  assert.equal(line(r,{wakeState:'denied:NotAllowedError'}),'Chrome 138 · 카메라 OK · 화면유지 거부됨(탭 재시도)');
  assert.equal(line(r,{wakeState:'없음'}),'Chrome 138 · 카메라 OK · 화면유지 없음');
});

test('line: insecure context appends warning and unknown Chrome shows ?',()=>{
  const r=probe({nav:{userAgent:'',mediaDevices:{getUserMedia:async()=>({}),enumerateDevices:async()=>[]},wakeLock:{request:async()=>({})}},win:{isSecureContext:false}});
  const s=line(r);
  assert.ok(s.startsWith('Chrome ?'),s);assert.ok(s.includes('보안연결 아님'),s);
});

test('line: missing camera shows 카메라 없음',()=>{
  const r=probe({nav:{mediaDevices:{}},win:{isSecureContext:true}});
  assert.ok(line(r).includes('카메라 없음'));
});
