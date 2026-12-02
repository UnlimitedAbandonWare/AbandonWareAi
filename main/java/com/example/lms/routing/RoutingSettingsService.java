package com.example.lms.routing;

import com.example.lms.domain.ConfigurationSetting;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.persistence.*;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionTemplate;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.HexFormat;
import java.util.Map;
import java.util.Objects;
import java.util.function.Consumer;
import java.util.function.Function;

@Service
public class RoutingSettingsService {
    public static final String KEY="CHAT_ROUTING_PROFILE_V1";
    private static final String CHANGE_KEY = KEY + "_LATEST_CHANGE";
    private static final ObjectMapper CHANGE_JSON = new ObjectMapper();

    public record State(long profileRevision,String profileHash,RoutingProfile profile) {}
    public enum ChangeReason { OPERATOR_UPDATE, UI_UPDATE, PROVIDER_RECOVERY, REGRESSION_MITIGATION, ROLLBACK }
    public record Change(State before, State after, ChangeReason reason, String changedAt) {}
    public record OperationsState(State current, Change latestChange) {}
    public static final class Conflict extends RuntimeException { public Conflict(){super("revision_conflict");} }
    @PersistenceContext private EntityManager entityManager;
    private final PlatformTransactionManager manager;
    public RoutingSettingsService(PlatformTransactionManager manager){this.manager=manager;}
    private TransactionTemplate transaction(boolean readOnly){
        var tx=new TransactionTemplate(manager);tx.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
        tx.setReadOnly(readOnly);tx.setTimeout(1);return tx;
    }
    public State read(){return transaction(true).execute(status->state(entityManager.find(ConfigurationSetting.class,KEY)));}

    public OperationsState readForOperations() {
        return transaction(true).execute(status -> {
            State current = state(entityManager.find(ConfigurationSetting.class, KEY));
            return new OperationsState(current, latestChange(current));
        });
    }
    private State state(ConfigurationSetting row){
        if(row==null)return new State(0,null,RoutingProfile.empty());
        var profile=RoutingProfile.parse(row.getSettingValue());
        return new State(profile.revision(),hash(profile),profile);
    }
    public State save(RoutingProfile requested, long revision, String expectedHash) {
        return save(requested, revision, expectedHash, ChangeReason.OPERATOR_UPDATE);
    }

    public State save(RoutingProfile requested, long revision, String expectedHash, ChangeReason reason) {
        if (reason == null || reason == ChangeReason.ROLLBACK) throw new IllegalArgumentException("invalid_change_reason");
        // Validate even callers that did not come through the MVC boundary.
        RoutingProfile valid = RoutingProfile.parse(requested.json());
        return write(revision, expectedHash, reason, current -> valid);
    }

    public State rollback(long revision, String expectedHash, Consumer<RoutingProfile> validator) {
        return write(revision, expectedHash, ChangeReason.ROLLBACK, current -> {
            Change change = latestChange(current);
            if (change == null || change.reason() == ChangeReason.ROLLBACK) throw new Conflict();
            RoutingProfile previous = RoutingProfile.parse(change.before().profile().json());
            if (previous.enabled()) validator.accept(previous);
            return previous;
        });
    }

    private State write(long revision, String expectedHash, ChangeReason reason,
                        Function<State, RoutingProfile> proposed) {
        final State committed;
        try {
            committed=transaction(false).execute(status->{
                var row=entityManager.find(ConfigurationSetting.class,KEY,LockModeType.PESSIMISTIC_WRITE,
                        Map.of("jakarta.persistence.lock.timeout",1000));
                var current=state(row);
                if(current.profileRevision()!=revision || !Objects.equals(current.profileHash(),expectedHash))throw new Conflict();
                var next = proposed.apply(current).atRevision(Math.addExact(revision, 1));
                State applied = new State(next.revision(), hash(next), next);
                if(row==null)entityManager.persist(new ConfigurationSetting(KEY,next.json()));
                else row.setSettingValue(next.json());
                recordChange(new Change(current, applied, reason, Instant.now().toString()));
                entityManager.flush();
                return applied;
            });
        } catch(RuntimeException e){
            if(e instanceof Conflict)throw e;
            // Only a unique-key race is a revision conflict. Other DB failures remain unavailable.
            for(Throwable cause=e;cause!=null;cause=cause.getCause())
                if(cause instanceof java.sql.SQLException sql && "23505".equals(sql.getSQLState()))throw new Conflict();
            throw e;
        }
        return Objects.requireNonNull(committed);
    }

    private Change latestChange(State current) {
        var row = entityManager.find(ConfigurationSetting.class, CHANGE_KEY);
        if (row == null) return null;
        try {
            Change change = CHANGE_JSON.readValue(row.getSettingValue(), Change.class);
            return current.equals(change.after()) ? change : null;
        } catch (JsonProcessingException unreadable) {
            throw new IllegalStateException("routing_change_unavailable", unreadable);
        }
    }

    private void recordChange(Change change) {
        try {
            String json = CHANGE_JSON.writeValueAsString(change);
            var row = entityManager.find(ConfigurationSetting.class, CHANGE_KEY);
            if (row == null) entityManager.persist(new ConfigurationSetting(CHANGE_KEY, json));
            else row.setSettingValue(json);
        } catch (JsonProcessingException encodingFailure) {
            throw new IllegalStateException("routing_change_unavailable", encodingFailure);
        }
    }
    private static String hash(RoutingProfile profile){
        try{return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(profile.json().getBytes(StandardCharsets.UTF_8)));}
        catch(Exception e){throw new IllegalStateException("routing_hash_unavailable");}
    }
}
