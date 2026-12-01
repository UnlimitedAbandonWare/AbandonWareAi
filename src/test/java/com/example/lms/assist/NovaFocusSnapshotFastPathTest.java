package com.example.lms.assist;

import com.example.lms.api.PublicChatAdmissionGuard;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import javax.imageio.ImageIO;
import java.awt.image.BufferedImage;
import java.io.ByteArrayOutputStream;
import java.time.*;
import java.util.*;
import java.util.concurrent.TimeUnit;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

/** 서버 백업 가드: 업로드된 검은/무가치 스냅샷이 모델 호출 없이 걸러지는지 서비스 경로로 검증한다. */
class NovaFocusSnapshotFastPathTest {
    static class Time extends Clock {
        volatile long now;public ZoneId getZone(){return ZoneOffset.UTC;}public Clock withZone(ZoneId z){return this;}public Instant instant(){return Instant.ofEpochMilli(now);}
    }
    static String jpeg(BufferedImage img){
        try{var out=new ByteArrayOutputStream();ImageIO.write(img,"jpeg",out);return Base64.getEncoder().encodeToString(out.toByteArray());}
        catch(Exception e){throw new RuntimeException(e);}
    }
    static BufferedImage noise(int w,int h,double mean,double std,long seed){
        var img=new BufferedImage(w,h,BufferedImage.TYPE_INT_RGB);var r=new Random(seed);
        for(int y=0;y<h;y++)for(int x=0;x<w;x++){int v=Math.max(0,Math.min(255,(int)Math.round(r.nextGaussian()*std+mean)));img.setRGB(x,y,(v<<16)|(v<<8)|v);}
        return img;
    }
    static BufferedImage lit(int w,int h){
        var img=noise(w,h,15,4,11);var g=img.createGraphics();
        g.setColor(new java.awt.Color(225,225,210));g.fillOval(80,60,60,60);g.fillRect(300,200,140,90);g.dispose();return img;
    }
    static NovaFocusSettings snap(String source){
        var d=NovaFocusSettings.defaults();
        return new NovaFocusSettings(true,d.wakeWord(),d.utteranceQuietMs(),d.followupIdleMs(),d.wakeListenTimeoutMs(),d.presentation(),false,false,new NovaFocusSettings.Snapshot(true,source,true),d.cameraWakeWord());
    }
    static Fixture fixture(String source){
        var f=new Fixture();f.history=mock(NovaFocusHistoryService.class);f.answer=mock(NovaFocusAnswer.class);
        @SuppressWarnings("unchecked") ObjectProvider<NovaFocusAnswer> provider=mock(ObjectProvider.class);
        when(provider.getIfAvailable()).thenReturn(f.answer);
        when(f.history.settings(anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Settings(0,snap(source)));
        when(f.history.open(anyString(),anyString())).thenReturn(7L);
        when(f.history.accept(anyString(),anyString(),anyString(),anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Accepted("turn",7L,"ACCEPTED",true));
        when(f.history.context(anyString(),anyString(),anyString())).thenReturn(new NovaFocusHistoryService.Context(List.of(),"",List.of()));
        f.time=new Time();f.service=new NovaFocusService(f.history,provider,new PublicChatAdmissionGuard(),f.time);
        f.service.attach(f.owner,"live","assist",1);f.service.open(f.owner,"assist",1,"fold");
        f.service.input(f.owner,"assist",1,"r","question");f.time.now=1200;f.service.maintain();
        return f;
    }
    static class Fixture implements AutoCloseable {
        final String owner="a".repeat(64);
        NovaFocusHistoryService history;NovaFocusAnswer answer;NovaFocusService service;Time time;
        public void close(){service.close();}
    }
    /** 전부 검은 장이면 어댑터 호출 없이 snapshot_unusable로 끝나야 한다. */
    @Test void allBlackSnapshotsDropWithoutModelCall() throws Exception {
        try(var f=fixture("FOLD_REAR")){
            var cmd=f.service.snapshotCommand(f.owner,"assist",1,f.time.now);assertNotNull(cmd);
            assertEquals(true,f.service.snapshotClaim(f.owner,"assist",1,cmd.requestId(),cmd.captureId()).get("granted"));
            assertEquals(true,f.service.snapshotResult(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),jpeg(noise(640,480,2,1,1)),"image/jpeg",null).get("accepted"));
            f.time.now=1400;f.service.maintain();
            long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(3);
            while(System.nanoTime()<deadline&&!"snapshot_unusable".equals(String.valueOf(f.service.view(f.owner,"assist",1).reason())))Thread.sleep(10);
            assertEquals("snapshot_unusable",f.service.view(f.owner,"assist",1).reason());
            verify(f.answer,never()).answerResult(anyLong(),anyString(),any(),any(),any(),any(),any(),any());
            verify(f.answer,never()).answerResultImages(anyLong(),anyString(),anyList(),any(),any(),any(),any());
        }
    }
    /** 듀얼 중 한 장만 살아남으면 생존 장만 모델에 간다. */
    @Test void partialDropFeedsOnlySurvivorToModel() throws Exception {
        try(var f=fixture("DUAL")){
            var cmd=f.service.snapshotCommand(f.owner,"assist",1,f.time.now);assertNotNull(cmd);
            assertEquals(true,f.service.snapshotClaim(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),"phone").get("granted"));
            assertEquals(true,f.service.snapshotClaim(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),"watch").get("granted"));
            assertEquals(true,f.service.snapshotResult(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),jpeg(noise(640,480,2,1,2)),"image/jpeg",null,"phone",null).get("accepted"));
            String lit64=jpeg(lit(640,480));
            assertEquals(true,f.service.snapshotResult(f.owner,"assist",1,cmd.requestId(),cmd.captureId(),lit64,"image/jpeg",null,"watch",null).get("accepted"));
            f.time.now=1400;f.service.maintain();
            verify(f.answer,timeout(3000)).answerResult(anyLong(),anyString(),eq(lit64),eq("image/jpeg"),any(),any(),any(),any());
            verify(f.answer,never()).answerResultImages(anyLong(),anyString(),anyList(),any(),any(),any(),any());
        }
    }
}