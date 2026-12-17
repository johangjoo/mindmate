package cloud.mindmate.companion;

/** Paths appended only after the authenticated user ID on the fixed TLS endpoint. */
final class ApiPaths {
    private static final String PRESET = "/instructions/[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}";
    private static boolean instructionUpload(String verb, String path) {
        return "POST".equals(verb) && ("/instructions".equals(path) || "/instructions/generate".equals(path)
                || "/instructions/edit".equals(path));
    }
    static int maxJsonBytes(String verb, String path) {
        return instructionUpload(verb, path) ? 8 * 1024 * 1024 + 64 * 1024 : 64 * 1024;
    }
    static boolean pdfError(String verb, String path, int status, String code) {
        if (!instructionUpload(verb, path)) return false;
        if (status == 413) return "PDF_PAGE_LIMIT".equals(code) || "PDF_TEXT_LIMIT".equals(code);
        return status == 422 && ("PDF_PASSWORD".equals(code) || "PDF_NO_TEXT".equals(code)
                || "PDF_UNREADABLE".equals(code));
    }
    static boolean allowed(String verb, String p) {
        if(p.length()>2048 || p.contains("..") || p.contains("#") || p.contains("\\"))return false;
        switch(verb){
            case "GET":
                if(p.equals("/instructions"))return true;
                return p.isEmpty() || p.matches("/(profile|response-language|memory-pending/status|task-processing/status|sessions|device|proactive-settings|reminder-deliveries|task-notices|exhibition/reminders|voices|voices/preferences|avatars|avatars/current)")
                    || p.matches("/(voices|avatars)/[a-zA-Z0-9_-]{1,128}")
                    || p.matches("/avatars/[a-f0-9]{32}/assets/(idle|talk_1|talk_2)\\.png")
                    || p.matches("/inference/tts/voices/previews/[a-f0-9]{48}")
                    || p.matches("/usage-sessions\\?limit=20(&before=[a-fA-F0-9-]{36})?")
                    || p.equals("/facts?include_expired=true")
                    || p.equals("/future-tasks?limit=500")
                    || p.matches("/future-tasks\\?bucket=pending_(upcoming|overdue)&limit=\\d{1,3}&offset=\\d{1,10}");
            case "POST":
                return p.equals("/exhibition/reminders")
                    || instructionUpload(verb, p)
                    || p.matches(PRESET + "/apply")
                    || p.matches("/sessions/[A-Za-z0-9_-]{1,128}/extract")
                    || p.matches("/reminder-deliveries/[A-Za-z0-9_-]{1,128}/received")
                    || p.matches("/task-notices/[a-f0-9]{32}/(seen|dismiss)")
                    || p.matches("/(avatars|voices)\\?name=[a-zA-Z0-9%_!~'()*+.\\-]+")
                    || p.matches("/inference/tts/voices/[a-f0-9]{32}/preview\\?revision=\\d+");
            case "PUT":
                return p.matches("/(response-language|proactive-settings|voices/preferences|avatars/selection)");
            case "PATCH":
                if(p.equals("/profile"))return true;
                // Intentional fallthrough. Both verbs share the item routes.
            case "DELETE":
                return p.matches("/(facts|future-tasks)/[A-Za-z0-9_-]{1,128}")
                    || ("DELETE".equals(verb) && p.matches(PRESET))
                    || p.matches("/voices/[A-Za-z0-9_-]{1,128}\\?require_unselected=true")
                    || ("DELETE".equals(verb) && p.matches("/avatars/[0-9a-f]{32}"));
            default:return false;
        }
    }
}
