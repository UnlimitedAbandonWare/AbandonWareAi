"""Focused view binding regression; reuses the existing offline compile fixture.

Actual view/open/close/suspend/detach and whole State/helpers execute. No HTTP,
database, provider, production policy, browser, device, or arbitrary sleep.
"""
import argparse
import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys

ROOT = Path(r"C:\AbandonWare\demo-1\demo-1\src")
SERVICE = Path("main/java/com/example/lms/assist/NovaFocusService.java")
FRAMEWORK = Path("src/test/python/nova_focus_open_history_scope_test.py")

PROBE = r'''
package com.example.lms.assist;
import java.util.*;
import java.util.concurrent.*;
public class OpenHistoryScopeRegression {
 static int passed,failed,checks;static List<String> errors;
 static void expect(boolean value,String label){checks++;if(!value)errors.add(label);}
 static void require(boolean value,String label){if(!value)throw new AssertionError("HARNESS "+label);}
 interface Test {void run()throws Exception;}
 static void run(String name,Test test){errors=new ArrayList<>();try{test.run();}catch(Throwable x){errors.add(x.toString());x.printStackTrace(System.out);}
  if(errors.isEmpty()){passed++;System.out.println("PASS "+name);}else{failed++;System.out.println("FAIL "+name+" "+errors);}}
 static NovaFocusService make(boolean guest)throws Exception{
  var service=new NovaFocusService();var s=new NovaFocusService.Slot(guest);
  service.sessions.put("session",s);service.scopes.put(NovaFocusHistoryService.scope(s.owner,s.channel),s);
  service.open(s.owner,"session",1,"fold","NOVA");return service;
 }
 record Outcome(NovaFocusState.View view,Throwable error){}
 static final class Pending implements AutoCloseable {
  final Thread thread;final CompletableFuture<Outcome> done=new CompletableFuture<>();
  Pending(NovaFocusService service,String owner)throws Exception{
   thread=new Thread(()->{try{done.complete(new Outcome(service.view(owner,"session",1),null));}catch(Throwable x){done.complete(new Outcome(null,x));}},"view-binding-reader");
   thread.setDaemon(true);thread.start();long until=System.nanoTime()+TimeUnit.SECONDS.toNanos(3);
   while(thread.getState()!=Thread.State.BLOCKED&&!done.isDone()&&System.nanoTime()<until)Thread.onSpinWait();
   require(thread.getState()==Thread.State.BLOCKED,"reader reached monitor while caller holds Slot");
   require(Arrays.stream(thread.getStackTrace()).anyMatch(f->f.getClassName().equals("com.example.lms.assist.NovaFocusService")&&f.getMethodName().equals("view")),"reader blocked inside actual view method");
  }
  Outcome result()throws Exception{return done.get(3,TimeUnit.SECONDS);}
  public void close()throws Exception{thread.join(3000);require(!thread.isAlive(),"reader terminates");}
 }
 static void controls()throws Exception{
  var service=make(false);var s=service.sessions.get("session");var before=s.state.view(1000);
  expect(service.view("owner","session",1).equals(before),"current binding returns entire State View");
  expect(service.view("other","session",1)==null,"foreign owner returns null");
  expect(service.view("owner","session",2)==null,"wrong epoch returns null");
  expect(service.view("owner","missing",1)==null,"missing mapping returns null");
  expect(s.state.view(1000).equals(before),"reads do not mutate State");
  var guest=make(true);guest.sessions.get("session").guestExpiresAt=999;
  expect(guest.view("guest","session",1)==null,"expired guest remains rejected");
 }
 static void delayed(String boundary)throws Exception{
  var service=make(false);var s=service.sessions.get("session");Pending pending;NovaFocusState.View frozen;NovaFocusService.Slot replacement=null;
  synchronized(s){
   pending=new Pending(service,"owner");
   if(boundary.equals("suspend"))service.suspend("owner","session",2,"output_lost");
   else if(boundary.equals("detach"))service.detach("session","disconnected_cleanup");
   else{replacement=new NovaFocusService.Slot(false);replacement.state.open(1000,"fold","NOVA");service.sessions.put("session",replacement);}
   frozen=s.state.view(1000);
  }
  try(pending){var outcome=pending.result();
   System.out.println("OBSERVATION {\"boundary\":\""+boundary+"\",\"returned\":"+(outcome.view()!=null)+",\"currentEpoch\":"+s.epoch+",\"originalMapped\":"+(service.sessions.get("session")==s)+"}");
   expect(outcome.error()==null,"stale view remains a null result, not an exception");
   expect(outcome.view()==null,"view rejects binding changed while waiting for Slot");
   expect(s.state.view(1000).equals(frozen),"view leaves post-transition State unchanged");
   if(boundary.equals("suspend")){var fresh=service.view("owner","session",2);expect(fresh!=null&&fresh.active(),"current suspended epoch remains readable");}
   else if(boundary.equals("detach"))expect(service.view("owner","session",1)==null,"detached mapping stays absent");
   else expect(service.view("owner","session",1).equals(replacement.state.view(1000)),"replacement mapping remains readable by its current binding");
  }
 }
 static void sameEpochClose()throws Exception{
  var service=make(false);var s=service.sessions.get("session");Pending pending;NovaFocusState.View closed;
  synchronized(s){pending=new Pending(service,"owner");service.close("owner","session",1,"user_closed");closed=s.state.view(1000);}
  try(pending){var outcome=pending.result();expect(outcome.error()==null,"same-epoch Close does not fail a read");
   expect(outcome.view()!=null&&!outcome.view().active(),"valid read sees completed Close");
   expect(closed.equals(outcome.view()),"same-binding State version change stays allowed");}
 }
 public static void main(String[] args){UUID.randomUUID();run("normal-view-controls",OpenHistoryScopeRegression::controls);
  for(String boundary:List.of("suspend","detach","replacement"))run("delayed-view-"+boundary,()->delayed(boundary));
  run("same-epoch-close-stays-readable",OpenHistoryScopeRegression::sameEpochClose);
  System.out.println("RESULT {\"pass\":"+passed+",\"fail\":"+failed+",\"checks\":"+checks+"}");if(failed>0)System.exit(1);
 }
}
'''

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def main(args):
    root = Path(args.root).resolve()
    framework = root / FRAMEWORK
    framework_sha = sha(framework)
    spec = importlib.util.spec_from_file_location("focus_view_compile_fixture", framework)
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    source = Path(args.service).resolve() if args.service else root / SERVICE
    text = source.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    anchor = "    public NovaFocusState.View view(String owner,String assistId,long epoch){"
    assert text.count(anchor) == 1
    begin = text.index(anchor)
    end = text.index("    public void close(String owner,String assistId,long epoch,String reason)", begin)
    view = text[begin:end]
    assert fixture.SERVICE.count("__FRAGMENTS__") == 1
    fixture.SERVICE = fixture.SERVICE.replace("__FRAGMENTS__", view + "\n__FRAGMENTS__")
    fixture.PROBE = PROBE
    fixture.__file__ = str(Path(__file__).resolve())
    with contextlib.redirect_stdout(io.StringIO()):
        code = fixture.main(args)
    output = Path(args.out)
    receipt_path = output / "RECEIPT.json"
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    receipt["inputs"].append({"path": str(framework), "sha256": framework_sha})
    receipt["inputsUnchanged"] = receipt["inputsUnchanged"] and sha(framework) == framework_sha
    receipt["fragments"]["view"] = {"sourceLine": text[:begin].count("\n") + 1,
        "sha256": hashlib.sha256(view.encode()).hexdigest()}
    receipt["boundaries"]["executed"] = "Actual view/open/close/suspend/detach, whole State/helpers; other compiled fixture methods not exercised"
    receipt["boundaries"]["ordering"] = "Caller holds Slot; reader verified BLOCKED in actual view; transition completes before Slot release; no sleeps"
    receipt["boundaries"]["replacement"] = "Direct map replacement boundary fixture; actual attach/HTTP not run"
    receipt_path.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print(json.dumps({"runId": args.run_id, "exit": code, "results": receipt["results"],
        "runnerSha256": receipt["runnerSha256"], "sourceSha256": receipt["inputs"][0]["sha256"],
        "inputsUnchanged": receipt["inputsUnchanged"]}))
    return code if receipt["inputsUnchanged"] else 2

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--service")
    parser.add_argument("--out", required=True)
    parser.add_argument("--run-id", required=True)
    sys.exit(main(parser.parse_args()))
