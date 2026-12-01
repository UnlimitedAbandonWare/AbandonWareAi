package com.example.lms.assist;

import javax.imageio.ImageIO;
import java.awt.Graphics2D;
import java.awt.RenderingHints;
import java.awt.image.BufferedImage;
import java.io.ByteArrayInputStream;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import java.util.concurrent.TimeUnit;

/** 모델 호출 전 검은/주머니 속 스냅샷을 걸러내는 저비용 픽셀 가드.
 *  원본을 64px 썸네일로 줄여 Rec.601 휘도의 평균·표준편차로 판정한다.
 *  디코드 불가·비정상 입력은 보수적으로 유지한다(기존 동작 불변). */
final class SnapshotImageGuard {
    private SnapshotImageGuard(){}
    static final int THUMB_EDGE=64;
    static final double DEFAULT_BLACK_MEAN=18.0,DEFAULT_BLACK_STD=6.0;
    record Stats(double mean,double std,long ms){}
    record Drop(String source,String reason,double mean,double std){}
    record FilterResult(List<NovaFocusState.SnapImage> kept,List<Drop> dropped){}

    /** 업로드된 장을 순서대로 판정해 살아남은 목록과 드롭 사유를 함께 돌려준다. */
    static FilterResult filter(List<NovaFocusState.SnapImage> images){
        return filter(images,DEFAULT_BLACK_MEAN,DEFAULT_BLACK_STD);
    }
    static FilterResult filter(List<NovaFocusState.SnapImage> images,double blackMean,double blackStd){
        var kept=new ArrayList<NovaFocusState.SnapImage>(images.size());
        var dropped=new ArrayList<Drop>();
        for(var image:images){
            var drop=judge(image,blackMean,blackStd);
            if(drop==null)kept.add(image);else dropped.add(drop);
        }
        return new FilterResult(List.copyOf(kept),List.copyOf(dropped));
    }
    /** 확정 드롭이면 Drop, 아니면 null. 판정 불가(디코드 실패 등)는 null로 유지해 보낸다. */
    static Drop judge(NovaFocusState.SnapImage image,double blackMean,double blackStd){
        long began=System.nanoTime();
        byte[] bytes;
        try{bytes=Base64.getDecoder().decode(java.util.Objects.requireNonNullElse(image.imageBase64(),""));}
        catch(RuntimeException bad){return null;}
        BufferedImage decoded;
        try{decoded=ImageIO.read(new ByteArrayInputStream(bytes));}
        catch(Exception bad){return null;}
        if(decoded==null)return null;
        var stats=stats(thumbnail(decoded),began);
        return stats.mean()<blackMean||stats.std()<blackStd
            ?new Drop(image.source(),"black_fastpath",stats.mean(),stats.std()):null;
    }
    static BufferedImage thumbnail(BufferedImage src){
        int w=src.getWidth(),h=src.getHeight();
        double scale=Math.min(1.0,(double)THUMB_EDGE/Math.max(w,h));
        int tw=Math.max(1,(int)Math.round(w*scale)),th=Math.max(1,(int)Math.round(h*scale));
        var thumb=new BufferedImage(tw,th,BufferedImage.TYPE_INT_RGB);
        var g=thumb.createGraphics();
        try{g.setRenderingHint(RenderingHints.KEY_INTERPOLATION,RenderingHints.VALUE_INTERPOLATION_BILINEAR);
            g.drawImage(src,0,0,tw,th,null);}
        finally{g.dispose();}
        return thumb;
    }
    static Stats stats(BufferedImage img,long beganNano){
        int w=img.getWidth(),h=img.getHeight();long n=(long)w*h;
        double sum=0,sumSq=0;
        for(int y=0;y<h;y++)for(int x=0;x<w;x++){
            int rgb=img.getRGB(x,y);
            double luma=0.299*((rgb>>16)&0xff)+0.587*((rgb>>8)&0xff)+0.114*(rgb&0xff);
            sum+=luma;sumSq+=luma*luma;
        }
        double mean=sum/n;
        return new Stats(mean,Math.sqrt(Math.max(0,sumSq/n-mean*mean)),TimeUnit.NANOSECONDS.toMillis(System.nanoTime()-beganNano));
    }
}