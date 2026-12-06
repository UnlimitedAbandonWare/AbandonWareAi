package com.example.lms.service;

import com.example.lms.domain.AttachmentSource;
import com.example.lms.domain.ChatSession;
import com.example.lms.dto.AttachmentDto;
import com.example.lms.repository.AttachmentSourceRepository;
import com.example.lms.repository.ChatSessionRepository;
import com.example.lms.service.rag.graph.GeneralGraphScope;
import org.springframework.stereotype.Service;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import java.util.*;
import java.util.function.Function;

/** Uses the application transaction manager, including the graph authority's session-row lock. */
@Service
public class AttachmentSourceStore {
    private static final String LOCAL_DELETE_PENDING = "local_delete_pending";
    private final AttachmentSourceRepository rows;
    private final TransactionTemplate transactions;
    @Autowired private ChatSessionRepository sessions;
    public AttachmentSourceStore(AttachmentSourceRepository rows,PlatformTransactionManager manager){
        this.rows=rows;this.transactions=new TransactionTemplate(manager);
    }
    public record Snapshot(AttachmentDto dto,String ownerNamespace,String sessionId,String contentSha256,
            long sourceRevision,String parserVersion,long retainedAt,long expiresAt,long consentEpoch,
            String unitsJson,String textState,String graphState,String vectorState,String failureReason) {
        @Override public String toString(){return "AttachmentSourceSnapshot[redacted]";}
    }
    private static Snapshot snapshot(AttachmentSource row){
        return new Snapshot(new AttachmentDto(row.getId(),row.getOriginalName(),row.getSizeBytes(),row.getContentType(),row.getStorageLocator()),
            row.getOwnerNamespace(),row.getSessionId(),row.getContentSha256(),row.getSourceRevision(),row.getParserVersion(),
            row.getRetainedAt(),row.getExpiresAt(),row.getConsentEpoch(),row.getUnitsJson(),row.getTextState(),
            row.getGraphState(),row.getVectorState(),row.getFailureReason());
    }
    private static boolean live(AttachmentSource row){
        return row!=null&&!row.isTombstone()&&row.getExpiresAt()>System.currentTimeMillis();
    }
    public void create(AttachmentDto dto,String owner,String session,String digest,long retainedAt,long expiresAt){
        if(owner==null||!owner.matches("[a-f0-9]{64}")||digest==null||!digest.matches("[a-f0-9]{64}"))
            throw new IllegalArgumentException("attachment_source_identity_missing");
        transactions.executeWithoutResult(tx->{
            if (session != null) lockOwnedSession(session, owner).orElseThrow(
                    () -> new IllegalStateException("attachment_session_unavailable"));
            if(rows.existsById(dto.id()))throw new IllegalStateException("attachment_source_exists");
            var row=new AttachmentSource();row.setId(dto.id());row.setOwnerNamespace(owner);
            row.setSessionId(session == null ? null : canonicalSessionId(session));
            row.setOriginalName(dto.name());row.setContentType(dto.contentType());row.setStorageLocator(dto.url());
            row.setSizeBytes(dto.size());row.setContentSha256(digest);row.setRetainedAt(retainedAt);row.setExpiresAt(expiresAt);
            rows.saveAndFlush(row);
        });
    }
    public Optional<Snapshot> find(String id){
        if(id==null)return Optional.empty();
        return transactions.execute(tx->rows.findById(id).filter(AttachmentSourceStore::live).map(AttachmentSourceStore::snapshot));
    }
    public List<Snapshot> forSession(String session){
        return transactions.execute(tx->rows.findTop256BySessionIdAndTombstoneFalseOrderByRetainedAtAsc(session).stream()
            .filter(AttachmentSourceStore::live).map(AttachmentSourceStore::snapshot).toList());
    }
    public List<String> expiredIds(long now){
        return transactions.execute(tx->rows.findTop256ByTombstoneFalseAndExpiresAtLessThanEqual(now).stream().map(AttachmentSource::getId).toList());
    }
    public Optional<Snapshot> includingExpired(String id){
        return transactions.execute(tx->rows.findById(id).filter(r->!r.isTombstone()).map(AttachmentSourceStore::snapshot));
    }
    public Optional<Snapshot> deleted(String id){
        return transactions.execute(tx->rows.findById(id).filter(AttachmentSource::isTombstone).map(AttachmentSourceStore::snapshot));
    }
    public boolean bind(String id,String owner,String session){
        return Boolean.TRUE.equals(transactions.execute(tx->{
            Optional<String> target = lockOwnedSession(session, owner);
            if (target.isEmpty()) return false;
            var row=rows.findForUpdate(id).orElse(null);
            if(!live(row)||!row.getOwnerNamespace().equals(owner)
                    ||row.getSessionId()!=null&&!target.get().equals(canonicalSessionId(row.getSessionId())))return false;
            row.setSessionId(target.get());rows.saveAndFlush(row);return true;
        }));
    }

