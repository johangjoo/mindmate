package cloud.mindmate.companion;

import android.Manifest;
import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.AssetManager;
import android.database.Cursor;
import android.graphics.Color;
import android.graphics.Insets;
import android.net.Uri;
import android.net.http.SslError;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.Message;
import android.os.Process;
import android.provider.DocumentsContract;
import android.provider.MediaStore;
import android.provider.OpenableColumns;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.webkit.ConsoleMessage;
import android.webkit.CookieManager;
import android.webkit.GeolocationPermissions;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.ServiceWorkerClient;
import android.webkit.ServiceWorkerController;
import android.webkit.ServiceWorkerWebSettings;
import android.webkit.SslErrorHandler;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebMessage;
import android.webkit.WebMessagePort;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.TextView;
import android.widget.Toast;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** A local-only UI. ApiBridge alone owns authenticated remote requests. */
public final class MainActivity extends Activity {
    private static final String HOST = "appassets.androidplatform.net";
    private static final Uri ORIGIN = Uri.parse("https://" + HOST + "/");
    private static final int PICK_DOCUMENT = 4101;
    private static final int REQUEST_AUDIO = 4102;
    private static final int MAX_MESSAGE_CHARS = 16 * 1024 * 1024;
    private static final String CSP = "default-src 'none'; script-src 'self'; "
            + "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
            + "media-src 'self' blob: data:; font-src 'self' data:; "
            + "connect-src 'self' blob:; manifest-src 'self'; worker-src 'none'; "
            + "frame-src 'none'; object-src 'none'; base-uri 'none'; "
            + "form-action 'none'; frame-ancestors 'none'";
    private static final Set<String> ROOT_ASSETS = new HashSet<>(Arrays.asList(
            "index.html", "manifest.webmanifest", "icon.svg", "icon-192.png",
            "icon-512.png", "apple-touch-icon.png"));

    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final ExecutorService fileChecks = Executors.newSingleThreadExecutor();
    private WebView webView;
    private FrameLayout root;
    private WebMessagePort nativePort;
    private ApiBridge bridge;
    private long pageGeneration;
    private boolean destroyed;
    private boolean resumed;
    private boolean pageFailed;
    private VoiceRecorder recorder;
    private long captureId = -1;
    private long audioGeneration;
    private boolean nativeAudioPrompt;
    private boolean audioGrantOnResume;
    private ValueCallback<Uri[]> pendingFile;
    private long fileGeneration;
    private boolean filePickerActive;
    private boolean usingPhotoPicker;
    private FileSelection fileType;
    private Object backCallback;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
        WebView.setWebContentsDebuggingEnabled(false);
        root = new FrameLayout(this);
        root.setBackgroundColor(Color.rgb(250, 248, 245));
        webView = new WebView(this);
        webView.setBackgroundColor(Color.rgb(250, 248, 245));
        root.addView(webView, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        setContentView(root);
        applyInsets();
        configureWebView();
        if (Build.VERSION.SDK_INT >= 33) {
            backCallback = BackApi33.register(this, this::goBackOrFinish);
        }
        // Saved WebView state and external intents must never choose a URL.
        webView.loadUrl(ORIGIN.toString());
    }

    private void applyInsets() {
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
            root.setOnApplyWindowInsetsListener((view, insets) -> {
                Insets safe = insets.getInsets(WindowInsets.Type.systemBars()
                        | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                view.setPadding(safe.left, safe.top, safe.right, safe.bottom);
                return WindowInsets.CONSUMED;
            });
            root.requestApplyInsets();
        }
        // API 29 keeps the platform's fitted content area and adjustResize IME.
    }

