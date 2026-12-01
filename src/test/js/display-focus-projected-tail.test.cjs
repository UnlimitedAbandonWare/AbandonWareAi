const {test}=require('node:test');
const assert=require('node:assert/strict');
const {createFlow,segment}=require('../../../main/resources/static/assets/display/display-focus-flow.js');
// Projected from the current Java streamingPrefix -> lensText production seam.
// A complete raw sentence inside an unfinished Markdown link can expose only
// the text before the link; closing the link may extend its final display unit.
const cases=[
  {
    "id": "lens-open-link-nfd",
    "partial": "Aᄀ",
    "final": "A가. xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx Complete.",
    "sentence": false
  },
  {
    "id": "lens-open-link-accent",
    "partial": "Cafe",
    "final": "Café. xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx Complete.",
    "sentence": false
  },
  {
    "id": "lens-open-link-zwj",
    "partial": "A👩",
    "final": "A👩‍💻. xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx Complete.",
    "sentence": false
  },
  {
    "id": "lens-open-link-sentence-fallback",
    "partial": "Read",
    "final": "Read label. xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx Complete.",
    "sentence": true
  },
  {
    "id": "complete-sentence-control",
    "partial": "Okay.",
    "final": "Okay. xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx Complete.",
    "sentence": false
  }
];
function fixture(sentence=false){let now=0,id=0;const frames=new Map(),events=[],paints=[];
 const flow=createFlow({requestFrame(fn){frames.set(++id,fn);return id;},cancelFrame(n){frames.delete(n);},fitsLine:()=>true,...(sentence?{Segmenter:null}:{}),onPaint:v=>paints.push(v.lines.join('\n')),onEvent:name=>events.push(name)});
 return {flow,events,paints,run(ms){const end=now+ms;while(now<end){now+=20;const pending=[...frames.values()];frames.clear();pending.forEach(fn=>fn(now));}}};
}
const view=(text,version,complete=false,sequential=true,extra={})=>({active:true,serverInstanceId:'test-server',activationId:'test-activation',turnId:'test-turn',stateVersion:version,answerVersion:1,answerText:text,answerComplete:complete,answerPrefixStable:!complete,presentation:{sequentialTextEnabled:sequential,charIntervalMs:80,maxVisibleLines:6,autoFadeEnabled:false,tailHoldMs:5000,fadeMs:400},...extra});
for(const c of cases)for(const sequential of [true,false])test(c.id+' completes after projected tail growth; sequential='+sequential,()=>{
 assert.ok(c.final.startsWith(c.partial));const f=fixture(c.sentence);f.flow.accept(view(c.partial,1,false,sequential));f.run(2000);assert.equal(f.events.includes('presentation_done'),false);
 assert.equal(f.flow.accept(view(c.final,2,true,sequential)),true);f.run(22000);
 assert.equal(f.flow.state().done,true);assert.equal(f.flow.state().index,f.flow.state().total);assert.equal(f.events.filter(n=>n==='presentation_done').length,1);
 if(c.sentence)assert.ok(segment(c.final,null).units.every(unit=>f.paints.includes(unit)));
 else assert.equal(f.flow.state().lines.join('\n'),c.final);
});
test('an unrelated final cannot replace a displayed prefix',()=>{const f=fixture();f.flow.accept(view('Original.',1));f.run(1000);assert.equal(f.flow.accept(view('Different.',2,true)),false);assert.equal(f.flow.state().lines.join(''),'Original.');assert.equal(f.events.includes('presentation_done'),false);});
test('a completed answer cannot grow again under the same identity',()=>{const f=fixture();f.flow.accept(view('Complete.',1,true));f.run(2000);assert.equal(f.flow.accept(view('Complete. Extra.',2,true)),false);assert.equal(f.events.filter(n=>n==='presentation_done').length,1);});
test('closing the scope prevents its late final from reactivating it',()=>{const f=fixture();f.flow.accept(view('Old',1));f.run(500);f.flow.accept(null);assert.equal(f.flow.accept(view('Old final.',2,true)),false);assert.equal(f.flow.state().key,'');});
test('an explicit new turn supersedes the previous presentation',()=>{const f=fixture();f.flow.accept(view('Old answer still being displayed.',1,true));f.run(200);assert.equal(f.flow.accept(view('New answer.',2,true,true,{turnId:'next-turn',answerVersion:2})),true);f.run(3000);assert.equal(f.flow.state().lines.join(''),'New answer.');assert.equal(f.events.filter(n=>n==='presentation_done').length,1);});
