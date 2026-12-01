package com.example.lms.debug.buildinfo;

import java.io.InputStream;
import java.util.Properties;

/** Reads metadata produced by the Gradle build for log correlation. */
public final class AwxBuildTag {
    private static final String UNKNOWN = "unknown";
    private static final Properties PROPS = load();
    private static final String TAG = computeTag();
    private static final String BUILD_ID = computeBuildId();

    private AwxBuildTag() {}

    private static Properties load() {
        Properties properties = new Properties();
        ClassLoader loader = AwxBuildTag.class.getClassLoader();
        try (InputStream stream = loader.getResourceAsStream("git.properties")) {
            if (stream != null) {
                properties.load(stream);
            }
        } catch (Exception ignored) {
            // Metadata can be absent outside a packaged build.
        }
        try (InputStream stream = loader.getResourceAsStream("META-INF/build-info.properties")) {
            if (stream != null) {
                properties.load(stream);
            }
        } catch (Exception ignored) {
            // Keep git.properties values if Spring build metadata is unavailable.
        }
        return properties;
    }

    private static String computeTag() {
        String commit = PROPS.getProperty("git.commit.id.abbrev", UNKNOWN);
        if (commit.isBlank()) {
            commit = UNKNOWN;
        }
        String dirty = PROPS.getProperty("git.dirty", "");
        String worktree = PROPS.getProperty("awx.worktree", UNKNOWN);
        if (worktree.isBlank()) {
            worktree = UNKNOWN;
        }
        return commit + ("true".equals(dirty) ? "-dirty" : "") + " wt=" + worktree;
    }

    private static String computeBuildId() {
        String value = PROPS.getProperty("awx.build.id", UNKNOWN);
        return value.isBlank() ? UNKNOWN : value;
    }

    public static String tag() {
        return TAG;
    }

    public static String buildId() {
        return BUILD_ID;
    }

    public static String get(String key, String fallback) {
        String value = PROPS.getProperty(key);
        return value == null || value.isBlank() ? fallback : value;
    }
}