    @SuppressWarnings("deprecation")
    private void configureWebView() {
        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setAllowFileAccessFromFileURLs(false);
        settings.setAllowUniversalAccessFromFileURLs(false);
        settings.setJavaScriptCanOpenWindowsAutomatically(false);
        settings.setSupportMultipleWindows(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setBlockNetworkLoads(true);
        settings.setCacheMode(WebSettings.LOAD_NO_CACHE);
        settings.setGeolocationEnabled(false);
        settings.setMediaPlaybackRequiresUserGesture(true);
        settings.setSafeBrowsingEnabled(true);
        CookieManager.getInstance().setAcceptCookie(false);
        CookieManager.getInstance().setAcceptThirdPartyCookies(webView, false);
        ServiceWorkerController workers = ServiceWorkerController.getInstance();
        ServiceWorkerWebSettings workerSettings = workers.getServiceWorkerWebSettings();
        workerSettings.setAllowContentAccess(false);
        workerSettings.setAllowFileAccess(false);
        workerSettings.setBlockNetworkLoads(true);
        workers.setServiceWorkerClient(new BlockedServiceWorkers());
        webView.setDownloadListener((url, agent, disposition, mime, length) -> { });
        webView.setWebViewClient(new LocalClient());
        webView.setWebChromeClient(new LocalChrome());
    }

    private static boolean localOrigin(Uri uri) {
        return uri != null && "https".equals(uri.getScheme())
                && HOST.equals(uri.getEncodedAuthority());
    }

    private static boolean localDocument(Uri uri) {
        if (!localOrigin(uri)) return false;
        String path = uri.getEncodedPath();
        return path == null || path.isEmpty() || "/".equals(path) || "/index.html".equals(path);
    }

    private boolean currentDocument() {
        return !destroyed && webView != null && !pageFailed
                && localDocument(Uri.parse(webView.getUrl() == null ? "" : webView.getUrl()));
    }

    /** Never return null: even a missing packaged file must not hit the network. */
    private WebResourceResponse localResource(Uri uri, String method) {
        if (!localOrigin(uri) || !"GET".equals(method)) return denied(403);
        String path = uri.getEncodedPath();
        if (path == null || path.isEmpty() || "/".equals(path)) path = "/index.html";
        if (path.length() > 512 || !path.matches("/[A-Za-z0-9_./-]+")) return denied(403);
        String name = path.substring(1);
        for (String segment : name.split("/", -1)) {
            if (segment.isEmpty() || ".".equals(segment) || "..".equals(segment)) return denied(403);
        }
        boolean allowed = ROOT_ASSETS.contains(name)
                || name.startsWith("assets/") || name.startsWith("voice-previews/");
        String mime = mimeFor(name);
        if (!allowed || mime == null) return denied(404);
        try {
            InputStream stream = getAssets().open("web/" + name, AssetManager.ACCESS_STREAMING);
            Map<String, String> headers = securityHeaders();
            return new WebResourceResponse(mime, textMime(mime) ? "UTF-8" : null,
                    200, "OK", headers, stream);
        } catch (IOException | RuntimeException ignored) {
            return denied(404);
        }
    }

    private static String mimeFor(String name) {
        String lower = name.toLowerCase(Locale.ROOT);
        if (lower.endsWith(".html")) return "text/html";
        if (lower.endsWith(".js")) return "text/javascript";
        if (lower.endsWith(".css")) return "text/css";
        if (lower.endsWith(".svg")) return "image/svg+xml";
        if (lower.endsWith(".png")) return "image/png";
        if (lower.endsWith(".jpg") || lower.endsWith(".jpeg")) return "image/jpeg";
        if (lower.endsWith(".webp")) return "image/webp";
        if (lower.endsWith(".mp3")) return "audio/mpeg";
        if (lower.endsWith(".wav")) return "audio/wav";
        if (lower.endsWith(".woff2")) return "font/woff2";
        if (lower.endsWith(".woff")) return "font/woff";
        if (lower.endsWith(".webmanifest")) return "application/manifest+json";
        return null;
    }

    private static boolean textMime(String mime) {
        return mime.startsWith("text/") || mime.equals("image/svg+xml")
                || mime.equals("application/manifest+json");
    }

    private static Map<String, String> securityHeaders() {
        Map<String, String> headers = new HashMap<>();
        headers.put("Cache-Control", "no-store");
        headers.put("X-Content-Type-Options", "nosniff");
        headers.put("X-Frame-Options", "DENY");
        headers.put("Referrer-Policy", "no-referrer");
        headers.put("Cross-Origin-Resource-Policy", "same-origin");
        headers.put("Content-Security-Policy", CSP);
        headers.put("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(), usb=()");
        return headers;
    }

    private static WebResourceResponse denied(int status) {
        byte[] body = (status == 404 ? "Not found" : "Blocked").getBytes(StandardCharsets.UTF_8);
        return new WebResourceResponse("text/plain", "UTF-8", status,
                status == 404 ? "Not Found" : "Forbidden", securityHeaders(), new ByteArrayInputStream(body));
    }

    private final class LocalClient extends WebViewClient {
        @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            return !request.isForMainFrame() || !localDocument(request.getUrl());
        }

        @SuppressWarnings("deprecation")
        @Override public boolean shouldOverrideUrlLoading(WebView view, String url) {
            return !localDocument(Uri.parse(url));
        }

        @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
            return localResource(request.getUrl(), request.getMethod());
        }

