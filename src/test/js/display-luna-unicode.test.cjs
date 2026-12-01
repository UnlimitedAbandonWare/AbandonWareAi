const {test}=require('node:test');
const assert=require('node:assert/strict'),path=require('node:path');
const root=process.env.SOL678_ASSETS||path.resolve('main/resources/static/assets/display');
const luna=require(path.join(root,'meta/luna-teleprompter.js'));
const canonical=value=>value.replace(/\s+/gu,'');
const orphan=value=>/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/u.test(value);
test('longest prefix uses code-point indices at spaces and newlines after astral characters',()=>{
  for(const separator of [' ','\n'])assert.equal(luna.longestFittingPrefix('😀😁'+separator+'😇ABCDE',s=>Array.from(s).length<=5),2);
});
for(const [name,text,capacity] of [
  ['first astral point','😀ab😁cd😇ef',1],
  ['astral before spaces','😀😁 😇 ABCDE 🦊 한글 text',5],
  ['astral before newlines','😀😁\n😇ABCD\n🦊한글EF',5],
  ['mixed BMP and Hangul','가나다 alpha beta 한글 가나다',7],
  ['paragraph boundaries','😀first paragraph\n\n둘째 😇 paragraph\n\nlast🦊',8]
])test(name+' preserves normalized content, scalar values, and the declared fit',()=>{
  const fits=s=>Array.from(s).length<=capacity,pages=luna.splitScriptPages(text,fits);
  assert.ok(pages.length>1);assert.equal(canonical(pages.join('')),canonical(luna.normalize(text)));
  for(const page of pages){assert.equal(orphan(page),false,'no orphan surrogate in '+JSON.stringify(page));assert.ok(fits(page),'page fits: '+JSON.stringify(page));}
});
test('deterministic mixed scalar corpus has no loss or duplication at varying capacities',()=>{
  const units=['가','A','😀','😁','🦊',' ','\n','나'];
  let seed=7827;
  for(let sample=0;sample<20;sample++){
    const text=Array.from({length:75},()=>{seed=(Math.imul(seed,1664525)+1013904223)>>>0;return units[seed%units.length];}).join('');
    for(const capacity of [3,7,11]){
      const pages=luna.splitScriptPages(text,s=>Array.from(s).length<=capacity);
      assert.equal(canonical(pages.join('')),canonical(luna.normalize(text)));
      assert.ok(pages.every(p=>!orphan(p)&&Array.from(p).length<=capacity));
    }
  }
});
