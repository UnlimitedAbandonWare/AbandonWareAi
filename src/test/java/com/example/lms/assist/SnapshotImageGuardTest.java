package com.example.lms.assist;

import org.junit.jupiter.api.Test;
import javax.imageio.ImageIO;
import java.awt.image.BufferedImage;
import java.io.ByteArrayOutputStream;
import java.util.Base64;
import java.util.List;
import java.util.Random;
import static org.junit.jupiter.api.Assertions.*;

/** SnapshotImageGuard 4종 픽스처 + 보수 유지 계약: black·pocket-dark 드롭, night-valid·normal 유지. */
class SnapshotImageGuardTest {
    static NovaFocusState.SnapImage snap(String source,BufferedImage img){
        try{var out=new ByteArrayOutputStream();ImageIO.write(img,"jpeg",out);
            return new NovaFocusState.SnapImage(source,Base64.getEncoder().encodeToString(out.toByteArray()),"image/jpeg");}
        catch(Exception e){throw new RuntimeException(e);}
    }
    static BufferedImage noise(int w,int h,double mean,double std,long seed){
        var img=new BufferedImage(w,h,BufferedImage.TYPE_INT_RGB);var r=new Random(seed);
        for(int y=0;y<h;y++)for(int x=0;x<w;x++){int v=Math.max(0,Math.min(255,(int)Math.round(r.nextGaussian()*std+mean)));img.setRGB(x,y,(v<<16)|(v<<8)|v);}
        return img;
    }
    static BufferedImage nightScene(int w,int h){
        var img=noise(w,h,15,4,11);var g=img.createGraphics();
        for(int[] lamp:new int[][]{{80,60,22},{420,50,16},{300,120,10}}){g.setColor(new java.awt.Color(225,225,210));g.fillOval(lamp[0],lamp[1],lamp[2]*2,lamp[2]*2);}
        g.setColor(new java.awt.Color(190,190,170));for(int i=0;i<5;i++)g.fillRect(40+i*110,300,46,60);
        g.dispose();return img;
    }
    @Test void blackFrameIsDropped(){
        var drop=SnapshotImageGuard.judge(snap("phone",noise(640,480,1.5,1.0,1)),18,6);
        assertNotNull(drop);assertEquals("black_fastpath",drop.reason());assertTrue(drop.mean()<18);
    }
    @Test void pocketDarkNoiseIsDropped(){
        var drop=SnapshotImageGuard.judge(snap("watch",noise(640,480,13,3.5,2)),18,6);
        assertNotNull(drop);assertTrue(drop.mean()<18||drop.std()<6);
    }
    @Test void nightValidHighContrastIsKept(){
        assertNull(SnapshotImageGuard.judge(snap("phone",nightScene(640,480)),18,6));
    }
    @Test void normalFrameIsKept(){
        assertNull(SnapshotImageGuard.judge(snap("watch",noise(640,480,130,45,4)),18,6));
    }
    @Test void undecodableInputIsKeptFailOpen(){
        var bad=new NovaFocusState.SnapImage("phone",Base64.getEncoder().encodeToString("not-an-image".getBytes()),"image/jpeg");
        assertNull(SnapshotImageGuard.judge(bad,18,6));
    }
    @Test void blankBase64IsKeptFailOpen(){
        assertNull(SnapshotImageGuard.judge(new NovaFocusState.SnapImage("phone","","image/jpeg"),18,6));
    }
    @Test void filterKeepsOrderAndReportsDroppedSources(){
        var result=SnapshotImageGuard.filter(List.of(
            snap("phone",nightScene(320,240)),snap("watch",noise(320,240,2,1,3)),snap("phone2",noise(320,240,140,50,5))));
        assertEquals(List.of("phone","phone2"),result.kept().stream().map(NovaFocusState.SnapImage::source).toList());
        assertEquals(List.of("watch"),result.dropped().stream().map(SnapshotImageGuard.Drop::source).toList());
    }
    @Test void thresholdsAreConfigurable(){
        var img=snap("phone",noise(320,240,25,40,6));
        assertNull(SnapshotImageGuard.judge(img,18,6));
        assertNotNull(SnapshotImageGuard.judge(img,60,6));
    }
    @Test void guardCostIsBounded(){
        var img=snap("phone",nightScene(1280,720));
        long t=System.nanoTime();for(int i=0;i<10;i++)SnapshotImageGuard.judge(img,18,6);
        double per=(System.nanoTime()-t)/1e6/10;
        assertTrue(per<200,"guard per-image ms should be far under any model call, was "+per);
    }
}