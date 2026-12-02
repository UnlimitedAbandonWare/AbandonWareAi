"""Frozen independent RED plus inline-code/link boundary controls; CPU only."""
from pathlib import Path
import argparse,datetime,hashlib,json,subprocess,sys

INDEPENDENT_ORACLE = 'package com.example.lms.assist;\r\nimport java.util.*;\r\npublic class FocusInlineCodeReview {\r\n static int passed,failed,assertions;\r\n static void check(boolean b,String why){assertions++;if(!b)throw new AssertionError(why);}\r\n public static void main(String[] args){\r\n  String raw="배열의 첫 행 둘째 값은 `matrix[0][1]`로 읽습니다.";\r\n  for(String target:List.of("fold","lens")){\r\n   String shown=FocusUserAnswerProbe.shown(raw,true,target);\r\n   System.out.println("OBSERVED "+target+" "+shown);\r\n   try{check(shown.contains("matrix[0][1]"),"array subscript expression changed");check(shown.contains("첫 행 둘째 값"),"explanation lost");passed++;System.out.println("PASS "+target+"_inline_subscript_preserved");}catch(AssertionError e){failed++;System.out.println("FAIL "+target+"_inline_subscript_preserved "+e.getMessage());}\r\n  }\r\n  System.out.println("RESULT {\\"passed\\":"+passed+",\\"failed\\":"+failed+",\\"assertions\\":"+assertions+"}");if(failed>0)System.exit(1);\r\n }\r\n}'
CONTROLS = r'''package com.example.lms.assist;
import java.util.*;
public class FocusInlineControls {
 static int passed,failed,assertions;
 static void check(boolean b,String why){assertions++;if(!b)throw new AssertionError(why);}
 static void test(String n,Runnable r){try{r.run();passed++;System.out.println("PASS "+n);}catch(AssertionError e){failed++;System.out.println("FAIL "+n+" "+e.getMessage());}}
 static String shown(String s,boolean complete,String target){return FocusUserAnswerProbe.shown(s,complete,target);}
 public static void main(String[] args){
  test("code_spans_are_literal_but_real_links_keep_labels",()->{
   String raw="Use `matrix[0][1]`, `[label](argument)` and ``a`b[0][1]``. [문서][ref] [도움말](https://example.invalid/help).";
   for(String t:List.of("fold","lens")){String s=shown(raw,true,t);check(s.contains("matrix[0][1]"),t+" subscript");check(s.contains("[label](argument)"),t+" code link syntax");check(s.contains("a`b[0][1]"),t+" double-backtick span");check(s.contains("문서")&&s.contains("도움말")&&!s.contains("[ref]"),t+" real link label");check(!s.contains("https://"),t+" real URL");}
  });
  test("inline_code_urls_stay_hidden_and_neighbor_code_survives",()->{
   String raw="Read `matrix[0][1]` at `https://example.invalid/data` and `[x](y)` after it.";
   for(String t:List.of("fold","lens")){String s=shown(raw,true,t);check(!s.contains("https://")&&!s.contains("example.invalid"),t+" inline URL leaked");check(s.contains("matrix[0][1]")&&s.contains("[x](y)")&&s.contains("after it."),t+" adjacent code/text damaged");}
  });
  test("code_markdown_and_html_tokens_are_not_prose_formatting",()->{
   String raw="Use `**value**`, `<T>` and `[출처:value]` literally, with `2**3` and `[1, 2]`.";
   for(String t:List.of("fold","lens")){String s=shown(raw,true,t);for(String code:List.of("**value**","<T>","[출처:value]","2**3","[1, 2]"))check(s.contains(code),t+" lost code "+code);}
  });
  test("cumulative_code_projection_keeps_final_prefix",()->{
   String raw="Read `matrix[0][1]`. See [설명][ref] and `https://example.invalid/data`.";
   for(String t:List.of("fold","lens")){String end=shown(raw,true,t),previous="";for(int i=1;i<=raw.length();i++){String s=shown(raw.substring(0,i),false,t);check(s.isEmpty()||s.startsWith(previous),t+" partial regression "+i);check(s.isEmpty()||end.startsWith(s),t+" final prefix "+i);check(!s.contains("https://"),t+" partial URL "+i);if(!s.isEmpty())previous=s;}}
  });
  System.out.println("RESULT {\"passed\":"+passed+",\"failed\":"+failed+",\"assertions\":"+assertions+"}");if(failed>0)System.exit(1);
 }
}'''
parser=argparse.ArgumentParser();parser.add_argument('--root',required=True);parser.add_argument('--out',required=True);parser.add_argument('--source-dir');args=parser.parse_args()
root=Path(args.root).resolve();out=Path(args.out).resolve();out.mkdir(parents=True,exist_ok=False);sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest();commands=[];started=datetime.datetime.now(datetime.timezone.utc).isoformat()
def run(label,argv):
 p=subprocess.run(argv,cwd=root,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=60);log=p.stdout+p.stderr;(out/(label+'.log')).write_text(log,encoding='utf-8');commands.append({'label':label,'argv':argv,'exit':p.returncode});print(label,p.returncode,'\n'.join(s for s in log.splitlines() if not s.startswith('FRAME '))[-2000:],flush=True);return p.returncode,log
prior=root/'src/test/python/focus_user_answer_projection_test.py';assert sha(prior)=='8489bc0b57b0c08440a219910a11d97d989da94b9b3c7a39b0a7370659933d91'
argv=[sys.executable,'-B',str(prior),'--root',str(root),'--out',str(out/'existing')]
if args.source_dir:argv+=['--source-dir',args.source_dir]
code,_=run('unchanged-public-view',argv)
if code:sys.exit(code)
base=json.loads((out/'existing/RECEIPT.json').read_text(encoding='utf-8'));original=out/'FocusInlineCodeReview.java';original.write_bytes(INDEPENDENT_ORACLE.encode('utf-8'));control=out/'FocusInlineControls.java';control.write_bytes(CONTROLS.encode('utf-8'));before={**base['inputsSha256'],str(original):sha(original),str(control):sha(control)}
code,_=run('inline-compile',base['commands'][1]['argv']+[str(original),str(control)]);results={};status=code
if code==0:
 for label,klass in [('frozen-independent','FocusInlineCodeReview'),('boundary-controls','FocusInlineControls')]:
  code,log=run(label,[r'C:\jdk\jdk-17.0.13\bin\java.exe','-cp',str(out/'existing/existing/projection/classes'),'com.example.lms.assist.'+klass]);status=max(status,code)
  for line in log.splitlines():
   if line.startswith('RESULT '):results[label]=json.loads(line[7:])
receipt={'runId':out.name,'startedUtc':started,'endedUtc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'commands':commands,'results':results,'independentOracleSha256':sha(original),'controlOracleSha256':sha(control),'runnerSha256':sha(Path(__file__)),'inputsSha256':before,'stable':all(sha(Path(p))==h for p,h in before.items()),'preservedView':base['result'],'preservedProjection':base['existingProjection'],'preservedCaveat':base['existingCaveat'],'scope':'Actual View record and full adapter from unchanged existing runner; API/unrelated State shapes, synthetic CPU data. No provider/DI/runtime/device.'}
(out/'RECEIPT.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8');print(json.dumps({k:v for k,v in receipt.items()if k not in ['commands','inputsSha256']}));sys.exit(status)
