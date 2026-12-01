package com.example.lms.service;

import java.io.*;
import java.nio.file.Path;
import java.util.*;
import java.util.concurrent.*;

/** Allowlisted consumer of the existing core status JSON, never an auth/admission decision engine. */
public final class ChatGptOAuthConnectionStatus {
    public static final String SCHEMA="awx.chatgpt-oauth.connection-status.v1";
    private static final int MAX_BYTES=8192;
    @FunctionalInterface public interface Decoder { Map<?,?> decode(byte[] json) throws Exception; }
    @FunctionalInterface interface Verification { void verify() throws Exception; }
    @FunctionalInterface interface Runner { Result run(List<String> command,Path root) throws Exception; }
    record Result(int exitCode,byte[] output) {
        Result {output=output==null?new byte[0]:output.clone();}
        @Override public byte[] output(){return output.clone();}
    }
    private static final Map<String,Set<String>> AXES=Map.of(
        "credentialState",Set.of("present","missing","unreadable","invalid","unknown"),
        "accessState",Set.of("fresh","refresh_due","expired","unknown"),
        "directScopeState",Set.of("granted","missing","unknown"),
        "ownerState",Set.of("matched","mismatch","unknown"),
        "catalogState",Set.of("ready","missing","empty","account_mismatch","unreadable","invalid","unknown"),
        "requestedModelState",Set.of("available","unavailable","unselected","unknown"),
        "lastProviderOutcome",Set.of("success","callback_received","invalid_grant","invalid_client","unauthorized","forbidden","rate_limited","transient_error","unknown"));
    private static final Set<String> REASONS=Set.of("none","metadata_unknown","status_unobserved","owner_mismatch","scope_missing",
        "invalid_client","forbidden","unauthorized","rate_limited","invalid_grant","credential_missing","credential_invalid",
        "credential_unreadable","access_expired","access_refresh_due","catalog_account_mismatch","catalog_missing","catalog_empty",
        "catalog_invalid","catalog_unreadable","model_unavailable","model_unselected","transient_error");
    private static final Set<String> ACTIONS=Set.of("none","check_status","open_connection_management","review_permissions","review_owner",
        "refresh_catalog","choose_model","review_client_configuration","review_access","wait","retry_later");
    private final ChatGptOAuthCliLoginFlow.ReviewedInstallation install;
    private final Verification verification;
    private final Decoder decoder;
    private final Runner runner;
    private final Semaphore active=new Semaphore(1);
    private volatile Map<String,Object> cached=unknown();
    ChatGptOAuthConnectionStatus(ChatGptOAuthCliLoginFlow.ReviewedInstallation install,Verification verification,Decoder decoder) {
        this(install,verification,decoder,ChatGptOAuthConnectionStatus::runBounded);
    }
    ChatGptOAuthConnectionStatus(ChatGptOAuthCliLoginFlow.ReviewedInstallation install,Verification verification,Decoder decoder,Runner runner) {
        this.install=Objects.requireNonNull(install);this.verification=Objects.requireNonNull(verification);
        this.decoder=Objects.requireNonNull(decoder);this.runner=Objects.requireNonNull(runner);
    }
    public Map<String,Object> read() {
        if(!active.tryAcquire())return cached; // one active metadata process; never queue a retry
        try {
            verification.verify();
            Result result=runner.run(ChatGptOAuthCliLoginFlow.fixedCommand(install,ChatGptOAuthCliLoginFlow.Command.STATUS),install.root());
            byte[] bytes=result.output();
            if((result.exitCode()!=0&&result.exitCode()!=2)||bytes.length>MAX_BYTES)cached=unknown();
            else cached=sanitize(decoder.decode(bytes));
        } catch(Exception unavailable) {cached=unknown();}
        finally {active.release();}
        return cached;
    }
    private static String allowed(Object value,Set<String> values,String fallback) {
        return value instanceof String text&&values.contains(text)?text:fallback;
    }
    public static Map<String,Object> unknown() {
        Map<String,Object> value=new LinkedHashMap<>();value.put("schemaVersion",SCHEMA);
        AXES.keySet().stream().sorted().forEach(key->value.put(key,"unknown"));
        value.put("catalogCount",null);value.put("readiness","unknown");value.put("reasonCodes",List.of("metadata_unknown"));
        value.put("generationState","unverified");value.put("proofKind","metadata_only");
        value.put("recoveryAdvice",Map.of("action","check_status","reasonCode","metadata_unknown","automatic",false));
        return Collections.unmodifiableMap(value);
    }
    public static Map<String,Object> sanitize(Map<?,?> input) {
        if(input==null||!SCHEMA.equals(input.get("schemaVersion")))return unknown();
        Map<String,Object> value=new LinkedHashMap<>();value.put("schemaVersion",SCHEMA);
        AXES.keySet().stream().sorted().forEach(key->value.put(key,allowed(input.get(key),AXES.get(key),"unknown")));
        Object count=input.get("catalogCount");Long integer=count instanceof Byte||count instanceof Short||count instanceof Integer||count instanceof Long?((Number)count).longValue():null;
        value.put("catalogCount",integer!=null&&integer>=0&&integer<=Integer.MAX_VALUE?integer.intValue():null);
        value.put("readiness",allowed(input.get("readiness"),Set.of("ready","not_ready","unknown"),"unknown"));
        List<String> reasons=new ArrayList<>();if(input.get("reasonCodes") instanceof List<?> list)
            for(Object item:list){if(item instanceof String reason&&REASONS.contains(reason)&&!reasons.contains(reason))reasons.add(reason);if(reasons.size()>=32)break;}
        value.put("reasonCodes",List.copyOf(reasons));
        value.put("generationState",allowed(input.get("generationState"),Set.of("observed_success","observed_failure","unverified"),"unverified"));
        value.put("proofKind","metadata_only");
        Map<?,?> advice=input.get("recoveryAdvice") instanceof Map<?,?> map?map:Map.of();
        value.put("recoveryAdvice",Map.of("action",allowed(advice.get("action"),ACTIONS,"check_status"),
            "reasonCode",allowed(advice.get("reasonCode"),REASONS,"metadata_unknown"),"automatic",false));
        return Collections.unmodifiableMap(value);
    }
    static Result runBounded(List<String> command,Path root) throws Exception {
        Process process=new ProcessBuilder(command).directory(root.toFile()).redirectError(ProcessBuilder.Redirect.DISCARD).start();
        try{process.getOutputStream().close();}catch(IOException ignored){}
        ExecutorService reader=Executors.newSingleThreadExecutor(task->{Thread t=new Thread(task,"oauth-status-output");t.setDaemon(true);return t;});
        Future<byte[]> output=reader.submit(()->{
            try(InputStream stream=process.getInputStream();ByteArrayOutputStream bytes=new ByteArrayOutputStream()){
                byte[] buffer=new byte[1024];int count;while((count=stream.read(buffer))!=-1){if(bytes.size()+count>MAX_BYTES)throw new IOException("metadata_output_limit");bytes.write(buffer,0,count);}return bytes.toByteArray();
            }
        });
        try {
            if(!process.waitFor(3,TimeUnit.SECONDS))throw new IOException("metadata_timeout");
            return new Result(process.exitValue(),output.get(1,TimeUnit.SECONDS));
        } finally {
            if(process.isAlive())process.destroyForcibly();
            try{process.getInputStream().close();}catch(IOException ignored){}
            output.cancel(true);reader.shutdownNow();
        }
    }
}