    private static String canonicalSessionId(String supplied) {
        if (supplied == null || supplied.length() > 128) return null;
        try {
            long parsed = Long.parseLong(supplied);
            return parsed > 0 ? Long.toString(parsed) : null;
        } catch (NumberFormatException invalid) {
            return null;
        }
    }

    static boolean sameSessionId(String first, String second) {
        String canonical = canonicalSessionId(first);
        return canonical != null && canonical.equals(canonicalSessionId(second));
    }

    private Optional<String> lockOwnedSession(String session, String owner) {
        String canonical = canonicalSessionId(session);
        if (canonical == null || owner == null) return Optional.empty();
        if (sessions == null) return Optional.of(canonical); // constructor-only storage fixtures
        return sessions.findByIdForUpdate(Long.valueOf(canonical))
                .filter(parent -> owner.equals(sessionOwner(parent)))
                .map(parent -> canonical);
    }

    private static String sessionOwner(ChatSession session) {
        String identity = session.getAdministrator() == null
                ? session.getOwnerKey() : session.getAdministrator().getUsername();
        if (identity == null || identity.isBlank()) return null;
        return (session.getAdministrator() == null ? AttachmentOwnerIdentity.forAnonymous(identity)
                : AttachmentOwnerIdentity.forAdministrator(identity)).hash();
    }

    /** The caller holds the conversation row lock in the history deletion transaction. */
    public void tombstoneLockedSession(ChatSession parent) {
        String owner = sessionOwner(parent);
        if (owner == null) return;
        String sessionId = parent.getId().toString();
        transactions.executeWithoutResult(tx -> {
            String cursor = "";
            List<AttachmentSourceRepository.BoundSource> page;
            do {
                page = rows.findTop256ByOwnerNamespaceAndSessionIdIsNotNullAndTombstoneFalseAndIdGreaterThanOrderByIdAsc(
                        owner, cursor);
                for (var source : page) {
                    if (!sessionId.equals(canonicalSessionId(source.getSessionId()))) continue;
                    rows.findForUpdate(source.getId())
                            .filter(row -> owner.equals(row.getOwnerNamespace())
                                    && sessionId.equals(canonicalSessionId(row.getSessionId())))
                            .ifPresent(row -> tombstoneRow(row, true));
                }
                if (!page.isEmpty()) cursor = page.get(page.size() - 1).getId();
            } while (page.size() == 256);
        });
    }

    public void tombstone(String id){
        transactions.executeWithoutResult(tx->rows.findForUpdate(id).ifPresent(row -> tombstoneRow(row, false)));
    }

    private void tombstoneRow(AttachmentSource row, boolean sessionDeleted) {
        if (row.isTombstone()) return;
        row.setTombstone(true);
        row.setSourceRevision(Math.addExact(row.getSourceRevision(), 1));
        row.setConsentEpoch(0);
        row.setUnitsJson(null);
        row.setTextState("DELETED");
        row.setGraphState("INVALIDATED");
        row.setVectorState("INVALIDATED");
        if (sessionDeleted) row.setFailureReason(LOCAL_DELETE_PENDING);
        rows.saveAndFlush(row);
    }

