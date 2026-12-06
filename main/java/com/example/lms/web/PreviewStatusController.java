package com.example.lms.web;

import com.example.lms.debug.buildinfo.AwxBuildTag;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.FileAlreadyExistsException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.core.io.ClassPathResource;
import org.springframework.http.MediaType;
import org.springframework.security.web.csrf.CsrfToken;
import org.springframework.stereotype.Controller;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.ResponseBody;
import org.springframework.web.util.HtmlUtils;

@Controller
@ConditionalOnProperty(name = "awx.runtime.role", havingValue = "preview")
public class PreviewStatusController {
    private final Path directory;
    private final ObjectMapper json;

    public PreviewStatusController(@Value("${awx.preview.state-dir}") Path directory, ObjectMapper json) {
        this.directory = directory.toAbsolutePath().normalize();
        this.json = json;
    }

    @GetMapping(value = "/preview", produces = MediaType.TEXT_HTML_VALUE)
    @ResponseBody
    public String page(CsrfToken csrf) throws IOException {
        String html = new ClassPathResource("templates/preview-status.html").getContentAsString(StandardCharsets.UTF_8);
        return html.replace("<!-- CSRF_INPUT -->", "<input type=\"hidden\" name=\""
                + HtmlUtils.htmlEscape(csrf.getParameterName()) + "\" value=\""
                + HtmlUtils.htmlEscape(csrf.getToken()) + "\">");
    }

    @GetMapping(value = "/preview/status", produces = MediaType.APPLICATION_JSON_VALUE)
    @ResponseBody
    public JsonNode status() {
        var status = json.createObjectNode();
        status.set("deployment", readStatus());
        status.put("runningBuild", AwxBuildTag.buildId());
        status.put("runningCommit", AwxBuildTag.get("git.commit.id.full", AwxBuildTag.get("git.commit.id", "unknown")));
        status.put("refreshQueued", Files.exists(directory.resolve("refresh.request")));
        status.put("now", Instant.now().toEpochMilli());
        return status;
    }

    @PostMapping("/preview/refresh")
    public String requestRefresh() throws IOException {
        try {
            Files.createFile(directory.resolve("refresh.request"));
        } catch (FileAlreadyExistsException pending) {
            // The existing marker already requests the same operation.
        }
        return "redirect:/preview";
    }

    private JsonNode readStatus() {
        Path status = directory.resolve("status.json");
        try {
            if (Files.isRegularFile(status) && Files.size(status) <= 64 * 1024) {
                return json.readTree(status.toFile());
            }
        } catch (IOException invalidStatus) {
            // Report unavailable during startup or when a receipt cannot be read.
        }
        return json.createObjectNode().put("result", "STATUS_UNAVAILABLE");
    }
}
