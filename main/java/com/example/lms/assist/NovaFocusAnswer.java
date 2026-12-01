package com.example.lms.assist;

/** Internal adapter: never exposed as a client-supplied history/model request. */
public interface NovaFocusAnswer {
    record ModelOutcome(String requestedModel,String effectiveRoute,String effectiveModel,boolean isFallback,String reasonCode,String originalError,String requestedSelectionMode) {
        public ModelOutcome(String requestedModel,String effectiveRoute,String effectiveModel,boolean isFallback,String reasonCode,String originalError){
            this(requestedModel,effectiveRoute,effectiveModel,isFallback,reasonCode,originalError,null);
        }
        @Override public String toString(){return "FocusModelOutcome[redacted]";}
    }
    /** imageFreeFallback identifies a final text retry with all image fields removed. */
    record Result(String text,com.example.lms.learning.gemini.GeminiGateway.GroundedAnswer grounding,ModelOutcome modelOutcome,boolean imageFreeFallback,String noticeReason) {
        public Result {
            if(noticeReason!=null&&!"focus_evidence_unavailable".equals(noticeReason))throw new IllegalArgumentException("invalid_focus_notice");
        }
        public Result(String text,com.example.lms.learning.gemini.GeminiGateway.GroundedAnswer grounding,ModelOutcome modelOutcome,boolean imageFreeFallback){this(text,grounding,modelOutcome,imageFreeFallback,null);}
        public Result(String text,com.example.lms.learning.gemini.GeminiGateway.GroundedAnswer grounding,ModelOutcome modelOutcome){this(text,grounding,modelOutcome,false);}
        public Result(String text,com.example.lms.learning.gemini.GeminiGateway.GroundedAnswer grounding){this(text,grounding,null);}
        @Override public String toString(){return "NovaFocusResult[redacted]";}
    }
    /** Original user text for this synchronous photo invocation; never client-supplied metadata. */
    final class SnapshotPrompt implements AutoCloseable {
        private static final ThreadLocal<SnapshotPrompt> CURRENT=new ThreadLocal<>();
        private final SnapshotPrompt previous;
        private final String composed,original;
        private SnapshotPrompt(String composed,String original){
            previous=CURRENT.get();this.composed=composed;this.original=original;CURRENT.set(this);
        }
        static SnapshotPrompt bind(String composed,String original){
            return composed==null?null:new SnapshotPrompt(composed,original);
        }
        static String textOnlyQuestion(String composed){
            var prompt=CURRENT.get();
            return prompt!=null&&java.util.Objects.equals(prompt.composed,composed)?prompt.original:composed;
        }
        @Override public void close(){
            if(previous==null)CURRENT.remove();else CURRENT.set(previous);
        }
        @Override public String toString(){return "FocusSnapshotPrompt[redacted]";}
    }
    default Result answerResult(Long room,String question,String imageBase64,String imageMediaType,NovaFocusHistoryService.Context context,FocusMemoryScope scope,java.util.function.BooleanSupplier current){
        return new Result(imageBase64!=null&&!imageBase64.isBlank()
                ?answer(room,question,imageBase64,imageMediaType,context,scope,current)
                :answer(room,question,context,scope,current),null);
    }
    default Result answerResult(Long room,String question,String imageBase64,String imageMediaType,NovaFocusHistoryService.Context context,FocusMemoryScope scope,java.util.function.BooleanSupplier current,java.util.function.Consumer<String> foldPartial){
        return answerResult(room,question,imageBase64,imageMediaType,context,scope,current);
    }
    /** source 키 이미지 목록 — 다중 이미지를 지원하지 않는 구현체가 조용히 버리지 않도록 명시적으로 실패시킨다. */
    default Result answerResultImages(Long room,String question,java.util.List<NovaFocusState.SnapImage> images,NovaFocusHistoryService.Context context,FocusMemoryScope scope,java.util.function.BooleanSupplier current,java.util.function.Consumer<String> foldPartial){
        var safe=images==null?java.util.List.<NovaFocusState.SnapImage>of():images;
        if(safe.size()>1)throw new IllegalStateException("focus_image_unsupported");
        var first=safe.isEmpty()?null:safe.get(0);
        return answerResult(room,question,first==null?null:first.imageBase64(),first==null?null:first.imageMediaType(),context,scope,current,foldPartial);
    }
    String answer(Long chatSessionId,String question,NovaFocusHistoryService.Context context);
    default String answer(Long room,String question,NovaFocusHistoryService.Context context,java.util.function.BooleanSupplier current){
        if(!current.getAsBoolean())throw new java.util.concurrent.CancellationException("focus_closed");
        return answer(room,question,context);
    }
    default void cancel(Long chatSessionId) {}
    default String answer(Long room,String question,NovaFocusHistoryService.Context context,FocusMemoryScope scope,java.util.function.BooleanSupplier current){
        return answer(room,question,context,current);
    }
    /** 이미지를 지원하지 않는 구현체가 이미지를 조용히 버리지 않도록 명시적으로 실패시킨다. */
    default String answer(Long room,String question,String imageBase64,String imageMediaType,NovaFocusHistoryService.Context context,FocusMemoryScope scope,java.util.function.BooleanSupplier current){
        if(imageBase64!=null&&!imageBase64.isBlank())throw new IllegalStateException("focus_image_unsupported");
        return answer(room,question,context,scope,current);
    }
}
