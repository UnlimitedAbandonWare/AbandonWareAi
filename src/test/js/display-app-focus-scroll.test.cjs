const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');

// Execute the production remote-input registration, with synthetic DOM controls.
// No app bootstrap, network, device, or provider is involved.
function fixture({active=true,pairing=false}={}){
  const source=fs.readFileSync(path.resolve(process.env.DISPLAY_APP_PATH||path.join(__dirname,'../../../main/resources/static/assets/display/app.js')),'utf8');
  const start=source.indexOf('  const remoteInput=window.AwRemoteInput?.init?.(');
  const end=source.indexOf("  document.addEventListener('keydown'",start);
  assert.ok(start>=0&&end>start,'production remote-input registration must be found');
  const historyStart=source.indexOf('  function historyAction(action){'),historyEnd=source.indexOf('  historyBack.onclick=',historyStart);
  assert.ok(historyStart>=0&&historyEnd>historyStart,'actual history action helper must be found');
  const clicks=[],queries=[],nodes={};let action;
  const doc={body:{},activeElement:null,querySelectorAll(selector){queries.push('document:'+selector);return [nodes.open,nodes.history,...focus];}};
  function control(id,{disabled=false,visible=true}={}){
    return nodes[id]={id,disabled,getClientRects:()=>visible?[{}]:[],focus(){doc.activeElement=this;},click(){clicks.push(id);}};
  }
  control('open');control('history');const focus=[control('close'),control('pause'),control('replay'),control('disabled',{disabled:true}),control('hidden',{visible:false})];
  const paired=[control('pair-first'),control('pair-last')];
  nodes['pair-panel']={hidden:!pairing,querySelectorAll(selector){queries.push('pair-panel:'+selector);return paired;}};
  nodes['nova-fold']={querySelectorAll(selector){queries.push('nova-fold:'+selector);return focus;}};
  const context={window:{AwRemoteInput:{init(options){action=options.onAction;return {};}}},document:doc,location:{},
    $:id=>nodes[id],historyPanel:{open:false},focusId:'nova-fold',focusControls:{active:()=>active},pages:[]};
  vm.runInNewContext(source.slice(historyStart,historyEnd)+source.slice(start,end),context);
  return {action,doc,nodes,clicks,queries};
}

for(const [direction,expected] of [['SCROLL_DOWN',['pause','replay','close','pause','replay','close']],['SCROLL_UP',['replay','pause','close','replay','pause','close']]]){
  test('active Focus '+direction+' cycles only visible enabled #nova-fold controls',()=>{
    const f=fixture();f.doc.activeElement=f.nodes.close;
    for(const id of expected){f.action(direction);assert.equal(f.doc.activeElement.id,id);f.action('SELECT');}
    assert.deepEqual(f.clicks,expected);
    assert.ok(f.queries.every(query=>query==='nova-fold:.focusable'));
  });
}
test('scrolling into active Focus from a background control cannot open history',()=>{
  const f=fixture();f.doc.activeElement=f.nodes.open;f.action('SCROLL_DOWN');f.action('SELECT');
  assert.equal(f.doc.activeElement.id,'close');assert.deepEqual(f.clicks,['close']);
});
test('Focus inactive keeps document navigation',()=>{
  const f=fixture({active:false});f.doc.activeElement=f.nodes.open;f.action('SCROLL_DOWN');f.action('SELECT');
  assert.deepEqual(f.clicks,['history']);assert.deepEqual(f.queries,['document:.focusable']);
});
test('visible pairing panel retains navigation while Focus is inactive',()=>{
  const f=fixture({active:false,pairing:true});f.doc.activeElement=f.nodes['pair-first'];f.action('SCROLL_DOWN');f.action('SELECT');
  assert.deepEqual(f.clicks,['pair-last']);assert.deepEqual(f.queries,['pair-panel:.focusable']);
});
