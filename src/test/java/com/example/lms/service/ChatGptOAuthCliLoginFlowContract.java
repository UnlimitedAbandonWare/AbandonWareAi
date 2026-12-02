package com.example.lms.service;

import java.io.*;
import java.nio.channels.*;
import java.nio.file.*;
import java.security.MessageDigest;
import java.time.Duration;
import java.util.*;
import java.util.concurrent.TimeUnit;

/** Offline executable contract; only TempDir synthetic files/children, never the OAuth CLI. */
public final class ChatGptOAuthCliLoginFlowContract {
    static final String OWNER="1".repeat(64), ACTOR="2".repeat(64);
    static final ChatGptOAuthRecoveryOperations.Caller CALLER=
            new ChatGptOAuthRecoveryOperations.Caller(OWNER,ACTOR,true);
    static int passed;
    static String python;
    static void check(boolean value,String message) { if(!value)throw new AssertionError(message); }
    static void reject(Throwing task) throws Exception {
        try { task.run(); } catch(Exception expected) { return; }
        throw new AssertionError("expected fail-closed rejection");
    }
    interface Throwing { void run() throws Exception; }
    static void test(String name,Throwing task) throws Exception {
        task.run();passed++;System.out.println("PASS "+name);
    }
    static String hash(Path p) throws Exception {
        return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(Files.readAllBytes(p)));
    }
    static final class FakeChild extends Process {
        boolean alive=true;int exit=1, reads;
        void finish(int value){alive=false;exit=value;}
        public OutputStream getOutputStream(){return OutputStream.nullOutputStream();}
        public InputStream getInputStream(){reads++;throw new AssertionError("stdout must never be read");}
        public InputStream getErrorStream(){reads++;throw new AssertionError("stderr must never be read");}
        public int waitFor(){alive=false;return exit;}
        public boolean waitFor(long value,TimeUnit unit){return !alive;}
        public int exitValue(){if(alive)throw new IllegalThreadStateException();return exit;}
        public void destroy(){alive=false;}
        public Process destroyForcibly(){alive=false;return this;}
        public boolean isAlive(){return alive;}
    }
    static final class Fixture implements AutoCloseable {
        final Path root=Files.createTempDirectory("oauth03-process-contract-").toRealPath();
        final Path script=root.resolve("scripts/chatgpt_oauth_flow.py"),exe=Path.of(System.getProperty("java.home"),"bin/java.exe");
        final FakeChild child=new FakeChild();int starts;List<String> command;
        final ChatGptOAuthCliLoginFlow flow;
        Fixture() throws Exception {
            Files.createDirectories(root.resolve("scripts"));Files.createDirectories(root.resolve(".secrets"));
            Files.writeString(script,"# synthetic CLI fixture, never executed\n");
            Path redaction=root.resolve("scripts/log_redact.py");Files.writeString(redaction,"# synthetic dependency fixture\n");
            var install=new ChatGptOAuthCliLoginFlow.ReviewedInstallation(root,exe,hash(exe),hash(script),hash(redaction));
            flow=new ChatGptOAuthCliLoginFlow(new ChatGptOAuthCliLoginFlow.ApprovedManagementBinding(install,ACTOR),
                    hash->hash.equals(ACTOR),path->path.equals(root),spec->{starts++;command=spec;return child;},Duration.ofSeconds(2),null,null);
        }
        ChatGptOAuthRecoveryOperations.Handle start() throws Exception {return flow.start(CALLER,UUID.randomUUID().toString());}
        public void close(){flow.close();}
    }
    public static void main(String[] args) throws Exception {
        if(args.length>0&&args[0].equals("child")) {
            System.out.println("synthetic-private-output-must-be-discarded");
            System.err.println("synthetic-private-error-must-be-discarded");return;
        }
        python=args.length>0?args[0]:null;
        test("foreign owner and non-desktop cannot launch",()->{
            try(var f=new Fixture()) {
                reject(()->f.flow.start(new ChatGptOAuthRecoveryOperations.Caller("3".repeat(64),"4".repeat(64),true),UUID.randomUUID().toString()));
                reject(()->f.flow.start(new ChatGptOAuthRecoveryOperations.Caller(OWNER,ACTOR,false),UUID.randomUUID().toString()));
                check(f.starts==0,"unauthorized process");
            }
        });
        test("fixed argv and no output parsing",()->{
            try(var f=new Fixture()) {
                var h=f.start();check(f.command.subList(0,4).equals(List.of(f.exe.toString(),"-I","-u","-c"))
                        && f.command.get(4).contains("sys.path.insert(0,str(script.parent))")
                        && f.command.subList(5,f.command.size()).equals(List.of(f.script.toString(),"--root",f.root.toString(),"login","--port","1455","--wait","240")),"fixed command changed");
                check(h.poll().phase()==ChatGptOAuthRecoveryOperations.Phase.WAITING_FOR_USER,"running is not stored");
                f.child.finish(0);check(h.poll().phase()==ChatGptOAuthRecoveryOperations.Phase.CREDENTIALS_STORED,"stored proof");
                check(f.child.reads==0,"output leak");
            }
        });
        test("preexisting pending never overwritten",()->{
            try(var f=new Fixture()) {Files.writeString(f.root.resolve(".secrets/chatgpt_oauth_pending.json"),"synthetic");reject(f::start);check(f.starts==0,"pending overwrite");}
        });
        test("busy shared byte lock prevents start",()->{
            try(var f=new Fixture();var c=FileChannel.open(f.root.resolve(".secrets/chatgpt_oauth_refresh.lock"),StandardOpenOption.CREATE,StandardOpenOption.WRITE);var l=c.lock(0,1,false)) {
                reject(f::start);check(f.starts==0,"busy process start");
            }
        });
        test("duplicate direct adapter start cannot spawn",()->{
            try(var f=new Fixture()){f.start();reject(f::start);check(f.starts==1,"duplicate start");}
        });
        test("nonzero exit with absent pending is failed",()->{
            try(var f=new Fixture()){var h=f.start();f.child.finish(5);check(h.poll().phase()==ChatGptOAuthRecoveryOperations.Phase.FAILED,"error mapped to connected");}
        });
        test("uncertain pending preserves lock and prevents replacement",()->{
            try(var f=new Fixture()) {
                var h=f.start();Files.writeString(f.root.resolve(".secrets/chatgpt_oauth_pending.json"),"synthetic");f.child.finish(5);
                reject(h::poll);reject(f::start);check(!h.cancel(),"pending cancellation cannot be confirmed");
            }
        });
        test("cancel stops only owned child without credential deletion",()->{
            try(var f=new Fixture()) {
                Path marker=f.root.resolve(".secrets/chatgpt_oauth_credentials.json");Files.writeString(marker,"synthetic-do-not-read");
                var h=f.start();check(h.cancel(),"child cancellation");check(!f.child.alive,"still alive");
                check(Files.exists(marker),"credential deleted");check(f.child.reads==0,"output read");
            }
        });
        test("watchdog stops child without HTTP polling or retry",()->{
            try(var f=new Fixture()){f.start();long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(4);while(f.child.alive&&System.nanoTime()<deadline)Thread.sleep(20);check(!f.child.alive&&f.starts==1,"watchdog/replay");}
        });
        test("source pin rejects changed CLI",()->{
            try(var f=new Fixture()){Files.writeString(f.script,"changed");reject(f::start);check(f.starts==0,"unreviewed source started");}
        });
        test("production launch primitive discards synthetic child streams",()->{
            String exe=Path.of(System.getProperty("java.home"),"bin/java.exe").toString();
            Process p=ChatGptOAuthCliLoginFlow.launchDiscarded(List.of(exe,"-cp",System.getProperty("java.class.path"),ChatGptOAuthCliLoginFlowContract.class.getName(),"child"),Path.of(System.getProperty("java.io.tmpdir")));
            check(p.waitFor(5,TimeUnit.SECONDS)&&p.exitValue()==0,"fixture child exit");check(p.getInputStream().read()==-1&&p.getErrorStream().read()==-1,"redirect not discarded");
        });
        test("Windows Java byte lock conflicts with Python msvcrt",()->{
            check(python!=null&&System.getProperty("os.name").startsWith("Windows"),"Windows Python fixture is required");
            try(var f=new Fixture()) {
                f.start();Path probe=Path.of(ChatGptOAuthCliLoginFlowContract.class.getProtectionDomain().getCodeSource().getLocation().toURI()).getParent().resolve("lock-probe.py");
                Process p=ChatGptOAuthCliLoginFlow.launchDiscarded(List.of(python,"-I",probe.toString(),f.root.resolve(".secrets/chatgpt_oauth_refresh.lock").toString()),f.root);
                check(p.waitFor(5,TimeUnit.SECONDS)&&p.exitValue()==0,"cross-language lock did not conflict");
            }
        });
        System.out.println("RESULT PASS="+passed+" FAIL=0 SKIP=0");
    }
}
