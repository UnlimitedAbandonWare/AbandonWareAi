'use strict';
// Synthetic links only; no real storage, network, clipboard, grants or device calls.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const root = path.resolve(__dirname, '../../..');
const modulePath = path.join(root, 'main/resources/static/assets/display/display-g2-qr.js');
const api = fs.existsSync(modulePath) ? require(modulePath) : null;
const encoder = require(path.join(root, 'main/resources/static/assets/g2-display/g2-auth-qr.js'));
const TOKEN = 'a'.repeat(64), OTHER_TOKEN = 'b'.repeat(64), ASSIST = 'synthetic-producer';
const expectedUrl = 'https://abandonwareai.kro.kr/assets/g2-hub/index.html?hangul=bitmap#view=' + TOKEN;
function fixture(options = {}) {
  assert.equal(typeof api?.mount, 'function', 'Producer-local G2 QR feature is missing');
  let clock = 100, context = {ready: true, assistId: ASSIST, link: {assistId: ASSIST, token: TOKEN, expiresAt: 10100}};
  const timers = new Map(), listeners = new Map(), docListeners = new Map(), encodes = [], nodes = new Map();
  const effects = [], pixels = new Map(); let next = 1;
  const ctx = {fillStyle: '', fillRect(x,y,w,h) {for(let j=y;j<y+h;j++) for(let i=x;i<x+w;i++) pixels.set(i+','+j,this.fillStyle);},
    clearRect() {pixels.clear();}};
  for (const id of ['g2-qr-open','g2-qr-close','g2-qr-panel','g2-qr-canvas','g2-qr-status']) {
    const node = {id, hidden: id==='g2-qr-panel', disabled: false, textContent: '', attributes: {},
      width:0,height:0,setAttribute(k,v){this.attributes[k]=String(v);},removeAttribute(k){delete this.attributes[k];},
      focus(){this.focused=true;},getContext(){return options.noCanvas ? null : ctx;}};
    nodes.set(id,node);
  }
  const doc = {hidden:false, getElementById:id=>nodes.get(id),
    addEventListener:(k,v)=>docListeners.set(k,v),removeEventListener:k=>docListeners.delete(k)};
  const host = {setTimeout(fn,ms){const id=next++;timers.set(id,{fn,ms});return id;},clearTimeout:id=>timers.delete(id),
    addEventListener:(k,v)=>listeners.set(k,v),removeEventListener:k=>listeners.delete(k),
    fetch(){effects.push('network');throw Error('Unexpected network');},
    localStorage:{setItem(){effects.push('storage');throw Error('Unexpected storage');}},
    navigator:{clipboard:{readText(){effects.push('clipboard');throw Error('Unexpected clipboard');}}},
    console:{log(){effects.push('log');throw Error('Unexpected log');}}};
  const qr = options.noEncoder ? null : {encode(url,ecc,opts){encodes.push({url,ecc});if(options.encoderFailure)throw Error(TOKEN);
    return encoder.encode(url,ecc,opts);}};
  const mounted = api.mount({doc,host,qr,origin:options.origin||'https://abandonwareai.kro.kr',
    now:()=>clock,read(){if(options.readFailure)throw Error(TOKEN);return context;}});
  function open(){return nodes.get('g2-qr-open').onclick?.({preventDefault(){}});}
  return {mounted,nodes,doc,host,timers,listeners,docListeners,encodes,effects,pixels,ctx,
    open,setContext(value){context=value;},context:()=>context,setClock:value=>clock=value,
    runTimer(){const [id,t]=timers.entries().next().value;timers.delete(id);t.fn();},
    close(){nodes.get('g2-qr-close').onclick?.({preventDefault(){}});}};
}
test('producer page offers one G2 QR button using local encoder before app bootstrap',()=>{
  const html=fs.readFileSync(path.join(root,'main/resources/static/assets/display/index.html'),'utf8');
  assert.match(html,/id="g2-qr-open"/,'G2 action is missing from actual producer page');
  assert.match(html,/id="g2-qr-canvas"/);
  const qr=html.indexOf('../g2-display/g2-auth-qr.js'), ui=html.indexOf('display-g2-qr.js'), app=html.indexOf('src="app.js');
  assert.ok(qr>=0&&qr<ui&&ui<app,'Local QR dependencies must precede app.js');
  assert.ok(!/api\.qrserver|quickchart|chart\.googleapis/.test(html));
});
test('existing scoped link becomes exact G2 URL encoded without an external service',()=>{
  const f=fixture();f.open();assert.equal(f.encodes.length,1);assert.equal(f.encodes[0].url,expectedUrl);
  assert.equal(f.encodes[0].ecc,'M');assert.equal(f.nodes.get('g2-qr-panel').hidden,false);
  assert.deepEqual(f.effects,[]);assert.equal(f.context().link.token,TOKEN);
});
test('actual QR modules are painted black on white with four-module quiet zone',()=>{
  const f=fixture();f.open();const qr=encoder.encode(expectedUrl,'M');const canvas=f.nodes.get('g2-qr-canvas');
  assert.equal(qr.version,8);assert.equal(canvas.width,(qr.size+8)*4);assert.equal(canvas.height,canvas.width);
  for(let y=0;y<canvas.height;y++)for(let x=0;x<canvas.width;x++){
    const mx=Math.floor(x/4)-4,my=Math.floor(y/4)-4;
    const dark=mx>=0&&my>=0&&mx<qr.size&&my<qr.size&&qr.modules[my*qr.size+mx];
    assert.equal(f.pixels.get(x+','+y),dark?'#000':'#fff','QR pixel/quiet-zone mismatch');
  }
});
test('secret link appears in QR pixels only, never DOM text attributes or side effects',()=>{
  const f=fixture();f.open();
  const visible=[...f.nodes.values()].map(n=>({text:n.textContent,attributes:n.attributes}));
  assert.ok(!JSON.stringify(visible).includes(TOKEN));assert.ok(!JSON.stringify(visible).includes('#view'));
  assert.deepEqual(f.effects,[]);assert.equal(f.encodes.length,1);
});
test('missing expired wrong-scope malformed or unready existing links fail closed',()=>{
  const f=fixture();
  for(const context of [
    {ready:true,assistId:ASSIST,link:null},
    {ready:true,assistId:ASSIST,link:{assistId:ASSIST,token:TOKEN,expiresAt:100}},
    {ready:true,assistId:'other',link:{assistId:ASSIST,token:TOKEN,expiresAt:10100}},
    {ready:true,assistId:ASSIST,link:{assistId:ASSIST,token:'bad',expiresAt:10100}},
    {ready:false,assistId:ASSIST,link:{assistId:ASSIST,token:TOKEN,expiresAt:10100}},
  ]){f.setContext(context);f.mounted.sync();f.open();assert.equal(f.nodes.get('g2-qr-open').disabled,true);assert.equal(f.nodes.get('g2-qr-panel').hidden,true);}
  assert.equal(f.encodes.length,0);assert.deepEqual(f.effects,[]);
});
test('click rechecks expiry instead of trusting an earlier enabled button',()=>{
  const f=fixture();assert.equal(f.nodes.get('g2-qr-open').disabled,false);f.setClock(10100);f.open();
  assert.equal(f.encodes.length,0);assert.equal(f.nodes.get('g2-qr-panel').hidden,true);
});
test('session or saved token changes erase open QR without generating another',()=>{
  for(const changed of [
    {ready:true,assistId:'other',link:{assistId:'other',token:TOKEN,expiresAt:10100}},
    {ready:true,assistId:ASSIST,link:{assistId:ASSIST,token:OTHER_TOKEN,expiresAt:10100}},
  ]){const f=fixture();f.open();f.setContext(changed);f.mounted.sync();
    assert.equal(f.nodes.get('g2-qr-panel').hidden,true);assert.equal(f.nodes.get('g2-qr-canvas').width,0);
    assert.equal(f.encodes.length,1);assert.equal(f.timers.size,0);}
});
test('expiry timer erases QR and leaves no pending timer',()=>{
  const f=fixture();f.open();assert.equal(f.timers.size,1);f.setClock(10100);f.runTimer();
  assert.equal(f.nodes.get('g2-qr-panel').hidden,true);assert.equal(f.nodes.get('g2-qr-canvas').width,0);
  assert.equal(f.timers.size,0);assert.equal(f.nodes.get('g2-qr-open').disabled,true);
});
test('explicit close erases pixels and returns focus without revealing a URL',()=>{
  const f=fixture();f.open();f.close();assert.equal(f.nodes.get('g2-qr-panel').hidden,true);
  assert.equal(f.nodes.get('g2-qr-canvas').width,0);assert.equal(f.timers.size,0);
  assert.equal(f.nodes.get('g2-qr-open').focused,true);assert.ok(!f.nodes.get('g2-qr-status').textContent.includes(TOKEN));
});
test('hiding document or page exit clears QR and does not auto-reveal on resume',()=>{
  const f=fixture();f.open();f.doc.hidden=true;f.docListeners.get('visibilitychange')();
  assert.equal(f.nodes.get('g2-qr-panel').hidden,true);assert.equal(f.nodes.get('g2-qr-canvas').width,0);
  f.doc.hidden=false;f.docListeners.get('visibilitychange')();assert.equal(f.nodes.get('g2-qr-panel').hidden,true);
  f.open();f.listeners.get('pagehide')();assert.equal(f.nodes.get('g2-qr-canvas').width,0);assert.equal(f.timers.size,0);
});
test('encoder failure containing secret is reduced to generic UI status',()=>{
  const f=fixture({encoderFailure:true});assert.doesNotThrow(()=>f.open());
  assert.equal(f.nodes.get('g2-qr-panel').hidden,true);assert.ok(!JSON.stringify([...f.nodes.values()]).includes(TOKEN));
  assert.deepEqual(f.effects,[]);
});
test('stored-link read failure containing secret remains local and generic',()=>{
  const f=fixture({readFailure:true});assert.doesNotThrow(()=>f.open());assert.equal(f.encodes.length,0);
  assert.ok(!JSON.stringify([...f.nodes.values()]).includes(TOKEN));assert.deepEqual(f.effects,[]);
});
test('wrong service origin does not encode or transmit a link',()=>{
  const f=fixture({origin:'https://example.invalid'});f.open();assert.equal(f.encodes.length,0);
  assert.equal(f.nodes.get('g2-qr-open').disabled,true);assert.deepEqual(f.effects,[]);
});
test('missing encoder or canvas fails locally without fetching dependencies',()=>{
  for(const options of [{noEncoder:true},{noCanvas:true}]){const f=fixture(options);f.open();
    assert.equal(f.nodes.get('g2-qr-panel').hidden,true);assert.deepEqual(f.effects,[]);}
});
test('dispose clears QR timers and listeners and disables further opens',()=>{
  const f=fixture();f.open();f.mounted.dispose();f.open();assert.equal(f.encodes.length,1);
  assert.equal(f.nodes.get('g2-qr-canvas').width,0);assert.equal(f.timers.size,0);
  assert.equal(f.listeners.size,0);assert.equal(f.docListeners.size,0);
});
test('showing repeatedly keeps only one timer and does not mint or renew anything',()=>{
  const f=fixture();f.open();f.open();f.mounted.sync();f.mounted.sync();assert.equal(f.timers.size,1);
  assert.deepEqual(f.effects,[]);assert.equal(f.context().link.expiresAt,10100);f.close();
});
async function actualAppFixture() {
  const source=fs.readFileSync(path.join(root,'src/test/js/display-app-copy-lens-feedback.test.cjs'),'utf8');
  const end=source.indexOf('// app.js copy-lens');
  assert.ok(end>0,'Use the existing current producer DOM fixture');
  const harness=source.slice(0,end).replace('const host={DisplayCore:', 'const host={DisplayG2Qr:qrBoundary,DisplayCore:');
  const calls=[];let reads;
  const qrBoundary={mount(options){calls.push('mount');reads=options.read;return{sync(){calls.push('sync');}};}};
  const existing=vm.runInNewContext(harness+'\n({open,memoryStorage})',
    {require,__dirname,process,URL,URLSearchParams,setImmediate,TextDecoder,qrBoundary});
  const app=existing.open(existing.memoryStorage());await app.ready();
  return {app,calls,getRead:()=>reads};
}
test('actual producer app mounts QR helper and refreshes it on session state changes',async()=>{
  const f=await actualAppFixture();assert.equal(f.calls.filter(c=>c==='mount').length,1,'Actual app must integrate local QR module');
  const count=f.calls.filter(c=>c==='sync').length;await f.app.ready({ready:false});
  assert.ok(f.calls.filter(c=>c==='sync').length>count);assert.equal(typeof f.getRead(),'function');
  const context=f.getRead()();assert.equal(context.link,null);assert.equal(context.ready,false);
});
test('HTML pins every changed shared app script to current source without remote QR imports',()=>{
  const crypto=require('node:crypto');const app=fs.readFileSync(path.join(root,'main/resources/static/assets/display/app.js'));
  const appPin=crypto.createHash('sha256').update(app).digest('hex').slice(0,8);
  for(const name of ['index.html','companion.html']){
    const html=fs.readFileSync(path.join(root,'main/resources/static/assets/display',name),'utf8');
    assert.ok(html.includes('app.js?v=sha8-'+appPin),name+' must pin current shared app');
  }
  assert.ok(fs.existsSync(modulePath),'Local G2 QR implementation must exist');
});