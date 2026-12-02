package com.example.lms.api.even;

import java.io.InputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Arrays;
import java.util.Base64;
import java.util.Map;
import java.util.concurrent.*;

/** Server-originated nonce protection only. Never decrypts client ciphertext. */
public final class WindowsDpapiChallengeProtector implements G2LocalOwnerTokenState.ChallengeProtector {
    static final String PURPOSE = "AbandonWareAI/EvenG2OwnerProof/v1";
    static final Path POWERSHELL = Path.of("C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe");
    private final ProtectionRunner runner;
    interface ProtectionRunner { byte[] run(byte[] nonce) throws Exception; }
    public WindowsDpapiChallengeProtector() { this(new PowerShellRunner()); }
    WindowsDpapiChallengeProtector(ProtectionRunner runner) { this.runner = java.util.Objects.requireNonNull(runner); }
    @Override public byte[] protect(byte[] privateNonce) {
        if (privateNonce == null || privateNonce.length != 32) throw new IllegalArgumentException("owner-proof-nonce-length");
        byte[] transientCopy = privateNonce.clone();
        try {
            byte[] blob = runner.run(transientCopy);
            if (blob == null || blob.length < 64 || blob.length > 4096 || Arrays.equals(blob, privateNonce))
                throw new ProtectionUnavailable();
            return blob.clone();
        } catch (Exception unavailable) {
            // Never attach the child stderr, nonce, ciphertext, or exception cause.
            throw new ProtectionUnavailable();
        } finally { Arrays.fill(transientCopy, (byte) 0); }
    }
    public static final class ProtectionUnavailable extends RuntimeException {
        ProtectionUnavailable() { super("owner-proof-protector-unavailable"); }
    }
    private static final class PowerShellRunner implements ProtectionRunner {
        private final Semaphore inFlight = new Semaphore(1);
        private static final String SCRIPT = """
            $ErrorActionPreference='Stop'
            try {
              Add-Type -AssemblyName System.Security
              $n=[Convert]::FromBase64String([Console]::In.ReadLine())
              if($n.Length -ne 32){exit 3}
              $e=[Text.Encoding]::UTF8.GetBytes('AbandonWareAI/EvenG2OwnerProof/v1')
              $b=[Security.Cryptography.ProtectedData]::Protect($n,$e,[Security.Cryptography.DataProtectionScope]::CurrentUser)
              [Array]::Clear($n,0,$n.Length)
              [Console]::Out.Write([Convert]::ToBase64String($b))
              exit 0
            } catch { [Console]::Error.Write('owner-proof-protector-failed'); exit 4 }
            """;
        @Override public byte[] run(byte[] nonce) throws Exception {
            if (!inFlight.tryAcquire()) throw new ProtectionUnavailable();
            Process child = null;
            ExecutorService readers = Executors.newFixedThreadPool(2, r -> { Thread t=new Thread(r,"g2-proof-child-reader");t.setDaemon(true);return t; });
            try {
                if (!System.getProperty("os.name", "").startsWith("Windows") || !Files.isRegularFile(POWERSHELL)) throw new ProtectionUnavailable();
                ProcessBuilder builder = new ProcessBuilder(POWERSHELL.toString(), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", SCRIPT);
                Map<String,String> environment=builder.environment();
                Map<String,String> original=Map.copyOf(environment); environment.clear();
                for(String key:new String[]{"SystemRoot","WINDIR","USERPROFILE","APPDATA","LOCALAPPDATA","TEMP","TMP","USERNAME","USERDOMAIN","COMPUTERNAME","OS","PROCESSOR_ARCHITECTURE"})
                    original.entrySet().stream().filter(e->e.getKey().equalsIgnoreCase(key)).findFirst().ifPresent(e->environment.put(e.getKey(),e.getValue()));
                child=builder.start(); final Process owned=child;
                Future<byte[]> stdout=readers.submit(()->bounded(owned.getInputStream(),8192));
                Future<byte[]> stderr=readers.submit(()->bounded(owned.getErrorStream(),1024));
                try(var input=child.getOutputStream()){ input.write(Base64.getEncoder().encode(nonce)); input.write('\n'); }
                if(!child.waitFor(5,TimeUnit.SECONDS)) throw new ProtectionUnavailable();
                byte[] out=stdout.get(1,TimeUnit.SECONDS); stderr.get(1,TimeUnit.SECONDS);
                if(child.exitValue()!=0) throw new ProtectionUnavailable();
                String encoded=new String(out,StandardCharsets.US_ASCII).trim();
                if(encoded.length()>8192 || !encoded.matches("[A-Za-z0-9+/]+={0,2}")) throw new ProtectionUnavailable();
                return Base64.getDecoder().decode(encoded);
            } finally {
                if(child!=null){
                    if(child.isAlive()){child.destroyForcibly();child.waitFor(1,TimeUnit.SECONDS);}
                    try{child.getInputStream().close();}catch(IOException ignored){}
                    try{child.getErrorStream().close();}catch(IOException ignored){}
                    try{child.getOutputStream().close();}catch(IOException ignored){}
                }
                readers.shutdownNow(); inFlight.release();
            }
        }
        private static byte[] bounded(InputStream stream,int max) throws IOException {
            byte[] bytes=stream.readNBytes(max+1); if(bytes.length>max) throw new IOException("owner-proof-child-output-limit"); return bytes;
        }
    }
}
