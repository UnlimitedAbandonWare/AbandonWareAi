package com.example.lms.assist;

import java.time.Clock;
import java.util.*;
import static com.example.lms.assist.ConversateSessionService.error;
import static org.springframework.http.HttpStatus.*;

/** Volatile single-user display fan-out. No session, credential or context persistence. */
final class DisplayRelay {
    static final String VERSION="fold-meta-relay-20260916.1";
    record Producer(String owner,String client,String assistId) {}
    record Event(String serverId,long eventId,long generation,long sentAt,boolean enabled,boolean producerConnected,
                 DisplayContentView.Transcript caption,DisplayContentView.TextCard hint,LensDisplayPrefs display,NovaFocusState.View focus,Map<String,Object> autoVoiceTrigger,
                 @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_DEFAULT) boolean processing) {}
    private final Clock clock;
    private final String serverId=UUID.randomUUID().toString();
    private final Map<String,Channel> channels=new HashMap<>();
    DisplayRelay(Clock clock){this.clock=clock;}
    private Channel channel(String key){
        if(!"live".equals(key)&&!key.matches("test-[a-f0-9]{16,32}"))throw error(BAD_REQUEST,"invalid_test_channel");
        long now=clock.millis();
        channels.entrySet().removeIf(e->!e.getKey().equals("live")&&now-e.getValue().touched>3_600_000);
        Channel c=channels.get(key);
        if(c==null){if(channels.size()>=8)throw error(TOO_MANY_REQUESTS,"display_channel_capacity");c=new Channel();channels.put(key,c);}
        c.touched=now;c.subscribers.entrySet().removeIf(e->now-e.getValue().seen>6000);return c;
    }
    synchronized Producer active(String key){return channel(key).producer;}
    synchronized boolean enabled(String key){return channel(key).enabled;}
    /** Check the generation of the current producer without changing presence. */
    synchronized long generation(String key,Producer expected,boolean requirePresence){
        Channel c=channels.get(key);
        return c!=null&&c.enabled&&Objects.equals(c.producer,expected)
                &&(!requirePresence||clock.millis()-c.lastProducerSeen<=10000)?c.generation:-1;
    }
    synchronized Producer activate(String key,String owner,String client,String assistId){
        Channel c=channel(key);var producer=new Producer(owner,client,assistId);
        c.producer=producer;c.generation++;c.eventId++;c.caption=null;c.hint=null;c.focus=null;c.lastSourceVersion=-1;
        c.connectedAt=c.changedAt=c.lastProducerSeen=clock.millis();return producer;
    }
    /** Only the authenticated owner may retire the exact disconnected producer reference. */
    synchronized boolean releaseStale(String key,Producer expected,String owner){
        Channel c=channel(key);
        // WHY (2026-10-25 stale-producer fix): a reloaded display document mints a new clientId, so the dead
        // page's tuple kept the channel "OTHER CLIENT" and left the settings UI read-only until the channel
        // aged out. The checks below are a compare-and-delete: the exact tuple must still be current (a
        // producer reclaimed after the caller's snapshot is never evicted), the authenticated owner must
        // match (foreign owners can never clear), and the 10s bound is the same presence window poll()
        // reports as producerConnected and presence() renews — a live owner skipping one heartbeat keeps it.
        if(expected==null||!Objects.equals(expected.owner(),owner)||!expected.equals(c.producer)
                ||clock.millis()-c.lastProducerSeen<=10000)return false;
        // eventId++ lets subscribers observe the ownership change on their next poll; changedAt feeds diagnostics.
        c.producer=null;c.changedAt=clock.millis();c.eventId++;return true;
    }
    synchronized void presence(String key,Producer producer){Channel c=channel(key);if(producer.equals(c.producer))c.lastProducerSeen=clock.millis();}
    synchronized boolean publish(String key,Producer producer,DisplayContentView.Transcript caption,DisplayContentView.TextCard hint){
        return publish(key,producer,caption,hint,null);
    }
    synchronized boolean publish(String key,Producer producer,DisplayContentView.Transcript caption,DisplayContentView.TextCard hint,NovaFocusState.View focus){
        Channel c=channel(key);if(!producer.equals(c.producer))return false;
        caption=boundCaption(caption);
        if(!Objects.equals(c.caption,caption)||!Objects.equals(c.hint,hint)||!Objects.equals(c.focus,focus)){
            if(caption!=null&&!Objects.equals(c.caption,caption))c.lastTranscriptAt=clock.millis();
            c.caption=caption;c.hint=hint;c.focus=focus;c.eventId++;
        }
        return true;
    }
    synchronized void configure(String key,Producer producer,boolean enabled,int seconds){
        Channel c=channel(key);require(c,producer);
        if(seconds!=0&&(seconds<5||seconds>60))throw error(BAD_REQUEST,"invalid_segment_seconds");
        if(c.enabled!=enabled){c.enabled=enabled;c.eventId++;}c.segmentSeconds=seconds;
    }
    synchronized Event poll(String key,String subscriber){return poll(key,subscriber,null);}
    synchronized Event poll(String key,String subscriber,LensDisplayPrefs display){
        return poll(key,subscriber,display,false);
    }
    synchronized Event poll(String key,String subscriber,LensDisplayPrefs display,boolean preview){
        return poll(key,subscriber,display,preview,Map.of());
    }
    synchronized Event poll(String key,String subscriber,LensDisplayPrefs display,boolean preview,Map<String,Object> autoVoiceTrigger){
        return poll(key,subscriber,display,preview,autoVoiceTrigger,false);
    }
    synchronized Event poll(String key,String subscriber,LensDisplayPrefs display,boolean preview,Map<String,Object> autoVoiceTrigger,boolean processing){
        Channel c=channel(key);long now=clock.millis();
        Subscriber sub=null;
        if(!preview){
            sub=c.subscribers.get(subscriber);
            if(sub==null){if(c.subscribers.size()>=4)throw error(TOO_MANY_REQUESTS,"display_subscriber_capacity");sub=new Subscriber();c.subscribers.put(subscriber,sub);}
            sub.seen=now;
        }
        if(c.caption!=null&&c.caption.expiresAt()<=now){c.caption=null;c.eventId++;}
        if(c.hint!=null&&c.hint.expiresAt()<=now){c.hint=null;c.eventId++;}
        if(sub!=null&&sub.sent!=c.eventId){sub.sent=c.eventId;c.lastSentAt=now;}
        boolean connected=c.producer!=null&&now-c.lastProducerSeen<=10000;
        return new Event(serverId,c.eventId,c.generation,now,c.enabled,connected,c.enabled?c.caption:null,c.enabled?c.hint:null,display,c.enabled&&connected?c.focus:null,autoVoiceTrigger,processing);
    }
    synchronized void ack(String key,String subscriber,long eventId){
        Channel c=channel(key);Subscriber sub=c.subscribers.get(subscriber);
        if(sub==null||eventId<1||eventId>sub.sent)throw error(CONFLICT,"invalid_display_ack");
        if(eventId>c.lastAckEvent){c.lastAckEvent=eventId;c.lastAckAt=clock.millis();}
    }
    synchronized Map<String,Object> debug(String key,Producer caller){
        Channel c=channel(key);var out=new LinkedHashMap<String,Object>();
        out.put("eventOwner",Objects.equals(c.producer,caller)?"THIS DEVICE":"OTHER CLIENT");
        out.put("activeEventOwner",c.producer==null?"none":c.producer.client());out.put("clientId",caller.client());
        out.put("session",caller.assistId());out.put("clientRole",key.equals("live")?"control":"test");
        out.put("lastConnectedAt",c.connectedAt);out.put("ownershipChangedAt",c.changedAt);out.put("lastProducerSeenAt",c.lastProducerSeen);
        out.put("subscribers",c.subscribers.size());out.put("lastTranscriptAt",c.lastTranscriptAt);
        out.put("lastDisplayPushAt",c.lastSentAt);out.put("lastDisplayAckAt",c.lastAckAt);out.put("lastAckEventId",c.lastAckEvent);
        out.put("lastEventId",c.eventId);out.put("generation",c.generation);out.put("enabled",c.enabled);
        out.put("segmentSeconds",c.segmentSeconds);out.put("transport","HTTPS_POLL_1S");out.put("webSocketSse","not_used");
        out.put("deploymentVersion",VERSION);out.put("hardwareVisibility","not_observed");return out;
    }
    /** Subscribers contract-reject captions over 2048 code points (16385 rolling); the fan-out keeps the tail with a continuation marker instead of dropping the whole event. */
    private static DisplayContentView.Transcript boundCaption(DisplayContentView.Transcript caption){
        if(caption==null||caption.text()==null)return caption;
        int max=caption.rolling()?16385:2048;
        int count=caption.text().codePointCount(0,caption.text().length());
        if(count<=max)return caption;
        return new DisplayContentView.Transcript(caption.utteranceId(),caption.revision(),caption.isFinal(),
                "\u2026"+caption.text().substring(caption.text().offsetByCodePoints(0,count-(max-1))),caption.expiresAt(),caption.rolling());
    }
    private static void require(Channel c,Producer p){if(!Objects.equals(c.producer,p))throw error(FORBIDDEN,"event_owner_required");}
    private static final class Subscriber {long seen,sent;}
    private static final class Channel {
        Producer producer;boolean enabled=true;int segmentSeconds=0;
        long eventId=1,generation,connectedAt,changedAt,lastProducerSeen,lastTranscriptAt,lastSentAt,lastAckAt,lastAckEvent,touched,lastSourceVersion;
        DisplayContentView.Transcript caption;DisplayContentView.TextCard hint;NovaFocusState.View focus;
        final Map<String,Subscriber> subscribers=new HashMap<>();
    }
}
