package com.example.lms.assist;

import org.junit.jupiter.api.Test;
import java.time.*;
import java.util.Map;
import static org.junit.jupiter.api.Assertions.*;

class DisplayRelayProcessingTest {
    static final String A="a".repeat(32),L="c".repeat(32);
    @Test void pollCarriesProducerProcessingFlagIntoEvent(){
        var relay=new DisplayRelay(Clock.systemUTC());
        relay.activate("live","owner-a",A,"assist-a");
        assertFalse(relay.poll("live",L).processing());
        var busy=relay.poll("live",L,null,false,Map.of(),true);
        assertTrue(busy.processing());
        assertFalse(relay.poll("live",L,null,false,Map.of(),false).processing());
    }
}
