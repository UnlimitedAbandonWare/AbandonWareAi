const {test}=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const {createReceiver,createClientId}=require('../../../main/resources/static/assets/display/meta/receiver.js');
const boot=require('../../../main/resources/static/assets/display/meta/boot.js');
test('subscriber labels survive missing crypto and randomUUID without changing authentication',()=>{
 for(const host of [{},{crypto:{getRandomValues(bytes){bytes.fill(7);return bytes;}}}]){assert.match(createClientId(host),/^[a-f0-9]{32}$/);assert.match(boot.createId(host),/^[a-f0-9]{32}$/);}
});
test('XHR fallback connects when AbortController and fetch are unavailable',async()=>{
 const sent=[];class Xhr{open(method,url){this.url=url;}setRequestHeader(){}send(body){sent.push({url:this.url,body:JSON.parse(body)});this.status=200;this.responseText=JSON.stringify({serverId:'s',eventId:1,generation:0,sentAt:100,enabled:true,caption:null,hint:null});this.onload();}}
 const r=createReceiver({host:{XMLHttpRequest:Xhr}});await r.poll();assert.equal(r.state.connection,'CONNECTED');assert.match(sent[0].body.clientId,/^[a-f0-9]{32}$/);assert.equal(sent[0].url,'/api/assist/display/relay/poll');r.dispose();
});
test('unsupported network keeps static shell and gives an explicit non-sensitive failure',async()=>{
 const events=[];const r=createReceiver({host:{},diagnostic:(name,data)=>events.push({name,...data})});await r.poll();assert.equal(r.state.errorCode,'unsupported');assert.equal(events[0].code,'unsupported');r.dispose();
});
test('HTTP denial is classified without treating ACK or receipt as hardware rendering',async()=>{
 const events=[];const r=createReceiver({fetchImpl:async()=>({ok:false,status:403}),diagnostic:(name,data)=>events.push({name,...data})});await r.poll();assert.equal(r.state.errorCode,'http_403');assert.equal(events[0].name,'transport_error');r.dispose();
});
test('early script failure is captured without exception text, transcript, cookies, or stack',()=>{
 const listeners={},bodies=[],status={textContent:''};class Xhr{open(){}setRequestHeader(){}send(body){bodies.push(JSON.parse(body));}}
 const host={XMLHttpRequest:Xhr,location:{search:''},document:{hidden:false,getElementById:()=>status},addEventListener:(name,fn)=>listeners[name]=fn};
 boot.start(host);listeners.error({target:host,message:'PRIVATE_TEXT',error:{stack:'SECRET'}});listeners.unhandledrejection({reason:'PRIVATE_TEXT'});
 assert.match(status.textContent,/고정 화면 유지/);assert.ok(bodies.some(x=>x.event==='script_error'));assert.equal(JSON.stringify(bodies).includes('PRIVATE_TEXT'),false);assert.equal(JSON.stringify(bodies).includes('SECRET'),false);
});
test('caption shell loads only the landed module set and has empty text slots',()=>{
 const html=fs.readFileSync('main/resources/static/assets/display/meta/index.html','utf8');
 assert.match(html,/<p id="transcript"><\/p>/);assert.match(html,/<p id="hint" hidden><\/p>/);
 assert.doesNotMatch(html,/HELLO|DISPLAY TEST|<button|<input|app\.js|display-voice|display-conversate|boot\.js|position:\s*fixed/);
 const scripts=[...html.matchAll(/<script\s+src="([^"?]+)/g)].map(m=>m[1]);
 assert.deepEqual(scripts,['../../../js/vendor/chat/marked-18.0.14.min.js','../display-focus-flow.js','../display-focus.js','luna-teleprompter.js','../display-input-arbiter.js','../display-remote-input.js','../display-remote-r1.js','receiver.js']);assert.match(html,/src="receiver\.js\?/);
});

// Existing runtime suite: bind each actual entry URL to the landed local source.
// This is source/cache-key evidence, not an HTTP-cache or physical-device result.
function entryAssets(name){
 const entry=path.resolve('main/resources/static/assets/display',name),html=fs.readFileSync(entry,'utf8');
 return [...html.matchAll(/<script\b[^>]*\bsrc="([^"]+)"[^>]*>/g)].map(([tag,src])=>{
  assert.doesNotMatch(src,/^(?:https?:)?\/\//,'entry scripts stay local');
  const [relative,query='']=src.split('?'),file=path.resolve(path.dirname(entry),relative);
  const digest=crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
  return {tag,src,file,name:path.basename(file),version:new URLSearchParams(query).get('v'),digest};
 });
}
for(const entry of ['index.html','meta/index.html'])test(entry+' keeps one current deferred script cohort',()=>{
 const assets=entryAssets(entry);assert.ok(assets.length>0);
 for(const asset of assets){
  assert.equal(asset.version,'sha8-'+asset.digest.slice(0,8),entry+' stale cache key for '+asset.name);
  assert.match(asset.tag,/\sdefer(?:\s|=|>)/,entry+' must preserve deferred order for '+asset.name);
  assert.doesNotMatch(asset.tag,/\sasync(?:\s|=|>)/,entry+' cannot race '+asset.name);
 }
 const before=(a,b)=>{const i=assets.findIndex(x=>x.name===a),j=assets.findIndex(x=>x.name===b);assert.ok(i>=0&&j>i,entry+' must load '+a+' before '+b);};
 for(const [a,b]of [['marked-18.0.14.min.js','display-focus.js'],['display-focus-flow.js','display-focus.js'],['display-input-arbiter.js','display-remote-input.js'],['display-remote-input.js','display-remote-r1.js']])before(a,b);
 if(entry==='index.html'){
  for(const dependency of ['display-lens.js','display-conversate.js','display-voice.js','display-focus-controls.js','display-remote-r1.js'])before(dependency,'app.js');
  before('display-core.js','display-conversate.js');before('display-focus.js','display-focus-controls.js');before('display-compat.js','display-snapshot.js');before('display-snapshot.js','display-focus-controls.js');
 }else for(const dependency of ['display-focus.js','luna-teleprompter.js','display-remote-r1.js'])before(dependency,'receiver.js');
});
test('Fold and Lens share the exact cache version for every common script',()=>{
 const fold=entryAssets('index.html'),lens=new Map(entryAssets('meta/index.html').map(x=>[x.file,x]));
 const common=fold.filter(x=>lens.has(x.file));assert.equal(common.length,6,'lexer, Focus pair and input stack must be shared');
 for(const asset of common)assert.equal(asset.version,lens.get(asset.file).version,'shared script version differs: '+asset.name);
});
