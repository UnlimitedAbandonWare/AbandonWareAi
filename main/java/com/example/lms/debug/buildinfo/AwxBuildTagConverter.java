package com.example.lms.debug.buildinfo;

import ch.qos.logback.classic.pattern.ClassicConverter;
import ch.qos.logback.classic.spi.ILoggingEvent;

/** Resolves the awxBuild conversion word used by logback-spring.xml. */
public class AwxBuildTagConverter extends ClassicConverter {
    @Override
    public String convert(ILoggingEvent event) {
        return AwxBuildTag.tag();
    }
}