    public List<Snapshot> pendingLocalDeletes(String afterId) {
        return transactions.execute(tx -> rows
                .findTop256ByTombstoneTrueAndFailureReasonAndIdGreaterThanOrderByIdAsc(LOCAL_DELETE_PENDING, afterId)
                .stream().map(AttachmentSourceStore::snapshot).toList());
    }

    public void completeLocalDelete(String id, long revision) {
        transactions.executeWithoutResult(tx -> rows.findForUpdate(id).ifPresent(row -> {
            if (row.isTombstone() && row.getSourceRevision() == revision
                    && LOCAL_DELETE_PENDING.equals(row.getFailureReason())) {
                row.setFailureReason("");
                rows.saveAndFlush(row);
            }
        }));
    }
    /** A worker must present the exact revision it read; deletion and newer extractions win. */
    public Optional<Snapshot> recordText(String id,long expectedRevision,String digest,String parser,String unitsJson,String state){
        if(unitsJson==null||unitsJson.length()>1_048_576)throw new IllegalArgumentException("attachment_units_budget");
        return transactions.execute(tx->{
            var row=rows.findForUpdate(id).orElse(null);
            if(!live(row)||row.getSourceRevision()!=expectedRevision||!row.getContentSha256().equals(digest))return Optional.empty();
            if(!Objects.equals(row.getUnitsJson(),unitsJson)||!Objects.equals(row.getParserVersion(),parser)){
                row.setSourceRevision(Math.addExact(row.getSourceRevision(),1));row.setConsentEpoch(0);
                row.setUnitsJson(unitsJson);row.setParserVersion(parser);row.setTextState(state);
                row.setGraphState("NOT_INDEXED");row.setVectorState("NOT_INDEXED");row.setFailureReason("");
                rows.saveAndFlush(row);
            }
            return Optional.of(snapshot(row));
        });
    }
    public boolean grant(GeneralGraphScope scope,String id,long revision){
        return Boolean.TRUE.equals(transactions.execute(tx->{
            var row=rows.findForUpdate(id).orElse(null);
            if(!matches(scope,row)||row.getSourceRevision()!=revision||row.getUnitsJson()==null)return false;
            if (row.getConsentEpoch() != scope.consentEpoch()) {
                row.setGraphState("NOT_INDEXED");
                row.setVectorState("NOT_INDEXED");
                row.setFailureReason("");
            }
            row.setConsentEpoch(scope.consentEpoch());rows.saveAndFlush(row);return true;
        }));
    }
    private static boolean matches(GeneralGraphScope scope,AttachmentSource row){
        return live(row)&&scope!=null&&scope.memoryEnabled()&&scope.ownerNamespace().equals(row.getOwnerNamespace())
            &&scope.matchesSession(row.getSessionId())&&scope.channel().equals(row.getChannel());
    }
    public <T> Optional<T> withCurrent(GeneralGraphScope scope,String id,long revision,Function<Snapshot,T> action){
        return transactions.execute(tx->{
            var row=rows.findForUpdate(id).orElse(null);
            if(!matches(scope,row)||row.getConsentEpoch()!=scope.consentEpoch()
                    ||row.getSourceRevision()!=revision||row.getUnitsJson()==null)return Optional.empty();
            return Optional.ofNullable(action.apply(snapshot(row)));
        });
    }
    public void recordIndex(GeneralGraphScope scope, String id, long revision,
                            String graph, String vector, String reason) {
        transactions.executeWithoutResult(tx->rows.findForUpdate(id).ifPresent(row->{
            if (!matches(scope, row) || row.getConsentEpoch() != scope.consentEpoch()
                    || row.getSourceRevision() != revision || row.getUnitsJson() == null) return;
            if (graph != null) row.setGraphState(graph);
            if (vector != null && !("QUEUED".equals(vector) && "READY".equals(row.getVectorState()))) {
                row.setVectorState(vector);
            }
            if (reason != null) row.setFailureReason(reason);
            rows.saveAndFlush(row);
        }));
    }
}
