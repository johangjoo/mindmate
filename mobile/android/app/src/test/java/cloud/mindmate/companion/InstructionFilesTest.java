package cloud.mindmate.companion;

import java.nio.charset.StandardCharsets;
import java.util.Collections;

/** Run as a standalone JVM program with ApiPaths and FileSelection on the classpath. */
public final class InstructionFilesTest {
    private static int checked;

    private static void check(boolean value) {
        if (!value) throw new AssertionError("failed check " + (checked + 1));
        checked++;
    }

    public static void main(String[] args) {
        FileSelection pdf = FileSelection.fromAccepts(new String[]{"application/pdf"});
        check(pdf == FileSelection.PDF);
        check(pdf.filter.equals("application/pdf"));
        check(pdf.types.equals(Collections.singleton("application/pdf")));
        check(FileSelection.fromAccepts(new String[]{".PDF,application/pdf"}) == pdf);
        check(FileSelection.fromAccepts(new String[]{"application/pdf", ".jpg"}) == null);
        check(FileSelection.fromAccepts(new String[]{"application/pdf, audio/*"}) == null);
        check(FileSelection.fromAccepts(new String[]{"*/*"}) == null);
        check(FileSelection.fromAccepts(new String[]{"image/*", ".webp"}) == FileSelection.IMAGE);
        check(FileSelection.fromAccepts(new String[]{"video/webm", ".mp3"}) == FileSelection.AUDIO);
        check(FileSelection.AUDIO.validSize(10 * 1024 * 1024));
        check(!FileSelection.IMAGE.validSize(10 * 1024 * 1024 + 1));
        check(pdf.validSize(6 * 1024 * 1024));
        check(!pdf.validSize(6 * 1024 * 1024 + 1));
        check(!pdf.validSize(4));
        check(pdf.validHeader("%PD".getBytes(StandardCharsets.US_ASCII), 0, 3));
        check(pdf.validHeader("F-1.7".getBytes(StandardCharsets.US_ASCII), 3, 5));
        check(!pdf.validHeader("F_1.7".getBytes(StandardCharsets.US_ASCII), 3, 5));
        check(!pdf.validHeader("xxxxx".getBytes(StandardCharsets.US_ASCII), 0, 5));
        check(FileSelection.IMAGE.validHeader(new byte[1], 0, 1));

        for (String verb : new String[]{"GET", "POST", "DELETE", "PUT", "PATCH"}) {
            for (String path : new String[]{"/instructions", "/instructions/generate", "/instructions/edit",
                    "/instructions/edit?x=1", "/instructions/edit/", "/instructions/edit/apply",
                    "/instructions/1724682c-70f4-44b9-8424-2ea94301ad7e/apply",
                    "/instructions/generate?x=1", "/instructions/generate/", "/profile", "/voices"}) {
                boolean upload = "POST".equals(verb) && ("/instructions".equals(path) || "/instructions/generate".equals(path)
                        || "/instructions/edit".equals(path));
                if (path.startsWith("/instructions/edit")) check(ApiPaths.allowed(verb, path) == upload);
                check(ApiPaths.maxJsonBytes(verb, path) == (upload ? 8 * 1024 * 1024 + 65536 : 65536));
                check(ApiPaths.pdfError(verb,path,413,"PDF_PAGE_LIMIT") == upload);
                check(ApiPaths.pdfError(verb,path,413,"PDF_TEXT_LIMIT") == upload);
                check(ApiPaths.pdfError(verb,path,422,"PDF_PASSWORD") == upload);
                check(ApiPaths.pdfError(verb,path,422,"PDF_NO_TEXT") == upload);
                check(ApiPaths.pdfError(verb,path,422,"PDF_UNREADABLE") == upload);
                check(!ApiPaths.pdfError(verb,path,413,"PDF_PASSWORD"));
                check(!ApiPaths.pdfError(verb,path,422,null));
                check(!ApiPaths.pdfError(verb,path,422,"internal data"));
                if (upload) check(ApiPaths.allowed(verb, path));
            }
        }
        System.out.println("Passed " + checked + " picker and request checks");
    }
}
