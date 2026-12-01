package com.example.lms.assist;

import java.util.*;

/** Already-admitted ASR revisions replace a segment. Quiet never promotes interim text. */
public final class NovaFocusTurnAssembler {
    private record Part(String text,boolean finalized){}
    // Keyed by ASR segment id so a later revision replaces its own segment in place;
    // insertion order is the spoken order that text() joins. Without keyed replacement a
    // corrected final would append a duplicate sentence instead of fixing the original.
    private final LinkedHashMap<String,Part> parts=new LinkedHashMap<>();
    private long changedAt=-1,startedAt=-1;
    // Latch, not a per-call check: once the 64-segment / 8000-char / 60s bounds trip,
    // every later update is refused until clear(). Caps how much ASR text can accumulate
    // into one queued question (and its prompt) on the glasses path.
    private boolean overLimit;
    public boolean update(String key,String text,boolean finalized,long now){
        if(key==null||text==null)throw new IllegalArgumentException("invalid_nova_input");
        var previous=parts.get(key);var next=new Part(text,finalized);
        if(next.equals(previous))return false;
        if(startedAt<0)startedAt=now;
        if(!parts.containsKey(key)&&parts.size()>=64){overLimit=true;return false;}
        int prospective=text().length()-(previous==null?0:previous.text().length())+text.length()+(previous==null&&!parts.isEmpty()?1:0);
        if(overLimit||prospective>8000||now-startedAt>60000){overLimit=true;return false;}
        parts.put(key,next);changedAt=now;
        return true;
    }
    /** Immutable segment identity for later final corrections while a question is queued.
        NovaFocusState stores this snapshot inside PendingInput at commit time; a final ASR
        revision for the same segment key then rewrites the already-queued question via
        PendingInput.revised(...) instead of opening a duplicate turn. It must be a detached
        unmodifiable copy — this assembler keeps mutating `parts` for the next turn, and a
        live map would let the next draft corrupt the committed question. */
    Map<String,String> finalParts(){var copy=new LinkedHashMap<String,String>();parts.forEach((key,part)->copy.put(key,part.text()));return Collections.unmodifiableMap(copy);}
    public String text(){return String.join(" ",parts.values().stream().map(Part::text).filter(s->!s.isBlank()).toList()).strip();}
    // Requires ALL parts finalized AND quietMs since the last change: promoting interim
    // text would commit half-spoken sentences, and silence without finals is abandoned
    // audio, not a question — the draft just stays pending (tests pin both halves).
    public boolean finalReady(long now,int quietMs){return !overLimit&&!parts.isEmpty()&&!text().isBlank()&&parts.values().stream().allMatch(Part::finalized)&&now-changedAt>=quietMs;}
    public boolean hasInput(){return !text().isBlank();}
    public boolean contains(String key){return parts.containsKey(key);}
    public boolean finalized(){return !parts.isEmpty()&&parts.values().stream().allMatch(Part::finalized);}
    public boolean overLimit(){return overLimit;}
    public long changedAt(){return changedAt;}
    /** Segment rollover may discard unfinished audio, never an already confirmed question. */
    void discardUnconfirmed(){parts.entrySet().removeIf(entry->!entry.getValue().finalized());if(parts.isEmpty())clear();}
    public void clear(){parts.clear();changedAt=startedAt=-1;overLimit=false;}
}
