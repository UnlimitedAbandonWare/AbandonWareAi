package com.example.lms.assist;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import static org.junit.jupiter.api.Assertions.*;

/** Offline: call the real source formatter, never ChatService, camera or a provider. */
class PhotoAnswerQualityR6Test {
    @Test void projectSharedSyntheticCasesAndBindSourceBytes() throws Exception {
        Path root=Path.of(System.getProperty("photo.r6.root",".")).toAbsolutePath().normalize();
        var mapper=new ObjectMapper();
        Path fixture=root.resolve("src/test/fixtures/photo-answer-quality-r6.json");
        var input=mapper.readTree(fixture.toFile());
        var rows=new ArrayList<Object>();
        for(var c:input.path("cases")){
            String raw=c.path("raw").asText();
            String answer=NovaFocusAnswerService.userAnswerText(raw,true);
            var row=new LinkedHashMap<String,Object>();
            row.put("id",c.path("id").asText());row.put("text",answer);
            row.put("partial",NovaFocusAnswerService.userAnswerText(raw,false));
            rows.add(row);
            assertFalse(answer.isBlank(),c.path("id").asText());
            assertEquals(raw,NovaFocusAnswerService.boundDisplay(raw,10),"the renderer owns scrolling");
        }
        var report=new LinkedHashMap<String,Object>();
        report.put("schema","photo-answer-quality-r6.projections.v1");
        var sources=new LinkedHashMap<String,String>();
        for(String name:new String[]{"main/java/com/example/lms/assist/NovaFocusAnswerService.java",
                "main/resources/static/assets/display/display-focus.js","main/resources/static/assets/display/display-focus-flow.js",
                "main/resources/static/assets/display/meta/receiver.js","src/test/fixtures/photo-answer-quality-r6.json"})
            sources.put(name,HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(Files.readAllBytes(root.resolve(name)))));
        report.put("sources",sources);report.put("cases",rows);
        report.put("providerCalls",0);report.put("cameraCalls",0);report.put("priceSearchCalls",0);
        String output=System.getProperty("photo.r6.output");
        assertNotNull(output,"set photo.r6.output to an owned evidence file");
        Files.createDirectories(Path.of(output).getParent());
        mapper.writerWithDefaultPrettyPrinter().writeValue(Path.of(output).toFile(),report);
    }
}

