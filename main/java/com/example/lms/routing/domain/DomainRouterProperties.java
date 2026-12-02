package com.example.lms.routing.domain;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

/**
 * domain.router.* 속성 바인딩. 스펙 값은 mutable — 프로토타입·기본값 SSOT는
 * configs/domain-router.yaml이고 이 클래스는 Spring 프로퍼티 우선순위
 * (property > yaml > 내장 기본값)의 최상층만 담당한다.
 */
@Component
@ConfigurationProperties(prefix = "domain.router")
public class DomainRouterProperties {

    /** master switch. false이면 observe/classify 모두 즉시 off 판정. */
    private boolean enabled = true;

    /** off|shadow|boost. boost는 soft boost 후보 신호일 뿐 답변 경로를 바꾸지 않는다. */
    private String mode = "shadow";

    /** 임베딩 대기 상한(ms). 초과 시 general + reason=timeout. */
    private int timeoutMs = 300;

    /** top>=single && margin>=marginMin 이면 단일 도메인 판정. */
    private double singleThreshold = 0.80;

    /** single 판정에 필요한 최소 top-second 차이. */
    private double marginMin = 0.15;

    /** top<blendMin 이면 general, 이상이면(미달 single) blend. */
    private double blendMin = 0.50;

    /** 프로토타입 yaml 경로 (user.dir 기준). */
    private String configPath = "configs/domain-router.yaml";

    /** centroid 캐시 경로 (yaml sha + fingerprint 일치 시 재사용). */
    private String cachePath = "var/domain-router/centroids.json";

    /** shadow 판정 JSONL 출력 경로. */
    private String logPath = "var/domain-router/shadow.jsonl";

    public boolean isEnabled() {
        return enabled;
    }

    public void setEnabled(boolean enabled) {
        this.enabled = enabled;
    }

    public String getMode() {
        return mode;
    }

    public void setMode(String mode) {
        this.mode = mode;
    }

    public int getTimeoutMs() {
        return timeoutMs;
    }

    public void setTimeoutMs(int timeoutMs) {
        this.timeoutMs = timeoutMs;
    }

    public double getSingleThreshold() {
        return singleThreshold;
    }

    public void setSingleThreshold(double singleThreshold) {
        this.singleThreshold = singleThreshold;
    }

    public double getMarginMin() {
        return marginMin;
    }

    public void setMarginMin(double marginMin) {
        this.marginMin = marginMin;
    }

    public double getBlendMin() {
        return blendMin;
    }

    public void setBlendMin(double blendMin) {
        this.blendMin = blendMin;
    }

    public String getConfigPath() {
        return configPath;
    }

    public void setConfigPath(String configPath) {
        this.configPath = configPath;
    }

    public String getCachePath() {
        return cachePath;
    }

    public void setCachePath(String cachePath) {
        this.cachePath = cachePath;
    }

    public String getLogPath() {
        return logPath;
    }

    public void setLogPath(String logPath) {
        this.logPath = logPath;
    }
}