        @SuppressWarnings("deprecation")
        @Override public WebResourceResponse shouldInterceptRequest(WebView view, String url) {
            return localResource(Uri.parse(url), "GET");
        }

        @Override public void onPageStarted(WebView view, String url, android.graphics.Bitmap icon) {
            pageGeneration++;
            pageFailed = false;
            closeChannel();
            cancelFile();
            if (!localDocument(Uri.parse(url))) {
                pageFailed = true;
                view.stopLoading();
            }
        }

        @Override public void onPageFinished(WebView view, String url) {
            // The document accepts one port. A repeated finish must keep it alive.
            if (nativePort == null && currentDocument() && localDocument(Uri.parse(url))) connectChannel();
        }

        @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            if (request.isForMainFrame()) {
                pageFailed = true;
                closeChannel();
            }
        }

        @Override public void onReceivedSslError(WebView view, SslErrorHandler handler, SslError error) {
            handler.cancel();
        }

        @Override public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
            pageFailed = true;
            closeChannel();
            cancelFile();
            root.removeView(view);
            view.destroy();
            webView = null;
            TextView error = new TextView(MainActivity.this);
            error.setText("화면이 종료되었습니다. 앱을 다시 열어 주세요.");
            error.setPadding(24, 24, 24, 24);
            root.addView(error);
            return true;
        }
    }

    private void connectChannel() {
        closeChannel();
        if (!currentDocument()) return;
        final long generation = pageGeneration;
        final WebMessagePort[] ports = webView.createWebMessageChannel();
        final WebMessagePort port = ports[0];
        final ApiBridge connection;
        try {
            connection = new ApiBridge(getApplicationContext());
        } catch (RuntimeException ignored) {
            port.close();
            ports[1].close();
            return;
        }
        nativePort = port;
        bridge = connection;
        port.setWebMessageCallback(new WebMessagePort.WebMessageCallback() {
            @Override public void onMessage(WebMessagePort sender, WebMessage message) {
                if (generation != pageGeneration || nativePort != port || bridge != connection || !currentDocument()) return;
                WebMessagePort[] attached = message.getPorts();
                if (attached != null && attached.length != 0) {
                    for (WebMessagePort extra : attached) extra.close();
                    return;
                }
                String json = message.getData();
                if (json == null || json.length() > MAX_MESSAGE_CHARS) return;
                // Keep local recordings out of the HTTP bridge entirely.
                if (json.startsWith("capture:")) {
                    if (json.length() <= 128) handleCapture(json.substring(8));
                    return;
                }
                try {
                    connection.handle(json, reply -> mainHandler.post(() -> {
                        if (destroyed || generation != pageGeneration || nativePort != port
                                || bridge != connection || !currentDocument() || reply == null
                                || reply.length() > MAX_MESSAGE_CHARS) return;
                        try { port.postMessage(new WebMessage(reply)); }
                        catch (RuntimeException ignored) { /* Page/port already closed. */ }
                    }));
                } catch (RuntimeException ignored) {
                    // Never expose exception text, credentials or payloads to the UI/log.
                }
            }
        }, mainHandler);
        try {
            webView.postWebMessage(new WebMessage("mindmate:connect", new WebMessagePort[]{ports[1]}), ORIGIN);
        } catch (RuntimeException ignored) {
            try { ports[1].close(); } catch (RuntimeException unused) { }
            closeChannel();
        }
    }

    private void closeChannel() {
        cancelCapture();
        WebMessagePort oldPort = nativePort;
        ApiBridge oldBridge = bridge;
        nativePort = null;
        bridge = null;
        if (oldPort != null) {
            try { oldPort.close(); } catch (RuntimeException ignored) { }
        }
        if (oldBridge != null) {
            try { oldBridge.close(); } catch (RuntimeException ignored) { }
        }
    }

    private final class LocalChrome extends WebChromeClient {
        @Override public boolean onConsoleMessage(ConsoleMessage message) { return true; }
        @Override public boolean onCreateWindow(WebView view, boolean dialog, boolean userGesture, Message result) { return false; }
        @Override public void onGeolocationPermissionsShowPrompt(String origin, GeolocationPermissions.Callback callback) {
            callback.invoke(origin, false, false);
        }

        @Override public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
            FileSelection requested = FileSelection.fromAccepts(params.getAcceptTypes());
            if (!resumed || !currentDocument() || filePickerActive || captureId >= 0 || params.getMode() != FileChooserParams.MODE_OPEN
                    || requested == null) {
                callback.onReceiveValue(null);
                return true;
            }
            cancelFile();
            pendingFile = callback;
            fileType = requested;
            fileGeneration = pageGeneration;
            boolean image = requested == FileSelection.IMAGE;
            filePickerActive = true;
            usingPhotoPicker = false;
            if (image && Build.VERSION.SDK_INT >= 33) {
                try {
                    usingPhotoPicker = true;
                    startActivityForResult(new Intent(MediaStore.ACTION_PICK_IMAGES)
                            .setType("image/*"), PICK_DOCUMENT);
                    return true;
                } catch (ActivityNotFoundException | SecurityException ignored) {
                    usingPhotoPicker = false;
                }
            }
            Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
            intent.addCategory(Intent.CATEGORY_OPENABLE);
            intent.setType(requested.filter);
            intent.putExtra(Intent.EXTRA_MIME_TYPES, requested.types.toArray(new String[0]));
            intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, false);
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            try {
                startActivityForResult(intent, PICK_DOCUMENT);
            } catch (ActivityNotFoundException | SecurityException ignored) {
                filePickerActive = false;
                cancelFile();
                Toast.makeText(MainActivity.this, "파일 선택기를 열 수 없습니다.", Toast.LENGTH_SHORT).show();
            }
            return true;
        }

    }

    @Override protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != PICK_DOCUMENT) return;
        filePickerActive = false;
        final boolean fromPhotos = usingPhotoPicker;
        usingPhotoPicker = false;
        if (pendingFile == null) return;
        if (resultCode != RESULT_OK || data == null || fileGeneration != pageGeneration || !currentDocument()
                || (!fromPhotos && (data.getFlags() & Intent.FLAG_GRANT_READ_URI_PERMISSION) == 0)
                || data.getClipData() != null && data.getClipData().getItemCount() != 1) {
            cancelFile();
            return;
        }
        final Uri uri = data.getData() != null ? data.getData()
                : data.getClipData() != null ? data.getClipData().getItemAt(0).getUri() : null;
        final ValueCallback<Uri[]> callback = pendingFile;
        final long generation = fileGeneration;
        final FileSelection selection = fileType;
        fileChecks.execute(() -> {
            boolean valid = validChosenDocument(uri, selection, fromPhotos);
            mainHandler.post(() -> {
                if (pendingFile != callback) return;
                pendingFile = null;
                fileType = null;
                if (!valid && generation == pageGeneration && currentDocument()) {
                    Toast.makeText(MainActivity.this, selection.hint, Toast.LENGTH_LONG).show();
                }
                callback.onReceiveValue(valid && generation == pageGeneration && currentDocument()
                        ? new Uri[]{uri} : null);
            });
        });
    }

    private boolean validChosenDocument(Uri uri, FileSelection selection, boolean fromPhotos) {
        try {
            if (uri == null || !"content".equals(uri.getScheme()) || uri.getEncodedAuthority() == null
                    || uri.getEncodedAuthority().contains("@") || uri.getEncodedAuthority().contains(":")
                    || uri.getAuthority().startsWith(getPackageName())
                    || (fromPhotos ? !MediaStore.AUTHORITY.equals(uri.getAuthority())
                            : !DocumentsContract.isDocumentUri(this, uri))
                    || checkUriPermission(uri, Process.myPid(), Process.myUid(), Intent.FLAG_GRANT_READ_URI_PERMISSION)
                    != PackageManager.PERMISSION_GRANTED) return false;
            String mime = getContentResolver().getType(uri);
            if (mime == null || !selection.types.contains(mime.toLowerCase(Locale.ROOT))) return false;
            try (Cursor cursor = getContentResolver().query(uri, new String[]{OpenableColumns.SIZE}, null, null, null)) {
                if (cursor != null && cursor.moveToFirst() && !cursor.isNull(0)) {
                    long size = cursor.getLong(0);
                    if (!selection.validSize(size)) return false;
                }
            }
            // Providers may omit or misreport size. Bound the actual stream too.
            try (InputStream input = getContentResolver().openInputStream(uri)) {
                if (input == null) return false;
                byte[] buffer = new byte[8192];
                long count = 0;
                long deadline = android.os.SystemClock.elapsedRealtime() + 30000;
                int read;
                while ((read = input.read(buffer)) != -1) {
                    if (!selection.validHeader(buffer, count, read)) return false;
                    count += read;
                    if (count > selection.maxBytes || Thread.currentThread().isInterrupted()
                            || android.os.SystemClock.elapsedRealtime() > deadline) return false;
                }
                return selection.validSize(count);
            }
        } catch (IOException | RuntimeException ignored) {
            return false;
        }
    }

    private void cancelFile() {
        ValueCallback<Uri[]> callback = pendingFile;
        pendingFile = null;
        fileType = null;
        if (callback != null) callback.onReceiveValue(null);
    }

    private void handleCapture(String message) {
        final JSONObject packet;
        try { packet = new JSONObject(message); } catch (JSONException ignored) { return; }
        long id = packet.optLong("id", -1);
        if (id < 1) return;
        String action = packet.optString("action");
        if ("start".equals(action)) {
            if (!resumed || nativeAudioPrompt || captureId != -1 || filePickerActive) {
                captureReply(id, "finished", "busy", "");
                return;
            }
            captureId = id;
            audioGeneration = pageGeneration;
            if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
                startCapture();
            } else {
                nativeAudioPrompt = true;
                try {
                    requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQUEST_AUDIO);
                } catch (RuntimeException ignored) {
                    nativeAudioPrompt = false;
                    failCapture("denied");
                }
            }
        } else if (id == captureId) {
            if ("cancel".equals(action)) cancelCapture();
            if ("stop".equals(action) && recorder != null) recorder.stop();
        }
    }

    private void captureReply(long id, String state, String error, String data) {
        if (nativePort == null || !currentDocument()) return;
        try {
            JSONObject reply = new JSONObject().put("kind", "capture").put("id", id)
                    .put("state", state).put("error", error).put("data", data);
            nativePort.postMessage(new WebMessage(reply.toString()));
        } catch (JSONException | RuntimeException ignored) {
            if (id == captureId) cancelCapture();
        }
    }

    @Override public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(requestCode, permissions, results);
        if (requestCode != REQUEST_AUDIO) return;
        nativeAudioPrompt = false;
        if (captureId < 0) return;
        if (results.length == 1 && results[0] == PackageManager.PERMISSION_GRANTED
                && audioGeneration == pageGeneration && currentDocument()) {
            if (resumed) startCapture();
            else audioGrantOnResume = true;
        }
        else failCapture("denied");
    }

    private void startCapture() {
        audioGrantOnResume = false;
        if (captureId < 0 || recorder != null) return;
        if (!resumed || audioGeneration != pageGeneration || !currentDocument()) {
            failCapture("interrupted");
            return;
        }
        long id = captureId;
        VoiceRecorder active = new VoiceRecorder();
        recorder = active;
        try {
            active.start(ignored -> {
                if (recorder == active) captureReply(id, "recording", "", "");
            }, (error, wav) -> {
                if (recorder != active) return;
                recorder = null;
                captureId = -1;
                captureReply(id, "finished", error, wav);
            });
        } catch (RuntimeException ignored) {
            failCapture("failed");
        }
    }

    private void cancelCapture() {
        captureId = -1;
        audioGrantOnResume = false;
        VoiceRecorder active = recorder;
        recorder = null;
        if (active != null) active.cancel();
    }

    private void failCapture(String reason) {
        long id = captureId;
        cancelCapture();
        if (id >= 0) captureReply(id, "finished", reason, "");
    }

    private void goBackOrFinish() {
        if (Build.VERSION.SDK_INT >= 30 && root != null && root.getRootWindowInsets() != null
                && root.getRootWindowInsets().isVisible(WindowInsets.Type.ime())
                && getWindow().getInsetsController() != null) {
            getWindow().getInsetsController().hide(WindowInsets.Type.ime());
            return;
        }
        if (webView != null && webView.canGoBack()) webView.goBack();
        else finish();
    }

    @SuppressWarnings("deprecation")
    @Override public void onBackPressed() { goBackOrFinish(); }

    @Override protected void onResume() {
        super.onResume();
        resumed = true;
        if (webView != null) webView.onResume();
        if (audioGrantOnResume) startCapture();
    }

    @Override protected void onPause() {
        resumed = false;
        if (!nativeAudioPrompt && captureId >= 0) failCapture("interrupted");
        if (webView != null) webView.onPause();
        super.onPause();
    }

    @Override protected void onDestroy() {
        destroyed = true;
        pageGeneration++;
        closeChannel();
        cancelFile();
        fileChecks.shutdownNow();
        mainHandler.removeCallbacksAndMessages(null);
        if (Build.VERSION.SDK_INT >= 33 && backCallback != null) BackApi33.unregister(this, backCallback);
        if (webView != null) {
            root.removeView(webView);
            webView.stopLoading();
            webView.setWebChromeClient(null);
            webView.setWebViewClient(null);
            webView.destroy();
            webView = null;
        }
        super.onDestroy();
    }

    /** Isolate new platform types from Android 10-12 class verification. */
    private static final class BackApi33 {
        static Object register(Activity activity, Runnable action) {
            android.window.OnBackInvokedCallback callback = action::run;
            activity.getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                    android.window.OnBackInvokedDispatcher.PRIORITY_DEFAULT, callback);
            return callback;
        }
        static void unregister(Activity activity, Object callback) {
            activity.getOnBackInvokedDispatcher().unregisterOnBackInvokedCallback(
                    (android.window.OnBackInvokedCallback) callback);
        }
    }

    /** The process-wide worker controller must not retain a destroyed Activity. */
    private static final class BlockedServiceWorkers extends ServiceWorkerClient {
        @Override public WebResourceResponse shouldInterceptRequest(WebResourceRequest request) {
            return denied(403);
        }
    }
}
