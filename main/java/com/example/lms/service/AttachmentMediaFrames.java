package com.example.lms.service;

import com.example.lms.service.chat.ChatRunExecutionContext;
import dev.langchain4j.data.message.ImageContent;
import org.springframework.web.multipart.MultipartFile;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;

/** Request-scoped visual inputs from owner-validated local attachments. */
public final class AttachmentMediaFrames {
    public static final long MAX_VIDEO_BYTES = 64L * 1024 * 1024;
    private static final int MAX_IMAGE_BYTES = 1_048_576;
    private static final int MAX_DURATION_SECONDS = 180;
    private static final Semaphore DECODERS = new Semaphore(2);
    private static final double[] SAMPLE_FRACTIONS = {0.1, 0.5, 0.85};

    private AttachmentMediaFrames() { }

    record Frame(double requestedOffsetSeconds, ImageContent image) { }

    public static boolean isSupportedVideo(String name, String type) {
        String extension = name == null ? "" : name.toLowerCase(Locale.ROOT);
        String mediaType = type == null ? "" : type.toLowerCase(Locale.ROOT);
        return (extension.endsWith(".mp4") || extension.endsWith(".m4v") || extension.endsWith(".mov"))
                && (mediaType.isEmpty() || mediaType.equals("application/octet-stream")
                        || mediaType.equals("video/mp4") || mediaType.equals("video/x-m4v")
                        || mediaType.equals("video/quicktime"));
    }

    /** Check the leading ISO BMFF box before admitting a larger upload. */
    public static boolean hasVideoContainerHeader(MultipartFile file) {
        if (file == null || !isSupportedVideo(file.getOriginalFilename(), file.getContentType())) return false;
        try (var in = file.getInputStream()) {
            byte[] header = in.readNBytes(12);
            return header.length == 12 && header[4] == 'f' && header[5] == 't'
                    && header[6] == 'y' && header[7] == 'p';
        } catch (IOException unavailable) {
            return false;
        }
    }

    static List<Frame> read(Path input, String name, String type, long deadline) throws IOException, InterruptedException {
        ChatRunExecutionContext.throwIfCancelled();
        if (input == null || !Files.isRegularFile(input, LinkOption.NOFOLLOW_LINKS)) return List.of();
        if (isSupportedVideo(name, type)) {
            if (Files.size(input) > MAX_VIDEO_BYTES || !DECODERS.tryAcquire()) return List.of();
            try {
                return decodeVideo(input.toAbsolutePath(), deadline);
            } finally {
                DECODERS.release();
            }
        }
        if (!isSupportedImage(type)) return List.of();
        byte[] data = boundedBytes(input);
        return hasImageSignature(data, type) ? List.of(new Frame(-1, asImage(data, type))) : List.of();
    }

    static boolean isSupportedImage(String type) {
        return "image/jpeg".equals(type) || "image/png".equals(type) || "image/webp".equals(type);
    }

    private static boolean hasImageSignature(byte[] data, String type) {
        if (data.length < 12) return false;
        return switch (type) {
            case "image/jpeg" -> (data[0] & 0xff) == 0xff && (data[1] & 0xff) == 0xd8;
            case "image/png" -> (data[0] & 0xff) == 0x89 && data[1] == 'P' && data[2] == 'N' && data[3] == 'G';
            case "image/webp" -> data[0] == 'R' && data[1] == 'I' && data[2] == 'F' && data[3] == 'F'
                    && data[8] == 'W' && data[9] == 'E' && data[10] == 'B' && data[11] == 'P';
            default -> false;
        };
    }

    private static List<Frame> decodeVideo(Path input, long deadline) throws IOException, InterruptedException {
        Path scratch = Files.createTempDirectory("awx-attachment-frames-");
        Path probe = scratch.resolve("duration");
        Path sample = scratch.resolve("frame.jpg");
        try {
            if (!run(List.of("ffprobe", "-v", "error", "-protocol_whitelist", "file", "-f", "mov",
                    "-enable_drefs", "0", "-use_absolute_path", "0", "-show_entries", "format=duration",
                    "-of", "default=nw=1:nk=1", input.toString()), probe, deadline)) return List.of();
            double duration = Double.parseDouble(Files.readString(probe).strip());
            if (!Double.isFinite(duration) || duration <= 0 || duration > MAX_DURATION_SECONDS) return List.of();
            var frames = new ArrayList<Frame>(SAMPLE_FRACTIONS.length);
            for (double fraction : SAMPLE_FRACTIONS) {
                double offset = fraction * duration;
                Files.deleteIfExists(sample);
                if (!run(decodeCommand(input, sample, offset), null, deadline)) break;
                byte[] data = boundedBytes(sample);
                if (data.length > 0) frames.add(new Frame(offset, asImage(data, "image/jpeg")));
            }
            return List.copyOf(frames);
        } catch (NumberFormatException unreadableDuration) {
            return List.of();
        } finally {
            Files.deleteIfExists(sample);
            Files.deleteIfExists(probe);
            Files.deleteIfExists(scratch);
        }
    }

    private static List<String> decodeCommand(Path input, Path sample, double offset) {
        return List.of("ffmpeg", "-v", "error", "-nostdin", "-protocol_whitelist", "file",
                "-f", "mov", "-enable_drefs", "0", "-use_absolute_path", "0", "-threads", "1",
                "-ss", String.format(Locale.ROOT, "%.3f", offset), "-i", input.toString(),
                "-map", "0:v:0", "-frames:v", "1", "-filter_threads", "1",
                "-vf", "scale=960:960:force_original_aspect_ratio=decrease:force_divisible_by=2",
                "-threads", "1", "-q:v", "4", "-fs", Integer.toString(MAX_IMAGE_BYTES),
                "-f", "image2", "-update", "1", sample.toString());
    }

    private static boolean run(List<String> command, Path output, long deadline)
            throws IOException, InterruptedException {
        ChatRunExecutionContext.throwIfCancelled();
        if (deadline - System.nanoTime() <= 0) return false;
        ProcessBuilder builder = new ProcessBuilder(command).redirectError(ProcessBuilder.Redirect.DISCARD)
                .redirectOutput(output == null ? ProcessBuilder.Redirect.DISCARD
                        : ProcessBuilder.Redirect.to(output.toFile()));
        builder.environment().keySet().removeIf(key -> !List.of("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP",
                "TMPDIR").contains(key.toUpperCase(Locale.ROOT)));
        Process process = builder.start();
        try {
            process.getOutputStream().close();
            long remaining;
            while ((remaining = deadline - System.nanoTime()) > 0) {
                ChatRunExecutionContext.throwIfCancelled();
                if (process.waitFor(Math.min(remaining, TimeUnit.MILLISECONDS.toNanos(200)), TimeUnit.NANOSECONDS)) {
                    return process.exitValue() == 0;
                }
            }
            return false;
        } finally {
            if (process.isAlive()) {
                process.destroyForcibly();
                process.waitFor(500, TimeUnit.MILLISECONDS);
            }
        }
    }

    private static byte[] boundedBytes(Path path) throws IOException {
        if (!Files.isRegularFile(path, LinkOption.NOFOLLOW_LINKS) || Files.size(path) > MAX_IMAGE_BYTES) {
            return new byte[0];
        }
        try (var in = Files.newInputStream(path)) {
            byte[] data = in.readNBytes(MAX_IMAGE_BYTES + 1);
            return data.length <= MAX_IMAGE_BYTES ? data : new byte[0];
        }
    }

    private static ImageContent asImage(byte[] data, String mimeType) {
        return ImageContent.from(Base64.getEncoder().encodeToString(data), mimeType);
    }
}
