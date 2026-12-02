const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),Module=require('node:module');
const file=path.join(__dirname,'display-focus-client.test.cjs'),code=fs.readFileSync(file,'utf8'),fixture=new Module(file,module);
fixture.filename=file;fixture.paths=module.paths;fixture._compile(code.slice(0,code.indexOf('\ntest('))+'\nmodule.exports={settingsMemoryFixture};',file);
const {settingsMemoryFixture}=fixture.exports;
function open(){
 const f=settingsMemoryFixture(),p=f.open(),send=p.client.focusRequest.bind(p.client),sent=[];
 p.client.focusRequest=async(route,body)=>{
  if(route==='settings'){
   sent.push(structuredClone(body.settings));const settings={...body.settings};
   if(settings.resetWebSearchPolicy===true){assert.equal(Object.hasOwn(settings,'webSearchEnabled'),false);settings.webSearchEnabled=null;}
   else if(!Object.hasOwn(settings,'webSearchEnabled'))settings.webSearchEnabled=f.server.settings.webSearchEnabled;
   delete settings.resetWebSearchPolicy;return send(route,{...body,settings});
  }return send(route,body);
 };
 return {f,p,sent};
}
test('explicit inherit choice is distinct from legacy empty preserve',async()=>{
 const {p}=open();await p.ready();const values=p.element('nf-web-search').options.map(x=>x.value);
 assert.ok(values.includes(''));assert.ok(values.includes('inherit'));assert.ok(values.includes('true'));assert.ok(values.includes('false'));p.dispose();
});
test('false to inherited reset emits one explicit action and reload returns baseline empty value',async()=>{
 const {f,p,sent}=open();await p.ready();assert.equal(p.element('nf-web-search').value,'false');
 p.edit('nf-web-search','inherit','change');await p.save();assert.equal(sent[0].resetWebSearchPolicy,true);assert.equal(Object.hasOwn(sent[0],'webSearchEnabled'),false);
 assert.equal(f.server.settings.webSearchEnabled,null);assert.equal(p.element('nf-web-search').value,'');
 await p.reload();assert.equal(p.element('nf-web-search').value,'');await p.save();assert.equal(Object.hasOwn(sent[1],'resetWebSearchPolicy'),false);p.dispose();
});
test('legacy empty selection still omits web key and preserves saved false',async()=>{
 const {f,p,sent}=open();await p.ready();p.edit('nf-web-search','','change');await p.save();
 assert.equal(Object.hasOwn(sent[0],'resetWebSearchPolicy'),false);assert.equal(Object.hasOwn(sent[0],'webSearchEnabled'),false);assert.equal(f.server.settings.webSearchEnabled,false);p.dispose();
});
test('existing explicit true and false choices retain their payload semantics',async()=>{
 for(const value of ['true','false']){const {f,p,sent}=open();await p.ready();p.edit('nf-web-search',value,'change');await p.save();assert.equal(sent[0].webSearchEnabled,value==='true');assert.equal(Object.hasOwn(sent[0],'resetWebSearchPolicy'),false);assert.equal(f.server.settings.webSearchEnabled,value==='true');p.dispose();}
});
