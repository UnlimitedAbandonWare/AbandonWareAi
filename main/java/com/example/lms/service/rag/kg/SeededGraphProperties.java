package com.example.lms.service.rag.kg;

import lombok.Setter;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

/** Opt-in settings; no embedding/provider or authentication setting is changed. */
@Setter
@Component
@ConfigurationProperties(prefix = "rag.graph.seeded-hop")
public class SeededGraphProperties {
    private boolean enabled = false;
    private int seedLimit = 8;
    private int maxHops = 2;
    private int minOneHopResults = 4;
    private int maxDegree = 50;
    private int pathLimit = 64;
    private int resultLimit = 20;
    private int contextBudgetChars = 12000;
    private double minEntityScore = 1.0;
    private double hopDecay = 0.5;
    private double graphWeight = 0.3;
    private double bm25Weight = 0.0;
    public boolean isEnabled() { return enabled; }
    public int getSeedLimit() { return Math.max(1, Math.min(seedLimit, 16)); }
    public int getMaxHops() { return Math.max(1, Math.min(maxHops, 2)); }
    public int getMinOneHopResults() { return Math.max(0, Math.min(minOneHopResults, 20)); }
    public int getMaxDegree() { return Math.max(1, Math.min(maxDegree, 50)); }
    public int getPathLimit() { return Math.max(1, Math.min(pathLimit, 128)); }
    public int getResultLimit() { return Math.max(1, Math.min(resultLimit, 20)); }
    public int getContextBudgetChars() { return Math.max(0, Math.min(contextBudgetChars, 64000)); }
    public double getMinEntityScore() { return finite(minEntityScore, 1.0, 0, 100); }
    public double getHopDecay() { return finite(hopDecay, 0.5, 0, 1); }
    public double getGraphWeight() { return finite(graphWeight, 0.3, 0, 1); }
    public double getBm25Weight() { return finite(bm25Weight, 0, 0, 1); }
    private static double finite(double value, double fallback, double min, double max) {
        return Double.isFinite(value) ? Math.max(min, Math.min(value, max)) : fallback;
    }
}
