package com.example.lms.search;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;

class NoiseClipperHebiIdentityTest {

    private final NoiseClipper clipper = new NoiseClipper();

    @Test
    void clipsDefinitionalAndIdentityEndingsUniformlyWhilePreservingQualifiers() {
        assertEquals("Hebi", clipper.clip("Hebi가 뭐냐?"));
        assertEquals("Hebi", clipper.clip("Hebi가 뭐야?"));
        assertEquals("헤비", clipper.clip("헤비가 뭐야?"));
        assertEquals("헤비", clipper.clip("헤비가 누구냐?"));
        assertEquals("HEBI.", clipper.clip("HEBI"));
        assertEquals("Hebi", clipper.clip("Hebi 알려줘"));
        assertEquals("일본어 hebi 뜻", clipper.clip("일본어 hebi 뜻이 뭐야?"));
        assertEquals("나루토에서 Hebi", clipper.clip("나루토에서 Hebi가 뭐야?"));
    }
}
