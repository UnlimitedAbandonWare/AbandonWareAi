package com.example.lms.assist;

import com.example.lms.api.PublicRequestBudgetGuard;
import com.fasterxml.jackson.databind.*;
import java.math.BigDecimal;
import java.nio.file.*;
import java.time.*;
import java.util.concurrent.*;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.test.util.ReflectionTestUtils;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;

/** Monetary numbers are synthetic KRW upper bounds, never provider prices or FX defaults. */
class NovaGuestMoneyBudgetTest {
    @TempDir Path dir;
    final ObjectMapper json=new ObjectMapper();
    ConversateSttBudget ledger(Instant now){return new ConversateSttBudget(json,false,"","verification","1","5",Clock.fixed(now,ZoneOffset.UTC));}
    JsonNode reserve(ConversateSttBudget ledger,String id,String amount,long seconds){
        Object value=ReflectionTestUtils.invokeMethod(ledger,"reserveGuestDaily",dir.resolve("guest.jsonl"),NovaFocusHistoryService.digest(id),new BigDecimal(amount),seconds);
        return json.valueToTree(value);
    }
    @Test void unpricedGuestIsRejectedBeforeQuotaOrAnswerExecution()throws Exception {
        try(var f=new NovaGuestWebTest.Fixture()){
            var guest=f.guest();ReflectionTestUtils.setField(f.ids,"budgets",new PublicRequestBudgetGuard());
            var response=f.post("/demo/nova/question",guest,"{\"requestId\":\"cost-unverified\",\"text\":\"synthetic question\"}").getResponse();
            assertEquals(503,response.getStatus());assertEquals("guest_cost_unverified",f.json.readTree(response.getContentAsString()).path("reasonCode").asText());
            assertEquals(0,f.ids.used(guest));assertFalse(f.focus.view(guest.owner(),guest.assistId,1).active());
            verifyNoInteractions(f.answer,f.history,f.memory);
        }
    }
    @Test void unverifiedWireCostWithConfiguredLedgerCannotReserveAnEstimatedPrice()throws Exception{
        var guard=new PublicRequestBudgetGuard();
        ReflectionTestUtils.setField(guard,"guestMoneyLedger",ledger(Instant.parse("2026-10-12T01:00:00Z")));
        ReflectionTestUtils.setField(guard,"guestDailyLedger",dir.resolve("guest.jsonl").toString());
        var denied=assertThrows(org.springframework.web.server.ResponseStatusException.class,()->guard.validateGuestMoney(NovaFocusHistoryService.digest("unverified-wire")));
        assertEquals(503,denied.getStatusCode().value());assertEquals("guest_cost_unverified",denied.getReason());
        assertFalse(Files.exists(dir.resolve("guest.jsonl")));
    }
    @Test void exactlyTenThousandKrwIsAllowedAndNextMicroWonIsRejectedWithoutMutation()throws Exception{
        var ledger=ledger(Instant.parse("2026-10-12T01:00:00Z"));
        assertEquals(6_000_000_000L,reserve(ledger,"a","6000",30).path("spentKrwMicros").asLong());
        assertEquals(10_000_000_000L,reserve(ledger,"b","4000",30).path("spentKrwMicros").asLong());
        byte[] before=Files.readAllBytes(dir.resolve("guest.jsonl"));
        assertThrows(RuntimeException.class,()->reserve(ledger,"c","0.000001",30));assertArrayEquals(before,Files.readAllBytes(dir.resolve("guest.jsonl")));
    }
    @ParameterizedTest @ValueSource(longs={10001,20000,Long.MAX_VALUE})
    void configuredBudgetCannotRaiseHumanDailyCeiling(long configured)throws Exception{
        var budget=ledger(Instant.parse("2026-10-12T01:00:00Z"));
        ReflectionTestUtils.setField(budget,"guestDailyBudgetKrw",configured);
        assertEquals(10_000_000_000L,reserve(budget,"ceiling","10000",30).path("spentKrwMicros").asLong());
        byte[] before=Files.readAllBytes(dir.resolve("guest.jsonl"));
        assertThrows(RuntimeException.class,()->reserve(budget,"excess","0.000001",30));
        assertArrayEquals(before,Files.readAllBytes(dir.resolve("guest.jsonl")));
    }
    @ParameterizedTest @ValueSource(longs={1,2500,9999})
    void lowerConfiguredBudgetRemainsEffective(long configured)throws Exception{
        var budget=ledger(Instant.parse("2026-10-12T01:00:00Z"));
        ReflectionTestUtils.setField(budget,"guestDailyBudgetKrw",configured);
        assertEquals(configured*1_000_000L,reserve(budget,"lower",Long.toString(configured),30).path("spentKrwMicros").asLong());
        assertThrows(RuntimeException.class,()->reserve(budget,"excess","0.000001",30));
    }
    @Test void restartAndDuplicateReservationKeepUnknownTimeoutCancelFailureCost()throws Exception{
        var now=Instant.parse("2026-10-12T01:00:00Z");reserve(ledger(now),"timeout","6000",30);
        var restarted=ledger(now);assertEquals(6_000_000_000L,reserve(restarted,"timeout","6000",30).path("spentKrwMicros").asLong());
        assertThrows(RuntimeException.class,()->reserve(restarted,"cancelled","4001",30));
        assertThrows(RuntimeException.class,()->reserve(restarted,"timeout","6001",30));
        assertEquals(10_000_000_000L,reserve(restarted,"failed","4000",30).path("spentKrwMicros").asLong());
    }
    @Test void concurrentInstancesCannotReservePastDailyCap()throws Exception{
        var now=Instant.parse("2026-10-12T01:00:00Z");var start=new CountDownLatch(1);var pool=Executors.newFixedThreadPool(2);
        try{
            var a=pool.submit(()->{start.await();try{reserve(ledger(now),"a","6000",30);return true;}catch(RuntimeException denied){return false;}});
            var b=pool.submit(()->{start.await();try{reserve(ledger(now),"b","6000",30);return true;}catch(RuntimeException denied){return false;}});
            start.countDown();assertEquals(1,(a.get(5,TimeUnit.SECONDS)?1:0)+(b.get(5,TimeUnit.SECONDS)?1:0));
            assertEquals(10_000_000_000L,reserve(ledger(now),"rest","4000",30).path("spentKrwMicros").asLong());
        }finally{pool.shutdownNow();}
    }
    @Test void kstMidnightCarriesWholeMaximumIntoNextDayAndClockRegressionIsRejected()throws Exception{
        var before=Instant.parse("2026-10-12T14:59:50Z");var row=reserve(ledger(before),"crossing","6000",30);
        assertEquals("2026-10-12",row.path("dayKst").asText());assertEquals(6_000_000_000L,row.path("forwardKrwMicros").asLong());
        var after=Instant.parse("2026-10-12T15:00:01Z");assertThrows(RuntimeException.class,()->reserve(ledger(after),"over","4001",30));
        var next=reserve(ledger(after),"next","4000",30);assertEquals("2026-10-13",next.path("dayKst").asText());assertEquals(10_000_000_000L,next.path("spentKrwMicros").asLong());
        assertThrows(RuntimeException.class,()->reserve(ledger(before),"clock-regression","1",30));
    }
    @Test void tornLedgerAndMissingCostFailClosedWithoutRepairOrFreeReservation()throws Exception{
        var now=Instant.parse("2026-10-12T01:00:00Z");reserve(ledger(now),"a","1",30);var path=dir.resolve("guest.jsonl");Files.writeString(path,"torn",StandardOpenOption.APPEND);byte[] before=Files.readAllBytes(path);
        assertThrows(RuntimeException.class,()->reserve(ledger(now),"b","1",30));assertArrayEquals(before,Files.readAllBytes(path));
        assertThrows(RuntimeException.class,()->ReflectionTestUtils.invokeMethod(ledger(now),"reserveGuestDaily",path,NovaFocusHistoryService.digest("c"),null,30L));
    }
    @Test void guestLedgerCannotAliasAnAbsentNormalSttLedger()throws Exception{
        var normal=dir.resolve("stt.jsonl");Files.createDirectory(dir.resolve("nested"));
        var budget=new ConversateSttBudget(json,true,normal.toString(),"verification","1","5");
        assertThrows(java.io.IOException.class,()->budget.reserveGuestDaily(dir.resolve("nested/../stt.jsonl"),NovaFocusHistoryService.digest("alias"),BigDecimal.ONE,30));
        assertFalse(Files.exists(normal));assertEquals(1,budget.reserve(30).requests());
    }
    @Test void guestLedgerCannotUseAHardLinkToAnExistingNormalSttLedger()throws Exception{
        var normal=dir.resolve("stt.jsonl");var budget=new ConversateSttBudget(json,true,normal.toString(),"verification","1","5");
        budget.reserve(30);var alias=dir.resolve("guest-link.jsonl");Files.createLink(alias,normal);byte[] before=Files.readAllBytes(normal);
        var failure=assertThrows(java.io.IOException.class,()->budget.reserveGuestDaily(alias,NovaFocusHistoryService.digest("hard-link"),BigDecimal.ONE,30));
        assertEquals("guest_budget_unavailable",failure.getMessage());assertArrayEquals(before,Files.readAllBytes(normal));assertEquals(2,budget.reserve(30).requests());
    }
    @Test void verifiedSyntheticMaximumIsReservedByTheGuestGuardAndExcessIs429()throws Exception{
        class SyntheticGuard extends PublicRequestBudgetGuard {
            String amount="6000";
            @Override protected GuestMaximumCost verifiedGuestMaximumCost(){
                try{var constructor=GuestMaximumCost.class.getDeclaredConstructor(BigDecimal.class,long.class);constructor.setAccessible(true);return constructor.newInstance(new BigDecimal(amount),30L);}
                catch(ReflectiveOperationException invalid){throw new AssertionError(invalid);}
            }
        }
        var guard=new SyntheticGuard();ReflectionTestUtils.setField(guard,"guestMoneyLedger",ledger(Instant.parse("2026-10-12T01:00:00Z")));
        ReflectionTestUtils.setField(guard,"guestDailyLedger",dir.resolve("guest.jsonl").toString());
        guard.validateGuestMoney(NovaFocusHistoryService.digest("a"));guard.amount="4000";guard.validateGuestMoney(NovaFocusHistoryService.digest("b"));
        guard.amount="0.000001";var denied=assertThrows(org.springframework.web.server.ResponseStatusException.class,()->guard.validateGuestMoney(NovaFocusHistoryService.digest("excess")));
        assertEquals(429,denied.getStatusCode().value());assertEquals("guest_daily_budget_exhausted",denied.getReason());
        assertEquals(10_000_000_000L,json.readTree(Files.readAllLines(dir.resolve("guest.jsonl")).get(1)).path("usage").path("spentKrwMicros").asLong());
    }
    @ParameterizedTest @ValueSource(strings={"missing","owner","other_guest_id","expired","forged"})
    void fiveNegativeIdentitiesUseOnlyServerGuestOwnerAndNoPersonalMemory(String kind)throws Exception{
        try(var f=new NovaGuestWebTest.Fixture()){
            var a=f.guest();var request=get("/demo/nova/session");
            if(kind.equals("owner"))request.cookie(f.cookie(a)).param("owner","synthetic-normal-owner");
            else if(kind.equals("other_guest_id")){var b=f.guest();request.cookie(f.cookie(b)).param("owner",a.owner());}
            else if(kind.equals("expired")){f.time.now+=GuestDemoIdentity.TTL_MS+1;request.cookie(f.cookie(a));}
            else if(kind.equals("forged"))request.cookie(new jakarta.servlet.http.Cookie(GuestDemoIdentity.COOKIE_NAME,f.ids.signedToken(a)+"0"));
            var response=f.web.perform(request).andReturn().getResponse();
            if(kind.equals("owner")||kind.equals("other_guest_id"))assertEquals(403,response.getStatus());
            else{
                assertEquals(200,response.getStatus());assertNotNull(response.getHeader("Set-Cookie"));
                var registered=(java.util.Map<?,?>)ReflectionTestUtils.getField(f.ids,"sessions");
                assertTrue(registered.values().stream().map(GuestDemoIdentity.Session.class::cast).allMatch(s->s.owner().startsWith("guest:")));
                assertTrue(registered.values().stream().map(GuestDemoIdentity.Session.class::cast).anyMatch(s->!s.id.equals(a.id)&&f.ids.used(s)==0));
            }
            verifyNoInteractions(f.history,f.memory,f.answer);
        }
    }
}
