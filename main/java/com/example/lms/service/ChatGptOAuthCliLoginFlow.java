package com.example.lms.service;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.nio.file.attribute.BasicFileAttributes;
import java.security.*;
import java.time.Duration;
import java.util.*;
import java.util.concurrent.*;
import java.util.function.Predicate;
import static com.example.lms.service.ChatGptOAuthRecoveryOperations.*;

/** Fixed existing-CLI adapter candidate. Deliberately has no component/bean/default activation. */
public final class ChatGptOAuthCliLoginFlow implements ExistingLoginFlow, AutoCloseable {
    /** Deployment-reviewed server values only. Never construct this record from an HTTP request. */
    public record ReviewedInstallation(Path root,Path python,String pythonSha256,String cliSha256,String redactionSha256) {
        public ReviewedInstallation {
            if(root==null||python==null||!root.isAbsolute()||!python.isAbsolute())throw unavailable();
            root=root.normalize();python=python.normalize();
            for(String value:List.of(pythonSha256,cliSha256,redactionSha256))
                if(!value.matches("[0-9a-f]{64}"))throw unavailable();
        }
        @Override public String toString(){return "ReviewedInstallation[redacted]";}
    }
    /** Explicit server bootstrap capability, never auto-bound from HTTP/settings/principal alone. */
    public record ApprovedManagementBinding(ReviewedInstallation installation,String actorHash) {
        public ApprovedManagementBinding {
            Objects.requireNonNull(installation);if(actorHash==null||!actorHash.matches("[0-9a-f]{64}"))throw unavailable();
        }
        @Override public String toString(){return "ApprovedManagementBinding[redacted]";}
    }
    public enum Command { LOGIN, STATUS, STORE_STAMP }
    private static final String TRUSTED_BOOTSTRAP="import runpy,sys; from pathlib import Path; script=Path(sys.argv[1]); sys.path.insert(0,str(script.parent)); sys.argv=sys.argv[1:]; runpy.run_path(str(script),run_name='__main__')";
    @FunctionalInterface interface Launcher { Process launch(List<String> command) throws IOException; }
    @FunctionalInterface interface StoreBoundary { StoreAccess acquire() throws Exception; }
    interface StoreAccess extends AutoCloseable {
        boolean pendingExists() throws IOException;
        default boolean credentialsUnchanged() throws IOException { return false; }
        void close() throws IOException;
    }
    private final ReviewedInstallation install;
    private final ApprovedManagementBinding binding;
    private final Predicate<String> registeredOwner;
    private final Predicate<Path> registeredStore;
    private final ChatGptOAuthConnectionStatus metadata;
    private final Launcher launcher;
    private final Duration deadline;
    private final StoreBoundary storeBoundary;
    private final ScheduledExecutorService watchdog=Executors.newSingleThreadScheduledExecutor(task->{
        Thread thread=new Thread(task,"oauth-login-process-deadline");thread.setDaemon(true);return thread;
    });
    private OwnedHandle active;
    private boolean closed;
    /** Construction alone enables no web endpoint; a reviewed bean registration is a separate step. */
    public static Optional<ChatGptOAuthCliLoginFlow> createIfApproved(ApprovedManagementBinding binding,
            Predicate<String> registeredOwner,Predicate<Path> registeredStore,ChatGptOAuthConnectionStatus.Decoder decoder) {
        if(binding==null||registeredOwner==null||registeredStore==null||decoder==null)return Optional.empty();
        try {
            if(!registeredOwner.test(binding.actorHash())||!registeredStore.test(binding.installation().root()))return Optional.empty();
        }catch(RuntimeException unavailable){return Optional.empty();}
        return Optional.of(new ChatGptOAuthCliLoginFlow(binding,registeredOwner,registeredStore,decoder));
    }
    private ChatGptOAuthCliLoginFlow(ApprovedManagementBinding binding,Predicate<String> owner,Predicate<Path> store,ChatGptOAuthConnectionStatus.Decoder decoder) {
        this(binding,owner,store,command->launchDiscarded(command,binding.installation().root()),Duration.ofSeconds(300),null,null,decoder);
    }
    ChatGptOAuthCliLoginFlow(ApprovedManagementBinding binding,Predicate<String> owner,Predicate<Path> store,
            Launcher launcher,Duration deadline,StoreBoundary boundary,ChatGptOAuthConnectionStatus metadata) {
        this(binding,owner,store,launcher,deadline,boundary,metadata,bytes->Map.of());
    }
    private ChatGptOAuthCliLoginFlow(ApprovedManagementBinding binding,Predicate<String> owner,Predicate<Path> store,
            Launcher launcher,Duration deadline,StoreBoundary boundary,ChatGptOAuthConnectionStatus metadata,ChatGptOAuthConnectionStatus.Decoder decoder) {
        this.binding=Objects.requireNonNull(binding);this.install=binding.installation();this.launcher=Objects.requireNonNull(launcher);
        this.registeredOwner=Objects.requireNonNull(owner);this.registeredStore=Objects.requireNonNull(store);
        if(deadline==null||deadline.isZero()||deadline.isNegative()||deadline.compareTo(Duration.ofSeconds(300))>0)
            throw unavailable();
        this.deadline=deadline;
        this.storeBoundary=boundary!=null?boundary:this::acquireStore;
        this.metadata=metadata!=null?metadata:new ChatGptOAuthConnectionStatus(install,this::verifyInstallation,decoder);
    }
    private static IllegalStateException unavailable(){return new IllegalStateException("existing_login_bridge_unavailable");}
    @Override public boolean canManage(Caller caller) {
        try{return caller!=null&&same(binding.actorHash(),caller.actorHash())
                &&registeredOwner.test(caller.actorHash())&&registeredStore.test(install.root());}
        catch(RuntimeException unavailable){return false;}
    }
    @Override public Map<String,Object> connectionStatus(Caller caller) {
        return canManage(caller)?metadata.read():ChatGptOAuthConnectionStatus.unknown();
    }
    @Override public synchronized Reason launchReadiness(Map<String,Object> status) {
        if (closed) return Reason.BRIDGE_UNAVAILABLE;
        try {
            verifyInstallation();
            if (pendingExists(install.root().resolve(".secrets/chatgpt_oauth_pending.json")))
                return Reason.PENDING_LOGIN_EXISTS;
            if (Boolean.FALSE.equals(status.get("loginValidationAvailable")))
                return Reason.LOGIN_DEPENDENCY_UNAVAILABLE;
            return Boolean.TRUE.equals(status.get("loginValidationAvailable"))
                    ? Reason.NONE : Reason.INSTALLATION_UNVERIFIED;
        } catch (Exception unavailable) {
            return Reason.INSTALLATION_UNVERIFIED;
        }
    }
    public static boolean storeMatches(Path root,Path credentials,Path catalog) {
        if(root==null||credentials==null||catalog==null)return false;
        Path fixed=root.toAbsolutePath().normalize();
        return credentials.toAbsolutePath().normalize().equals(fixed.resolve(".secrets/chatgpt_oauth_credentials.json"))
                &&catalog.toAbsolutePath().normalize().equals(fixed.resolve("data/agent-handoff/chatgpt-oauth/models.json"));
    }
    public static List<String> fixedCommand(ReviewedInstallation install,Command command) {
        List<String> result=new ArrayList<>(List.of(install.python().toString(),"-I","-u","-c",TRUSTED_BOOTSTRAP,
                install.root().resolve("scripts/chatgpt_oauth_flow.py").toString(),"--root",install.root().toString()));
        result.addAll(switch (command) {
            case LOGIN -> List.of("login", "--port", "1455", "--wait", "240", "--sync-models", "--managed");
            case STATUS -> List.of("status", "--json");
            case STORE_STAMP -> List.of("store-stamp");
        });
        return List.copyOf(result);
    }
    private static boolean same(String a,String b){return MessageDigest.isEqual(a.getBytes(java.nio.charset.StandardCharsets.US_ASCII),b.getBytes(java.nio.charset.StandardCharsets.US_ASCII));}
    @Override public synchronized Handle start(Caller caller,String operationId) throws Exception {
        if(closed||!canManage(caller)||!caller.canControlServerRunner())throw unavailable();
        try {if(!UUID.fromString(operationId).toString().equals(operationId))throw unavailable();}
        catch(RuntimeException invalid){throw unavailable();}
        if(active!=null&&!active.released)throw unavailable();
        StoreAccess lease=storeBoundary.acquire();
        try {
            if(lease.pendingExists())throw unavailable();
            List<String> command=fixedCommand(install,Command.LOGIN);
            Process process=Objects.requireNonNull(launcher.launch(command));
            active=new OwnedHandle(process,lease);
            try {active.timer=watchdog.schedule(active::expire,deadline.toMillis(),TimeUnit.MILLISECONDS);}
            catch(RuntimeException schedulerUnavailable){active.expire();}
            return active;
        } catch(Exception failed) {lease.close();throw unavailable();}
    }
    private StoreAccess acquireStore() throws Exception {
        verifyInstallation();
        return new StoreObservation(install.root().resolve(".secrets"), readStoreStamp());
    }
    private void verifyInstallation() throws Exception {
        if(!System.getProperty("os.name","").startsWith("Windows"))throw unavailable();
        plain(install.root(),true);plain(install.root().resolve(".secrets"),true);
        Path script=install.root().resolve("scripts/chatgpt_oauth_flow.py");
        Path redaction=install.root().resolve("scripts/log_redact.py");
        plain(script,false);plain(redaction,false);plain(install.python(),false);
        if(!same(install.cliSha256(),hash(script))||!same(install.pythonSha256(),hash(install.python()))
                ||!same(install.redactionSha256(),hash(redaction)))throw unavailable();
    }
    private static void plain(Path path,boolean directory) throws IOException {
        Path absolute=path.toAbsolutePath().normalize();
        // Resolve every component; reject links/junctions rather than follow a changed deployment root.
        if(!absolute.equals(absolute.toRealPath())||Files.isSymbolicLink(absolute))throw unavailable();
        BasicFileAttributes attrs=Files.readAttributes(absolute,BasicFileAttributes.class,LinkOption.NOFOLLOW_LINKS);
        if(directory?!attrs.isDirectory():!attrs.isRegularFile())throw unavailable();
    }
    private static String hash(Path path) throws Exception {
        MessageDigest digest=MessageDigest.getInstance("SHA-256");
        try(var stream=Files.newInputStream(path,LinkOption.NOFOLLOW_LINKS)) {
            byte[] buffer=new byte[8192];int count;while((count=stream.read(buffer))!=-1)digest.update(buffer,0,count);
        }
        return HexFormat.of().formatHex(digest.digest());
    }
    private static boolean pendingExists(Path path) throws IOException {
        try {Files.readAttributes(path,BasicFileAttributes.class,LinkOption.NOFOLLOW_LINKS);return true;}
        catch(NoSuchFileException absent){return false;}
    }
    static Process launchDiscarded(List<String> command,Path root) throws IOException {
        Process process=new ProcessBuilder(command).directory(root.toFile())
                .redirectOutput(ProcessBuilder.Redirect.DISCARD).redirectError(ProcessBuilder.Redirect.DISCARD).start();
        try {process.getOutputStream().close();}catch(IOException ignored) { /* never send stdin */ }
        return process;
    }
    private String readStoreStamp() throws Exception {
        var result = ChatGptOAuthConnectionStatus.runBounded(fixedCommand(install, Command.STORE_STAMP), install.root());
        String stamp = new String(result.output(), StandardCharsets.US_ASCII).strip();
        if (result.exitCode() != 0 || !stamp.matches("missing|v1:[0-9a-f]{64}")) throw unavailable();
        return stamp;
    }
    /** Use the same file identity as the guarded Python writer. Java's Windows fileKey can be null. */
    private final class StoreObservation implements StoreAccess {
        private final Path pending;
        private final String before;
        StoreObservation(Path directory, String before) {
            pending = directory.resolve("chatgpt_oauth_pending.json");
            this.before = before;
        }
        public boolean pendingExists() throws IOException { return ChatGptOAuthCliLoginFlow.pendingExists(pending); }
        public boolean credentialsUnchanged() throws IOException {
            try {
                verifyInstallation();
                return before.equals(readStoreStamp());
            } catch (Exception unobserved) {
                throw new IOException("credential_file_identity_unavailable");
            }
        }
        public void close() {}
    }
    private final class OwnedHandle implements Handle {
        final Process process;final StoreAccess lease;
        ScheduledFuture<?> timer;
        volatile boolean released;
        boolean expired,cancelled;
        Progress terminal;
        OwnedHandle(Process process,StoreAccess lease){this.process=process;this.lease=lease;}
        @Override public synchronized Progress poll() throws Exception {
            if(terminal!=null)return terminal;
            if(expired||cancelled)throw unavailable();
            if(process.isAlive())return new Progress(Phase.WAITING_FOR_USER,Reason.NONE);
            // Exit0 is proof only for the pinned existing CLI: save+pending clear precede return0.
            // Never inspect a credential, authorize URL, raw stdout, or callback response.
            if(lease.pendingExists())throw unavailable();
            terminal = switch (process.exitValue()) {
                case 0 -> new Progress(Phase.CREDENTIALS_STORED, Reason.NONE);
                case 6 -> new Progress(Phase.FAILED, Reason.BROWSER_OPEN_FAILED);
                case 7 -> new Progress(Phase.FAILED, Reason.LOGIN_DEPENDENCY_UNAVAILABLE);
                case 8 -> new Progress(Phase.FAILED, Reason.CALLBACK_PORT_UNAVAILABLE);
                case 9 -> new Progress(Phase.TIMED_OUT, Reason.TIMED_OUT);
                default -> new Progress(Phase.FAILED, Reason.LOGIN_FAILED);
            };
            release();return terminal;
        }
        @Override public synchronized boolean confirmedStopped() {
            if (process.isAlive()) return false;
            if (!released) {
                try { release(); } catch (IOException ignored) { /* liveness is already proven */ }
            }
            return true;
        }
        @Override public synchronized boolean cancel() {
            if(terminal!=null)return terminal.phase()!=Phase.CREDENTIALS_STORED;
            // A successful child may have stored credentials already; never claim cancellation undid it.
            try {
                if (!process.isAlive()) return poll().phase() != Phase.CREDENTIALS_STORED;
                process.destroyForcibly();
                if (!process.waitFor(1, TimeUnit.SECONDS) || process.exitValue() == 0 || lease.pendingExists()
                        || !lease.credentialsUnchanged()) return false;
                cancelled = true;
                release();
                return true;
            } catch (Exception unknown) {
                return false;
            }
        }
        synchronized void expire() {
            if (cancel()) {
                if (terminal == null) terminal = new Progress(Phase.TIMED_OUT, Reason.TIMED_OUT);
            } else if (terminal == null) expired = true;
        }
        private void release() throws IOException {
            if(timer!=null)timer.cancel(false);
            lease.close();released=true;
        }
    }
    @Override public synchronized void close() {
        closed=true;if(active!=null)active.cancel();watchdog.shutdownNow();
        // Unconfirmed pending retains its lease until process/application teardown; never delete it.
    }
}
