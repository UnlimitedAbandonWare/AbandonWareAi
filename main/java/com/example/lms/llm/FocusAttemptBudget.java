package com.example.lms.llm;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.llm.gateway.LlmResponseTerminalException;
import com.example.lms.service.chat.ChatRunExecutionContext;
import java.util.Set;
import java.util.concurrent.CancellationException;
import java.util.function.Supplier;

/** One Focus request: conservative admissions and concrete delegate invocations, never HTTP receipts. */
public final class FocusAttemptBudget {
    public static final int MAX_ATTEMPTS=2;
    private static final ThreadLocal<FocusAttemptBudget> CURRENT=new ThreadLocal<>();
    private static final ThreadLocal<ProviderScope> PROVIDER=new ThreadLocal<>();
    private int used,providers,apiFallbacks;
    private boolean published;
    private TimeBudget firstDeadline;
    private RuntimeException lastFailure;
    private String lastKind="none";
    private long invocationSequence,activeInvocation,searchFailureInvocation;
    private int searchFailureAdmission;
    private String activeKind;
    private RuntimeException searchFailure;
    private FocusAttemptBudget(){observeDeadline();}
    public static FocusAttemptBudget current(){return CURRENT.get();}
    public static Scope open(){return bind(current()==null?new FocusAttemptBudget():current());}
    public static Scope bind(FocusAttemptBudget budget){var previous=current();if(budget==null)CURRENT.remove();else CURRENT.set(budget);return new Scope(previous);}
    public static boolean canStart(){var budget=current();return budget==null||budget.available();}
    public static <T> T call(String kind,Supplier<T> operation){
        var budget=current();if(budget!=null)budget.requireAttempt(kind);
        long invocation=budget==null?0:budget.beginInvocation(kind);
        try{T result=operation.get();if(budget!=null)synchronized(budget){budget.clearSearchProof();}return result;}
        catch(RuntimeException failure){if(budget!=null)synchronized(budget){budget.lastFailure=failure;if(budget.searchFailure!=failure||budget.searchFailureInvocation!=invocation)budget.clearSearchProof();}throw failure;}
        finally{if(budget!=null)synchronized(budget){if(budget.activeInvocation==invocation){budget.activeInvocation=0;budget.activeKind=null;}}}
    }
    private synchronized long beginInvocation(String kind){clearSearchProof();activeKind=kind;return activeInvocation=++invocationSequence;}
    private void clearSearchProof(){searchFailure=null;searchFailureInvocation=0;searchFailureAdmission=0;}
    /** Only a real search boundary inside the current admitted workflow can attest its failure. */
    public static <T> T searchCall(Supplier<T> operation){
        var budget=current();if(budget==null)return operation.get();
        final long invocation;final int admission;final boolean eligible;
        synchronized(budget){
            budget.clearSearchProof();invocation=budget.activeInvocation;admission=budget.used;
            eligible=invocation!=0&&invocation==budget.invocationSequence&&budget.providers==0&&!budget.published
                &&Set.of("workflow","search_off","text_only").contains(budget.activeKind==null?"":budget.activeKind);
        }
        try{return operation.get();}
        catch(RuntimeException failure){
            synchronized(budget){if(eligible&&budget.activeInvocation==invocation&&budget.invocationSequence==invocation
                    &&budget.used==admission&&budget.providers==0&&!budget.published){
                budget.searchFailure=failure;budget.searchFailureInvocation=invocation;budget.searchFailureAdmission=admission;
            }}
            throw failure;
        }
    }
    /** Failure identity, current admission, actual search stage and zero model entries must agree. */
    public static boolean searchRecoveryProven(Throwable failure){
        var budget=current();if(budget==null)return false;
        synchronized(budget){return failure!=null&&budget.searchFailure==failure&&budget.lastFailure==failure
            &&budget.searchFailureInvocation!=0&&budget.searchFailureInvocation==budget.invocationSequence
            &&budget.searchFailureAdmission==budget.used&&budget.providers==0&&budget.live();}
    }
    public synchronized void observeDeadline(){var deadline=TimeBudgetContext.get();if(firstDeadline==null&&deadline!=null)firstDeadline=deadline;}
    private synchronized boolean live(){
        observeDeadline();var deadline=TimeBudgetContext.get();
        return !Thread.currentThread().isInterrupted()&&!published
            &&(firstDeadline==null||firstDeadline.remainingMillis()>=2000)
            &&(deadline==null||deadline.remainingMillis()>=2000);
    }
    private synchronized boolean available(){return live()&&used<MAX_ATTEMPTS&&providers<MAX_ATTEMPTS;}
    public synchronized boolean tryAcquire(String kind){
        if(!available()||"api_fallback".equals(kind)&&apiFallbacks>=1)return false;
        clearSearchProof();used++;if("api_fallback".equals(kind))apiFallbacks++;
        lastKind=switch(kind){case "workflow","search_off","text_only","photo","output_continuation","api_fallback","provider_fallback","photo_fallback"->kind;default->"other";};return true;
    }
    public synchronized void requireAttempt(String kind){
        ChatRunExecutionContext.throwIfCancelled();
        if(tryAcquire(kind))return;
        if(Thread.currentThread().isInterrupted()||published)throw new CancellationException("focus_attempt_cancelled");
        if(lastFailure!=null)throw lastFailure;
        if(used<MAX_ATTEMPTS&&providers<MAX_ATTEMPTS)throw new CancellationException("focus_budget_exhausted");
        throw new IllegalStateException("focus_attempt_budget_exhausted");
    }
    /** Scope marks one concrete model call; nested wrapper forwarding reuses the same charge. */
    public static ProviderScope providerScope(boolean additional){
        var budget=current();if(budget==null)return null;
        ChatRunExecutionContext.throwIfCancelled();
        var previous=PROVIDER.get();
        if(additional||previous==null||previous.budget!=budget)synchronized(budget){
            if(!budget.live()||budget.providers>=MAX_ATTEMPTS)throw new CancellationException("focus_attempt_budget_exhausted");
            budget.clearSearchProof();budget.providers++;
        }
        var scope=new ProviderScope(budget,previous);PROVIDER.set(scope);return scope;
    }
    /** Absence of visible output alone is never proof that execution did not start. */
    public static boolean provenOutputFree(Throwable failure){
        var terminal=LlmResponseTerminalException.find(failure);
        return terminal!=null&&"failed".equals(terminal.status())&&terminal.incompleteReason()==null
            &&(terminal.partialText()==null||terminal.partialText().isBlank())
            &&Set.of("chatgpt_oauth_http_401","chatgpt_oauth_http_403","chatgpt_oauth_http_404","chatgpt_oauth_http_429",
                "chatgpt_oauth_credential_unavailable","chatgpt_oauth_refresh_failed","chatgpt_oauth_not_configured",
                "chatgpt_oauth_not_registered","chatgpt_oauth_usage_recheck_required").contains(terminal.reasonCode())
            &&terminal.metadata()!=null&&(terminal.metadata().tokenUsage()==null
                ||terminal.metadata().tokenUsage().outputTokenCount()==null||terminal.metadata().tokenUsage().outputTokenCount()==0);
    }
    public synchronized void markPublished(){published=true;clearSearchProof();}
    public synchronized int used(){return used;}
    public synchronized int providerAttempts(){return providers;}
    public synchronized int apiFallbackAttempts(){return apiFallbacks;}
    public synchronized String lastKind(){return lastKind;}
    public static final class ProviderScope implements AutoCloseable {
        private final FocusAttemptBudget budget;private final ProviderScope previous;
        private boolean closed;
        private ProviderScope(FocusAttemptBudget budget,ProviderScope previous){this.budget=budget;this.previous=previous;}
        @Override public void close(){if(closed)return;closed=true;if(previous==null)PROVIDER.remove();else PROVIDER.set(previous);}
    }
    public static final class Scope implements AutoCloseable {
        private final FocusAttemptBudget previous;private boolean closed;
        private Scope(FocusAttemptBudget previous){this.previous=previous;}
        @Override public void close(){if(closed)return;closed=true;if(previous==null)CURRENT.remove();else CURRENT.set(previous);}
    }
}
