package com.example.lms.service;

import com.example.lms.dto.ChatRequestDto;
import com.example.lms.service.guard.GuardContext;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;

class GuardContextAndChatServiceAlwaysSearchTest {

    @Test
    void dtoKeepsNullPreDefaultAndExposesPrimitiveGuard() {
        ChatRequestDto dto = new ChatRequestDto();
        assertNull(dto.getAlwaysSearchNaverBrave());
        assertFalse(dto.isAlwaysSearchNaverBrave());

        ChatRequestDto built = ChatRequestDto.builder().build();
        assertNull(built.getAlwaysSearchNaverBrave()); // S2: builder pre-default stays null
        assertFalse(built.isAlwaysSearchNaverBrave());

        dto.setAlwaysSearchNaverBrave(Boolean.TRUE);
        assertEquals(Boolean.TRUE, dto.getAlwaysSearchNaverBrave());
        assertTrue(dto.isAlwaysSearchNaverBrave());

        dto.setAlwaysSearchNaverBrave(Boolean.FALSE);
        assertEquals(Boolean.FALSE, dto.getAlwaysSearchNaverBrave());
        assertFalse(dto.isAlwaysSearchNaverBrave());

        ChatRequestDto roundTrip = dto.toBuilder().build();
        assertEquals(Boolean.FALSE, roundTrip.getAlwaysSearchNaverBrave());
    }

    @Test
    void guardContextCopyPropagatesFlag() {
        GuardContext ctx = new GuardContext();
        assertFalse(ctx.isAlwaysSearchNaverBrave());

        ctx.setAlwaysSearchNaverBrave(true);
        GuardContext copy = ctx.copy();
        assertTrue(copy.isAlwaysSearchNaverBrave());

        copy.setAlwaysSearchNaverBrave(false);
        assertTrue(ctx.isAlwaysSearchNaverBrave()); // copy is an independent instance
    }

    @Test
    void cacheKeyIsolatesAlwaysSearchNaverBrave() {
        ChatRequestDto base = ChatRequestDto.builder().message("hello").build();
        ChatRequestDto on = base.toBuilder().alwaysSearchNaverBrave(Boolean.TRUE).build();
        ChatRequestDto off = base.toBuilder().alwaysSearchNaverBrave(Boolean.FALSE).build();
        ChatRequestDto onAgain = base.toBuilder().alwaysSearchNaverBrave(Boolean.TRUE).build();

        String baseKey = ChatService.cacheKey(base);
        String onKey = ChatService.cacheKey(on);
        String offKey = ChatService.cacheKey(off);

        assertNotEquals(baseKey, onKey);
        assertNotEquals(baseKey, offKey);
        assertNotEquals(onKey, offKey);
        assertEquals(onKey, ChatService.cacheKey(onAgain)); // deterministic
    }
}
