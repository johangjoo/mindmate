package cloud.mindmate.companion;

import java.util.Arrays;
import java.util.Collections;
import java.util.HashSet;
import java.util.Locale;
import java.util.Set;

/** One picker category per HTML input. Only documents explicitly picked by the user are read. */
enum FileSelection {
    IMAGE("image/*", 10, "10MB 이하의 JPG, PNG, WebP 사진을 선택하세요.",
            "image/jpeg", "image/png", "image/webp"),
    AUDIO("audio/*", 10, "10MiB 이하의 WAV, MP3, M4A, WebM 음성 파일을 선택하세요.",
            "audio/wav", "audio/x-wav", "audio/wave", "audio/webm", "audio/mpeg",
            "audio/mp3", "audio/mp4", "audio/x-m4a", "audio/m4a"),
    PDF("application/pdf", 6, "6MiB 이하의 PDF를 선택하세요.", "application/pdf");

    final String filter;
    final int maxBytes;
    final String hint;
    final Set<String> types;

    FileSelection(String filter, int mebibytes, String hint, String... types) {
        this.filter = filter;
        this.maxBytes = mebibytes * 1024 * 1024;
        this.hint = hint;
        this.types = Collections.unmodifiableSet(new HashSet<>(Arrays.asList(types)));
    }

    static FileSelection fromAccepts(String[] accepts) {
        if (accepts == null) return null;
        FileSelection selected = null;
        for (String entry : accepts) {
            if (entry == null) continue;
            for (String token : entry.toLowerCase(Locale.ROOT).split(",")) {
                String type = token.trim();
                if (type.isEmpty()) continue;
                FileSelection next;
                if (IMAGE.types.contains(type) || IMAGE.filter.equals(type) || ".png".equals(type)
                        || ".jpg".equals(type) || ".jpeg".equals(type) || ".webp".equals(type)) next = IMAGE;
                // Chromium may expand a .webm extension to video/webm. Only audio is selectable.
                else if (AUDIO.types.contains(type) || AUDIO.filter.equals(type) || "video/webm".equals(type)
                        || "video/mp4".equals(type) || ".wav".equals(type) || ".mp3".equals(type)
                        || ".m4a".equals(type) || ".webm".equals(type)) next = AUDIO;
                else if (PDF.filter.equals(type) || ".pdf".equals(type)) next = PDF;
                else return null;
                if (selected != null && selected != next) return null;
                selected = next;
            }
        }
        return selected;
    }

    boolean validSize(long size) {
        return size >= (this == PDF ? 5 : 1) && size <= maxBytes;
    }

    // A provider can return less than five bytes on the first read.
    boolean validHeader(byte[] data, long offset, int size) {
        if (this == PDF && offset < 5) {
            for (int i = 0; i < size && offset + i < 5; i++) {
                if (data[i] != "%PDF-".charAt((int)offset + i)) return false;
            }
        }
        return true;
    }
}
