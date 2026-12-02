package com.example.lms.service;

import java.io.*;
import java.nio.file.Path;
import java.time.Instant;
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
        "accessState",Set.of("fresh","refresh_due","expired","refresh_failed","unknown"),
        "directScopeState",Set.of("granted","missing","unknown"),
        "ownerState",Set.of("matched","mismatch","unknown"),
        "catalogState",Set.of("ready","missing","empty","account_mismatch","unreadable","invalid","unknown"),
        "requestedModelState",Set.of("available","unavailable","unselected","unknown"),
        "lastProviderOutcome",Set.of("success","callback_received","invalid_grant","invalid_client","unauthorized","forbidden","rate_limited","transient_error","unknown"));
    private static final Set<String> REASONS=Set.of("none","metadata_unknown","status_unobserved","owner_mismatch","scope_missing",
        "invalid_client","forbidden","unauthorized","rate_limited","invalid_grant","credential_missing","credential_invalid",
        "credential_unreadable","access_expired","access_refresh_due","access_refresh_failed","catalog_account_mismatch","catalog_missing","catalog_empty",
        "catalog_invalid","catalog_unreadable","model_unavailable","model_unselected","transient_error");
    private static final Set<String> ACTIONS=Set.of("none","check_status","open_connection_management","review_permissions","review_owner",
        "refresh_catalog","choose_model","review_client_configuration","review_access","wait","retry_later");
    private static final Set<String> EXPIRY_KEYS=Set.of("expires","expiresat","expiry","expiresatms","expiresatmillis","expiresatutc",
        "expiresatepochseconds","expiresatepochmillis","expiration","expirationtime","validuntil","accessexpiresat","accessexpiry",
        "accessexpiresatutc","accesstokenexpiresat","accesstokenexpiry","accesstokenexpiresatutc");
    private static final Set<String> REFRESH_FAILURE_WORDS=Set.of("failed","failure","refreshfailed");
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
            if(result.exitCode()!=0&&result.exitCode()!=2&&result.exitCode()!=3)cached=unknown();
            else if(bytes.length>MAX_BYTES)cached=result.exitCode()==3?sanitize(null,3):unknown();
            else {
                Map<?,?> decoded=null;
                try{decoded=decoder.decode(bytes);}
                catch(Exception decodeFailed){if(result.exitCode()!=3)throw decodeFailed;}
                cached=sanitize(decoded,result.exitCode());
            }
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
        return sanitize(input,0);
    }
    private static Map<String,Object> sanitize(Map<?,?> input,int exitCode) {
        if(input==null||!SCHEMA.equals(input.get("schemaVersion"))) {
            if(exitCode!=3)return unknown();
            Map<String,Object> failed=new LinkedHashMap<>(unknown());
            markAccessFailure(failed,"refresh_failed");
            return Collections.unmodifiableMap(failed);
        }
        Map<String,Object> value=new LinkedHashMap<>();value.put("schemaVersion",SCHEMA);
        AXES.keySet().stream().sorted().forEach(key->value.put(key,allowed(input.get(key),AXES.get(key),"unknown")));
        Object count=input.get("catalogCount");Long integer=count instanceof Byte||count instanceof Short||count instanceof Integer||count instanceof Long?((Number)count).longValue():null;
        value.put("catalogCount",integer!=null&&integer>=0&&integer<=Integer.MAX_VALUE?integer.intValue():null);
        value.put("readiness",allowed(input.get("readiness"),Set.of("ready","not_ready","unknown"),"unknown"));
        if (input.get("loginValidationAvailable") instanceof Boolean available)
            value.put("loginValidationAvailable", available);
        List<String> reasons=new ArrayList<>();if(input.get("reasonCodes") instanceof List<?> list)
            for(Object item:list){if(item instanceof String reason&&REASONS.contains(reason)&&!reasons.contains(reason))reasons.add(reason);if(reasons.size()>=32)break;}
        value.put("reasonCodes",List.copyOf(reasons));
        value.put("generationState",allowed(input.get("generationState"),Set.of("observed_success","observed_failure","unverified"),"unverified"));
        value.put("proofKind","metadata_only");
        Map<?,?> advice=input.get("recoveryAdvice") instanceof Map<?,?> map?map:Map.of();
        value.put("recoveryAdvice",Map.of("action",allowed(advice.get("action"),ACTIONS,"check_status"),
            "reasonCode",allowed(advice.get("reasonCode"),REASONS,"metadata_unknown"),"automatic",false));
        applyAccessMetadata(value,input,exitCode);
        return Collections.unmodifiableMap(value);
    }
    private static void applyAccessMetadata(Map<String,Object> value,Map<?,?> input,int exitCode) {
        String state=value.get("accessState") instanceof String text?text:"unknown";
        if(expired(input))state="expired";
        else if(exitCode==3||refreshFailed(input))state="refresh_failed";
        if("expired".equals(state)||"refresh_failed".equals(state))markAccessFailure(value,state);
    }
    private static void markAccessFailure(Map<String,Object> value,String state) {
        String reason="expired".equals(state)?"access_expired":"access_refresh_failed";
        value.put("accessState",state);value.put("readiness","not_ready");
        List<String> reasons=new ArrayList<>();
        if(value.get("reasonCodes") instanceof List<?> list)
            for(Object item:list){if(item instanceof String text&&REASONS.contains(text)&&!reasons.contains(text))reasons.add(text);if(reasons.size()>=31)break;}
        if(!reasons.contains(reason))reasons.add(reason);
        value.put("reasonCodes",List.copyOf(reasons));
        value.put("recoveryAdvice",Map.of("action","check_status","reasonCode",reason,"automatic",false));
    }
    private static boolean expired(Map<?,?> input) {
        Instant latest=null;
        for(Map.Entry<?,?> entry:input.entrySet()) {
            if(!(entry.getKey() instanceof String key)||!expiryKey(normalized(key)))continue;
            Instant instant=expiryInstant(entry.getValue());
            if(instant!=null&&(latest==null||instant.isAfter(latest)))latest=instant;
        }
        return latest!=null&&!latest.isAfter(Instant.now());
    }
    private static boolean expiryKey(String key) {
        return EXPIRY_KEYS.contains(key);
    }
    private static Instant expiryInstant(Object value) {
        if(value instanceof Number number)return epochInstant(number.doubleValue());
        if(!(value instanceof String text))return null;
        String trimmed=text.trim();if(trimmed.isEmpty())return null;
        try{return Instant.parse(trimmed);}catch(java.time.format.DateTimeParseException ignored){}
        try{return java.time.OffsetDateTime.parse(trimmed).toInstant();}catch(java.time.format.DateTimeParseException ignored){}
        try{return epochInstant(Double.parseDouble(trimmed));}catch(NumberFormatException invalid){return null;}
    }
    private static Instant epochInstant(double raw) {
        if(!Double.isFinite(raw)||raw<0||raw>10_000_000_000_000.0)return null;
        long millis=raw>=100_000_000_000.0?(long)raw:(long)(raw*1000.0);
        try{return Instant.ofEpochMilli(millis);}catch(RuntimeException invalid){return null;}
    }
    private static boolean refreshFailed(Map<?,?> input) {
        for(Map.Entry<?,?> entry:input.entrySet()) {
            if(!(entry.getKey() instanceof String key))continue;
            String keyName=normalized(key);Object value=entry.getValue();
            if("refreshfailed".equals(keyName)&&(Boolean.TRUE.equals(value)||"true".equals(String.valueOf(value))))return true;
            boolean refreshKey=keyName.startsWith("refresh")||keyName.startsWith("lastrefresh");
            if(refreshKey&&(keyName.endsWith("state")||keyName.endsWith("status")||keyName.endsWith("outcome"))
                &&value instanceof String text&&REFRESH_FAILURE_WORDS.contains(normalized(text)))return true;
            if((keyName.equals("statuscode")||keyName.equals("httpstatus")||keyName.equals("httpstatuscode")
                ||(refreshKey&&(keyName.endsWith("status")||keyName.endsWith("statuscode")||keyName.endsWith("httpstatus")||keyName.endsWith("httpstatuscode"))))
                &&failureStatus(value))return true;
        }
        return false;
    }
    private static boolean failureStatus(Object value) {
        int code;
        if(value instanceof Number number)code=number.intValue();
        else if(value instanceof String text) {
            try{code=Integer.parseInt(text.trim());}catch(NumberFormatException invalid){return false;}
        } else return false;
        return code>=400&&code<=599;
    }
    private static String normalized(String key) {
        return key.toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9]","");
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
