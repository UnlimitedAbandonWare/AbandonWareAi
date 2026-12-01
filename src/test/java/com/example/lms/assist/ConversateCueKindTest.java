package com.example.lms.assist;
import org.junit.jupiter.api.Test;
import java.util.List;
import java.util.Map;
import static org.junit.jupiter.api.Assertions.*;
import com.example.lms.assist.ConversateCueKind.Kind;

class ConversateCueKindTest {
    private static Kind k(String text,List<String> recent,Map<Kind,Long> last,Map<String,Long> terms,long now,long gap){
        return ConversateCueKind.classify(text,recent,last,terms,now,gap);
    }
    private static final long NOW=1_000_000L;

    @Test void questionWordWithEnoughLengthIsAnswer(){
        assertEquals(Kind.ANSWER,k("그거 언제 끝나요?",List.of(),Map.of(),Map.of(),NOW,1_000L));
    }
    @Test void backchannelAcknowledgementIsNone(){
        assertEquals(Kind.NONE,k("네 알겠습니다",List.of(),Map.of(),Map.of(),NOW,1_000L));
    }
    @Test void uppercaseAcronymTokenIsTerm(){
        assertEquals(Kind.TERM,k("RAG 파이프라인 붙였어요",List.of(),Map.of(),Map.of(),NOW,1_000L));
    }
    @Test void sameTermWithinTenMinutesIsSuppressed(){
        assertEquals(Kind.NONE,k("RAG 파이프라인 붙였어요",List.of(),Map.of(),Map.of("RAG",NOW-300_000L),NOW,1_000L));
    }
    @Test void termRepeatWindowExpiredIsTermAgain(){
        assertEquals(Kind.TERM,k("RAG 파이프라인 붙였어요",List.of(),Map.of(),Map.of("RAG",NOW-700_000L),NOW,1_000L));
    }
    @Test void questionAndTermTogetherPrefersAnswer(){
        assertEquals(Kind.ANSWER,k("RAG가 언제 끝나요?",List.of(),Map.of(),Map.of(),NOW,1_000L));
    }
    @Test void questionShorterThanSixCharsIsNone(){
        assertEquals(Kind.NONE,k("언제?",List.of(),Map.of(),Map.of(),NOW,1_000L));
    }
    @Test void threeSameTopicFinalsWithSixSecondGapIsNext(){
        var recent=List.of("배포 진행 상황 공유해요","배포 진행 거의 끝났어요");
        assertEquals(Kind.NEXT,k("배포 진행 완료됐어요",recent,Map.of(),Map.of(),NOW,7_000L));
    }
    @Test void sameTopicFinalsWithGapUnderSixSecondsIsNone(){
        var recent=List.of("배포 진행 상황 공유해요","배포 진행 거의 끝났어요");
        assertEquals(Kind.NONE,k("배포 진행 완료됐어요",recent,Map.of(),Map.of(),NOW,5_000L));
    }
    @Test void sameKindWithinEightSecondCooldownIsNone(){
        assertEquals(Kind.NONE,k("그거 언제 끝나요?",List.of(),Map.of(Kind.ANSWER,NOW-3_000L),Map.of(),NOW,1_000L));
        assertEquals(Kind.NONE,k("RAG 파이프라인 붙였어요",List.of(),Map.of(Kind.TERM,NOW-3_000L),Map.of(),NOW,1_000L));
    }
    @Test void nullOrBlankInputIsNone(){
        assertEquals(Kind.NONE,k(null,List.of(),Map.of(),Map.of(),NOW,1_000L));
        assertEquals(Kind.NONE,k("",List.of(),Map.of(),Map.of(),NOW,1_000L));
        assertEquals(Kind.NONE,k("   ",List.of(),Map.of(),Map.of(),NOW,1_000L));
    }
    @Test void silenceBeyondThirtySecondsIsNotNext(){
        var recent=List.of("배포 진행 상황 공유해요","배포 진행 거의 끝났어요");
        assertEquals(Kind.NONE,k("배포 진행 완료됐어요",recent,Map.of(),Map.of(),NOW,35_000L));
    }
    @Test void termWinsOverNextWhenBothMatch(){
        var recent=List.of("배포 진행 상황 공유해요","배포 진행 거의 끝났어요");
        assertEquals(Kind.TERM,k("배포 진행 RAG 완료됐어요",recent,Map.of(),Map.of(),NOW,7_000L));
    }
    @Test void nullCollectionsAreTreatedAsEmpty(){
        assertEquals(Kind.ANSWER,k("그거 언제 끝나요?",null,null,null,NOW,1_000L));
    }
    @Test void questionAndBackchannelPatternsArePolicyInstances(){
        assertSame(ConversateQuestionPolicy.QUESTION,ConversateCueKind.QUESTION);
        assertSame(ConversateQuestionPolicy.ACKNOWLEDGEMENT,ConversateCueKind.BACKCHANNEL);
    }
}
