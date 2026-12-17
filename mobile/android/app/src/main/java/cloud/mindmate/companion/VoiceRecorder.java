package cloud.mindmate.companion;

import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.AudioRecordingConfiguration;
import android.media.MediaRecorder;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Base64;

import java.util.Arrays;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.BiConsumer;
import java.util.function.Consumer;

/** One recording per instance; audio never leaves memory through this class. */
final class VoiceRecorder {
    private static final long MAX_MILLIS = 29500;
    private static final int MIN_SECONDS = 3;
    private static final int[] SAMPLE_RATES = {16000, 48000, 44100};
    private static final AtomicReference<VoiceRecorder> ACTIVE = new AtomicReference<>();

    private final Object lock = new Object();
    private final Handler main = new Handler(Looper.getMainLooper());
    private volatile boolean stopRequested;
    private volatile boolean cancelled;
    private boolean used;
    private boolean terminal;
    private AudioRecord recorder;
    private Thread worker;
    private Consumer<String> started;
    private BiConsumer<String, String> finished;

    VoiceRecorder() { }

    /** Only a successful native start invokes started; failures use finished. */
    void start(Consumer<String> onStarted, BiConsumer<String, String> onFinished) {
        if (onStarted == null || onFinished == null) throw new IllegalArgumentException("Callbacks required");
        synchronized (lock) {
            if (cancelled) return;
            if (used) {
                main.post(() -> {
                    synchronized (lock) {
                        if (!cancelled) invokeFinished(onFinished, "busy", "");
                    }
                });
                return;
            }
            used = true;
            started = onStarted;
            finished = onFinished;
            if (!ACTIVE.compareAndSet(null, this)) {
                finish("busy", "");
                return;
            }
            worker = new Thread(this::capture, "MindMateVoiceRecorder");
            worker.setDaemon(true);
            try {
                worker.start();
            } catch (RuntimeException ignored) {
                ACTIVE.compareAndSet(this, null);
                finish("failed", "");
            }
        }
    }

    /** End normally, including a stop while native initialization is pending. */
    void stop() {
        Thread thread;
        synchronized (lock) {
            if (!used || terminal || cancelled) return;
            stopRequested = true;
            thread = worker;
        }
        releaseOwnedRecorder();
        ACTIVE.compareAndSet(this, null);
        if (thread != null) thread.interrupt();
    }

    /** Discard all pending callbacks and immediately release an owned microphone. */
    void cancel() {
        Thread thread;
        synchronized (lock) {
            cancelled = true;
            used = true;
            stopRequested = true;
            started = null;
            finished = null;
            thread = worker;
        }
        main.removeCallbacksAndMessages(null);
        releaseOwnedRecorder();
        ACTIVE.compareAndSet(this, null);
        if (thread != null) thread.interrupt();
    }

    private void capture() {
        AudioRecord selected = null;
        boolean published = false;
        boolean recordingStarted = false;
        boolean nonZero = false;
        int sampleRate = 0;
        int usedBytes = 0;
        byte[] pcm = null;
        short[] buffer = null;
        String error = "";
        try {
            Selection choice = chooseRecorder();
            selected = choice.recorder;
            sampleRate = choice.sampleRate;
            // 48 kHz fallback is still below 3 MiB for the complete recording.
            int maxSamples = (int) (sampleRate * MAX_MILLIS / 1000);
            pcm = new byte[maxSamples * 2];
            buffer = new short[Math.max(256, sampleRate / 20)];
            synchronized (lock) {
                if (stopRequested || cancelled) throw new CaptureFailure("empty");
                recorder = selected;
                published = true;
                selected.startRecording();
                if (selected.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING) {
                    throw new CaptureFailure("busy");
                }
                recordingStarted = true;
            }
            final long deadline = SystemClock.elapsedRealtime() + MAX_MILLIS;
            postStarted();
            long nextPolicyCheck = 0;
            while (!stopRequested && !cancelled && usedBytes < pcm.length
                    && SystemClock.elapsedRealtime() < deadline) {
                long now = SystemClock.elapsedRealtime();
                if (now >= nextPolicyCheck) {
                    AudioRecordingConfiguration configuration = selected.getActiveRecordingConfiguration();
                    if (configuration != null && configuration.isClientSilenced()) {
                        throw new CaptureFailure("busy");
                    }
                    if (selected.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING) {
                        throw new CaptureFailure("interrupted");
                    }
                    nextPolicyCheck = now + 250;
                }
                int wanted = Math.min(buffer.length, (pcm.length - usedBytes) / 2);
                int count = selected.read(buffer, 0, wanted, AudioRecord.READ_NON_BLOCKING);
                if (count > 0) {
                    for (int i = 0; i < count; i++) {
                        short value = buffer[i];
                        nonZero |= value != 0;
                        pcm[usedBytes++] = (byte) (value & 0xff);
                        pcm[usedBytes++] = (byte) ((value >>> 8) & 0xff);
                    }
                } else if (count < 0) {
                    if (stopRequested || cancelled) break;
                    throw new CaptureFailure(count == AudioRecord.ERROR_DEAD_OBJECT
                            || count == AudioRecord.ERROR_INVALID_OPERATION ? "interrupted" : "failed");
                } else {
                    // Non-blocking reads keep stop/cancel independent of a driver read.
                    Thread.sleep(5);
                }
            }
        } catch (CaptureFailure failure) {
            // A normal stop can race a state/read check after release().
            if (!stopRequested) error = failure.code;
        } catch (SecurityException ignored) {
            if (!stopRequested) error = "denied";
        } catch (InterruptedException ignored) {
            if (!stopRequested) error = "interrupted";
            Thread.currentThread().interrupt();
        } catch (IllegalStateException ignored) {
            if (!stopRequested) error = recordingStarted ? "interrupted" : "busy";
        } catch (RuntimeException ignored) {
            if (!stopRequested) error = "failed";
        } finally {
            if (published) releaseOwnedRecorder();
            else release(selected);
            ACTIVE.compareAndSet(this, null);
            synchronized (lock) { worker = null; }
        }

        String encoded = "";
        byte[] wav = null;
        try {
            if (cancelled) return;
            if (error.isEmpty()) {
                if (usedBytes == 0 || !nonZero) error = "empty";
                else if (usedBytes < sampleRate * 2 * MIN_SECONDS) error = "short";
                else {
                    wav = toWav(pcm, usedBytes, sampleRate);
                    encoded = Base64.encodeToString(wav, Base64.NO_WRAP);
                }
            }
            finish(error, error.isEmpty() ? encoded : "");
        } catch (RuntimeException ignored) {
            finish("failed", "");
        } finally {
            // Do not retain PCM or a second encoded copy after delivery is queued.
            if (buffer != null) Arrays.fill(buffer, (short) 0);
            if (pcm != null) Arrays.fill(pcm, (byte) 0);
            if (wav != null) Arrays.fill(wav, (byte) 0);
        }
    }

