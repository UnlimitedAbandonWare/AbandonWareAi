package com.example.lms.api;

import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;

import java.util.Map;

/**
 * Classified 500 for unclassified RuntimeExceptions escaping /api/chat/** endpoints.
 * Controller-local @ExceptionHandler methods (ModelSelectionException -> 503,
 * guard rejections, quota, body-invalid) resolve before any advice and are unchanged.
 * Ordered ahead of the global Throwable advice so the chat surface returns a
 * structured {status,reasonCode,message} body instead of an empty 500; the message
 * never carries exception text.
 */
@RestControllerAdvice(assignableTypes = ChatApiController.class)
@Order(Ordered.HIGHEST_PRECEDENCE)
final class ChatApiExceptionAdvice {

    @ExceptionHandler(NativeSyncChatRepresentation.NativeRejection.class)
    ResponseEntity<Map<String, Object>> nativeSyncRejected(NativeSyncChatRepresentation.NativeRejection failure) {
        return ResponseEntity.status(failure.getStatusCode()).contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("status", failure.getStatusCode().value(), "reasonCode", failure.getReason()));
    }

    @ExceptionHandler(RuntimeException.class)
    ResponseEntity<Map<String, Object>> chatApiInternalError(RuntimeException ignored) {
        return ResponseEntity.status(HttpStatus.INTERNAL_SERVER_ERROR)
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of(
                        "status", HttpStatus.INTERNAL_SERVER_ERROR.value(),
                        "reasonCode", "internal_error",
                        "message", "internal error"));
    }
}
