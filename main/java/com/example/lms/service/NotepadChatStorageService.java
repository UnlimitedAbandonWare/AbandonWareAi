package com.example.lms.service;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.StandardOpenOption;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.Objects;
import java.util.concurrent.ConcurrentHashMap;

/**
 * 메모장(Notepad) 스타일 플랫 파일 대화 저장소.
 *
 * <p>H2 DB 저장과 병행하는 dual-write 미러다. 세션별
 * {@code session_{id}.txt}, 세션 인덱스 {@code SESSION_INDEX.md},
 * 전체 타임라인 {@code all_conversations.log}를 {@code data/chat-sessions/}
 * 아래에 원시 텍스트로 append한다. 파일 I/O 실패는 debug 로그만 남기고
 * 절대 호출자(웹 요청/DB 트랜잭션)로 전파되지 않는다(fail-soft).</p>
 */
@Service
public class NotepadChatStorageService {

    private static final Logger log = LoggerFactory.getLogger(NotepadChatStorageService.class);
    private static final DateTimeFormatter TS = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");
    private static final String SEP =
            "================================================================================";
    private static final String MSG_SEP =
            "--------------------------------------------------------------------------------";
    private static final int LOG_SUMMARY_MAX = 120;

    private final Path baseDir;
    /** 인덱스/전체로그 같은 공유 파일 쓰기 직렬화 */
    private final Object sharedLock = new Object();
    /** 세션 파일 단위 쓰기 직렬화 */
    private final ConcurrentHashMap<Long, Object> sessionLocks = new ConcurrentHashMap<>();

    public NotepadChatStorageService(
            @Value("${chat.notepad.base-dir:data/chat-sessions}") String baseDir) {
        this.baseDir = Paths.get(
                baseDir == null || baseDir.isBlank() ? "data/chat-sessions" : baseDir.trim());
    }

    /**
     * 세션 파일을 헤더와 함께 만들고 인덱스에 한 줄 등록한다.
     * 이미 파일이 있으면 헤더는 다시 쓰지 않는다(멱등).
     */
    public void initSessionFile(Long sessionId, String title, String ownerKey) {
        if (sessionId == null) {
            return;
        }
        try {
            Files.createDirectories(baseDir);
            Path sessionFile = sessionFile(sessionId);
            Object lock = sessionLocks.computeIfAbsent(sessionId, k -> new Object());
            boolean created;
            synchronized (lock) {
                created = !Files.exists(sessionFile);
                if (created) {
                    String header = SEP + "\n"
                            + "[SESSION ID]: " + sessionId + "\n"
                            + "[TITLE]: " + safe(title) + "\n"
                            + "[OWNER]: " + safe(ownerKey) + "\n"
                            + "[CREATED AT]: " + now() + "\n"
                            + SEP + "\n";
                    Files.writeString(sessionFile, header, StandardCharsets.UTF_8,
                            StandardOpenOption.CREATE, StandardOpenOption.APPEND);
                }
            }
            if (created) {
                appendIndexLine(sessionId, title);
            }
        } catch (Throwable t) {
            log.debug("[NotepadChat] initSessionFile suppressed errorType={}",
                    t.getClass().getSimpleName());
        }
    }

    /**
     * 세션 텍스트 파일 끝에 원시 메시지 블록을 append하고,
     * 전체 타임라인 로그에 한 줄 요약을 남긴다.
     * 세션 파일이 없으면 헤더부터 자동 생성한다.
     */
    public void appendMessage(Long sessionId, String role, String content) {
        if (sessionId == null) {
            return;
        }
        try {
            Files.createDirectories(baseDir);
            Path sessionFile = sessionFile(sessionId);
            if (!Files.exists(sessionFile)) {
                initSessionFile(sessionId, "(auto)", "");
            }
            String block = MSG_SEP + "\n"
                    + "[" + now() + "] [" + normalizeRole(role) + "]\n"
                    + safe(content) + "\n";
            Object lock = sessionLocks.computeIfAbsent(sessionId, k -> new Object());
            synchronized (lock) {
                Files.writeString(sessionFile, block, StandardCharsets.UTF_8,
                        StandardOpenOption.CREATE, StandardOpenOption.APPEND);
            }
            appendShared(allLogFile(),
                    "[" + now() + "] [session:" + sessionId + "] ["
                            + normalizeRole(role) + "] " + oneLine(content) + "\n");
        } catch (Throwable t) {
            log.debug("[NotepadChat] appendMessage suppressed errorType={}",
                    t.getClass().getSimpleName());
        }
    }

    private Path sessionFile(Long sessionId) {
        return baseDir.resolve("session_" + sessionId + ".txt");
    }

    private Path sessionIndexFile() {
        return baseDir.resolve("SESSION_INDEX.md");
    }

    private Path allLogFile() {
        return baseDir.resolve("all_conversations.log");
    }

    private void appendIndexLine(Long sessionId, String title) throws Exception {
        Path index = sessionIndexFile();
        String line;
        synchronized (sharedLock) {
            if (!Files.exists(index)) {
                Files.writeString(index,
                        "# Chat Session Index\n\n"
                                + "| created_at | session | title | file |\n"
                                + "|---|---|---|---|\n",
                        StandardCharsets.UTF_8,
                        StandardOpenOption.CREATE, StandardOpenOption.APPEND);
            }
            line = "| " + now() + " | " + sessionId + " | "
                    + oneLine(title) + " | session_" + sessionId + ".txt |\n";
            Files.writeString(index, line, StandardCharsets.UTF_8,
                    StandardOpenOption.CREATE, StandardOpenOption.APPEND);
        }
    }

    private void appendShared(Path file, String text) throws Exception {
        synchronized (sharedLock) {
            Files.writeString(file, text, StandardCharsets.UTF_8,
                    StandardOpenOption.CREATE, StandardOpenOption.APPEND);
        }
    }

    private static String now() {
        return LocalDateTime.now().format(TS);
    }

    private static String safe(String s) {
        return Objects.toString(s, "");
    }

    private static String normalizeRole(String role) {
        String r = Objects.toString(role, "").trim().toUpperCase(java.util.Locale.ROOT);
        return r.isEmpty() ? "UNKNOWN" : r;
    }

    /** 전체 로그 한 줄 요약용: 개행/연속 공백을 접고 최대 길이로 자른다. */
    private static String oneLine(String content) {
        String flat = Objects.toString(content, "")
                .replaceAll("\\s+", " ")
                .trim();
        return flat.length() > LOG_SUMMARY_MAX
                ? flat.substring(0, LOG_SUMMARY_MAX) + "..."
                : flat;
    }
}