    private Selection chooseRecorder() throws CaptureFailure {
        int[] sources = {MediaRecorder.AudioSource.VOICE_RECOGNITION, MediaRecorder.AudioSource.MIC};
        for (int source : sources) {
            for (int rate : SAMPLE_RATES) {
                if (cancelled || stopRequested) throw new CaptureFailure("empty");
                AudioRecord candidate = null;
                try {
                    int minimum = AudioRecord.getMinBufferSize(rate, AudioFormat.CHANNEL_IN_MONO,
                            AudioFormat.ENCODING_PCM_16BIT);
                    if (minimum <= 0) continue;
                    int bytes = Math.max(minimum, rate * 2 / 5);
                    bytes = (bytes + 1) & ~1;
                    candidate = new AudioRecord(source, rate, AudioFormat.CHANNEL_IN_MONO,
                            AudioFormat.ENCODING_PCM_16BIT, bytes);
                    if (candidate.getState() == AudioRecord.STATE_INITIALIZED) {
                        return new Selection(candidate, rate);
                    }
                } catch (SecurityException denied) {
                    release(candidate);
                    throw denied;
                } catch (IllegalArgumentException | IllegalStateException ignored) {
                    // Try another supported format/source; never retry a recording.
                } catch (RuntimeException failure) {
                    release(candidate);
                    throw failure;
                }
                release(candidate);
            }
        }
        throw new CaptureFailure("unsupported");
    }

    private void postStarted() {
        main.post(() -> {
            synchronized (lock) {
                if (cancelled) return;
                Consumer<String> callback = started;
                started = null;
                if (callback != null) {
                    try { callback.accept(""); } catch (RuntimeException ignored) { }
                }
            }
        });
    }

    private void finish(String error, String data) {
        synchronized (lock) {
            if (cancelled || terminal) return;
            terminal = true;
            main.post(() -> {
                synchronized (lock) {
                    if (cancelled) return;
                    BiConsumer<String, String> callback = finished;
                    started = null;
                    finished = null;
                    if (callback != null) invokeFinished(callback, error, data);
                }
            });
        }
    }

    private static void invokeFinished(BiConsumer<String, String> callback, String error, String data) {
        try { callback.accept(error, data); } catch (RuntimeException ignored) { }
    }

    private void releaseOwnedRecorder() {
        synchronized (lock) {
            AudioRecord current = recorder;
            recorder = null;
            // Another thread must not declare this recorder released while the
            // stop/release calls are still relinquishing the native audio track.
            release(current);
        }
    }

    private static void release(AudioRecord current) {
        if (current == null) return;
        try {
            if (current.getRecordingState() == AudioRecord.RECORDSTATE_RECORDING) current.stop();
        } catch (RuntimeException ignored) { }
        try { current.release(); } catch (RuntimeException ignored) { }
    }

    /** PCM format 1, mono, 16-bit little endian; helper is independent of devices. */
    static byte[] toWav(byte[] pcm, int length, int sampleRate) {
        if (pcm == null || length < 0 || length > pcm.length || (length & 1) != 0
                || sampleRate < 8000 || sampleRate > 48000) throw new IllegalArgumentException("Invalid PCM");
        byte[] output = new byte[44 + length];
        ascii(output, 0, "RIFF");
        little32(output, 4, 36 + length);
        ascii(output, 8, "WAVE");
        ascii(output, 12, "fmt ");
        little32(output, 16, 16);
        little16(output, 20, 1);
        little16(output, 22, 1);
        little32(output, 24, sampleRate);
        little32(output, 28, sampleRate * 2);
        little16(output, 32, 2);
        little16(output, 34, 16);
        ascii(output, 36, "data");
        little32(output, 40, length);
        System.arraycopy(pcm, 0, output, 44, length);
        return output;
    }

    private static void ascii(byte[] output, int at, String value) {
        for (int i = 0; i < value.length(); i++) output[at + i] = (byte) value.charAt(i);
    }

    private static void little16(byte[] output, int at, int value) {
        output[at] = (byte) value;
        output[at + 1] = (byte) (value >>> 8);
    }

    private static void little32(byte[] output, int at, int value) {
        for (int i = 0; i < 4; i++) output[at + i] = (byte) (value >>> (8 * i));
    }

    private static final class Selection {
        final AudioRecord recorder;
        final int sampleRate;
        Selection(AudioRecord recorder, int sampleRate) {
            this.recorder = recorder;
            this.sampleRate = sampleRate;
        }
    }

    private static final class CaptureFailure extends Exception {
        final String code;
        CaptureFailure(String code) { this.code = code; }
    }
}
