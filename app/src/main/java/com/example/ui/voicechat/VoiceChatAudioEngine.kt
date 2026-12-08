package com.example.ui.voicechat

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.NoiseSuppressor
import android.os.Build
import android.os.Process
import android.util.Log
import androidx.core.content.ContextCompat
import com.example.audio.AudioFormatOption
import com.example.audio.AudioFrameProcessor
import com.example.audio.VisualizerSnapshot
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import kotlin.math.abs

interface VoiceChatAudioCapture {
    val sampleRate: Int
    val sourceUsed: Int
    fun readPcm16(dst: ByteArray, dstSamples: Int): Int
    fun close()
}

interface VoiceChatAudioPlayback {
    fun writePcm16(data: ByteArray, lengthBytes: Int): Int
    fun flush()
    fun close()
}

interface VoiceChatAudioBackend {
    fun openPlayback(sampleRate: Int): VoiceChatAudioPlayback?
    fun openCapture(preferredMicId: Int, preferVoiceComm: Boolean): VoiceChatAudioCapture?
}

class AndroidVoiceChatAudioBackend(
    private val context: Context
) : VoiceChatAudioBackend {

    companion object {
        private const val TAG = "PhoneMic-VC-Audio"
    }

    override fun openPlayback(sampleRate: Int): VoiceChatAudioPlayback? {
        val minBuf = AudioTrack.getMinBufferSize(
            sampleRate,
            AudioFormat.CHANNEL_OUT_MONO,
            AudioFormat.ENCODING_PCM_16BIT
        )
        if (minBuf <= 0) return null

        val frame20msBytes = VoiceChatAudioCodec.VC_FRAME_BYTES * 2
        val bufBytes = maxOf(minBuf, frame20msBytes * 6)
        return try {
            val attrs = AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                .build()
            val fmt = AudioFormat.Builder()
                .setSampleRate(sampleRate)
                .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                .build()
            val builder = AudioTrack.Builder()
                .setAudioAttributes(attrs)
                .setAudioFormat(fmt)
                .setTransferMode(AudioTrack.MODE_STREAM)
                .setBufferSizeInBytes(bufBytes)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                builder.setPerformanceMode(AudioTrack.PERFORMANCE_MODE_LOW_LATENCY)
            }
            val track = builder.build()
            if (track.state != AudioTrack.STATE_INITIALIZED) {
                track.release()
                return null
            }
            track.play()
            val closed = AtomicBoolean(false)
            object : VoiceChatAudioPlayback {
                override fun writePcm16(data: ByteArray, lengthBytes: Int): Int {
                    if (closed.get()) return -1
                    return try {
                        track.write(data, 0, lengthBytes, AudioTrack.WRITE_BLOCKING)
                    } catch (_: Exception) {
                        -1
                    }
                }

                override fun flush() {
                    if (closed.get()) return
                    try {
                        track.pause()
                        track.flush()
                        track.play()
                    } catch (_: Exception) {
                    }
                }

                override fun close() {
                    if (!closed.compareAndSet(false, true)) return
                    try {
                        track.pause()
                        track.flush()
                        track.stop()
                    } catch (_: Exception) {
                    }
                    try {
                        track.release()
                    } catch (_: Exception) {
                    }
                }
            }
        } catch (e: Exception) {
            Log.w(TAG, "Failed to open Voice Chat AudioTrack: ${e.message}")
            null
        }
    }

    override fun openCapture(preferredMicId: Int, preferVoiceComm: Boolean): VoiceChatAudioCapture? {
        val hasPermission = try {
            ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) ==
                PackageManager.PERMISSION_GRANTED
        } catch (_: Exception) {
            false
        }
        if (!hasPermission) {
            return null
        }

        val ratesToTry = intArrayOf(16000, 48000, 44100)
        val sourcesToTry = if (preferVoiceComm) {
            intArrayOf(
                MediaRecorder.AudioSource.VOICE_COMMUNICATION,
                MediaRecorder.AudioSource.VOICE_RECOGNITION,
                MediaRecorder.AudioSource.MIC,
                MediaRecorder.AudioSource.DEFAULT
            )
        } else {
            intArrayOf(
                MediaRecorder.AudioSource.VOICE_RECOGNITION,
                MediaRecorder.AudioSource.MIC,
                MediaRecorder.AudioSource.DEFAULT
            )
        }

        for (rate in ratesToTry) {
            val minBuf = AudioRecord.getMinBufferSize(
                rate,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT
            )
            if (minBuf <= 0) continue
            val frame10msBytes = (rate / 100) * 2
            val bufBytes = maxOf(minBuf * 2, frame10msBytes * 6)

            for (source in sourcesToTry) {
                var rec: AudioRecord? = null
                try {
                    rec = AudioRecord(
                        source,
                        rate,
                        AudioFormat.CHANNEL_IN_MONO,
                        AudioFormat.ENCODING_PCM_16BIT,
                        bufBytes
                    )
                    if (rec.state != AudioRecord.STATE_INITIALIZED) {
                        rec.release()
                        continue
                    }

                    if (preferredMicId >= 0) {
                        try {
                            val am = context.getSystemService(Context.AUDIO_SERVICE) as? AudioManager
                            val target = am?.getDevices(AudioManager.GET_DEVICES_INPUTS)
                                ?.firstOrNull { it.isSource && it.id == preferredMicId }
                            if (target != null) {
                                rec.setPreferredDevice(target)
                            }
                        } catch (_: Exception) {
                        }
                    }

                    var aec: AcousticEchoCanceler? = null
                    var ns: NoiseSuppressor? = null
                    try {
                        if (AcousticEchoCanceler.isAvailable()) {
                            aec = AcousticEchoCanceler.create(rec.audioSessionId)?.apply { enabled = true }
                        }
                    } catch (_: Exception) {
                    }
                    try {
                        if (NoiseSuppressor.isAvailable()) {
                            ns = NoiseSuppressor.create(rec.audioSessionId)?.apply { enabled = true }
                        }
                    } catch (_: Exception) {
                    }

                    rec.startRecording()
                    if (rec.recordingState != AudioRecord.RECORDSTATE_RECORDING) {
                        aec?.release()
                        ns?.release()
                        rec.release()
                        continue
                    }

                    val activeRec = rec
                    val activeAec = aec
                    val activeNs = ns
                    val closed = AtomicBoolean(false)
                    Log.i(TAG, "VC AudioRecord started: rate=$rate source=$source micId=$preferredMicId")
                    return object : VoiceChatAudioCapture {
                        override val sampleRate: Int = rate
                        override val sourceUsed: Int = source
                        private val rawBuf = ByteArray(((rate * 10) / 1000).coerceAtLeast(160) * 2)

                        override fun readPcm16(dst: ByteArray, dstSamples: Int): Int {
                            if (closed.get()) return -1
                            return try {
                                val targetBytes = if (rate == VoiceChatAudioCodec.VC_SAMPLE_RATE) {
                                    minOf(dst.size, dstSamples * 2)
                                } else {
                                    rawBuf.size
                                }
                                val buf = if (rate == VoiceChatAudioCodec.VC_SAMPLE_RATE) dst else rawBuf
                                val readBytes = activeRec.read(buf, 0, targetBytes, AudioRecord.READ_BLOCKING)
                                if (readBytes <= 0) return readBytes
                                when (rate) {
                                    VoiceChatAudioCodec.VC_SAMPLE_RATE -> readBytes
                                    48000 -> VoiceChatAudioCodec.downsample48kTo16k(buf, readBytes, dst)
                                    else -> VoiceChatAudioCodec.resampleTo16kInto(buf, readBytes, rate, dst)
                                }
                            } catch (_: Exception) {
                                -1
                            }
                        }

                        override fun close() {
                            if (!closed.compareAndSet(false, true)) return
                            try {
                                activeAec?.release()
                            } catch (_: Exception) {
                            }
                            try {
                                activeNs?.release()
                            } catch (_: Exception) {
                            }
                            try {
                                activeRec.stop()
                            } catch (_: Exception) {
                            }
                            try {
                                activeRec.release()
                            } catch (_: Exception) {
                            }
                        }
                    }
                } catch (sec: SecurityException) {
                    Log.w(TAG, "RECORD_AUDIO denied while opening VC capture: ${sec.message}")
                    try {
                        rec?.release()
                    } catch (_: Exception) {
                    }
                    return null
                } catch (e: Exception) {
                    Log.w(TAG, "Failed VC AudioRecord rate=$rate source=$source: ${e.message}")
                    try {
                        rec?.release()
                    } catch (_: Exception) {
                    }
                }
            }
        }
        return null
    }
}

/**
 * Real-time full-duplex Voice Chat audio engine:
 * - Captures 10 ms 16 kHz mono PCM frames, applies gain, computes visualizer/dB, packs `PMVA` packets.
 * - Buffers incoming `PMVA` audio per peer, mixes non-muted peers at 20 ms intervals, and plays cleanly.
 */
class VoiceChatAudioEngine(
    private val backend: VoiceChatAudioBackend
) {
    interface Callbacks {
        fun onOutboundAudioPacket(packetBytes: ByteArray, rmsDb: Float)
        fun onLocalMicTelemetry(peakDb: Float, rmsDb: Float, snapshot: VisualizerSnapshot?)
        fun onEngineWarning(message: String)
    }

    companion object {
        private const val TELEMETRY_INTERVAL_MS = 65L
    }

    private val running = AtomicBoolean(false)
    private val mixer = VoiceChatAudioMixer()
    private val txSeq = AtomicInteger(0)

    private var captureThread: Thread? = null
    private var playbackThread: Thread? = null

    @Volatile
    private var activeCapture: VoiceChatAudioCapture? = null

    @Volatile
    private var activePlayback: VoiceChatAudioPlayback? = null

    @Volatile
    private var roomTokenBytes: ByteArray = ByteArray(8)

    @Volatile
    private var selfPeerId: Int = 0

    @Volatile
    private var effectiveMicMuted: Boolean = false

    @Volatile
    private var speakerDeafened: Boolean = false

    @Volatile
    private var micGain: Float = 1.0f

    @Volatile
    private var preferredMicId: Int = -1

    @Volatile
    private var visualizerEnabled: Boolean = true

    @Volatile
    private var engineCallbacks: Callbacks? = null

    @Synchronized
    fun start(
        roomTokenHex: String,
        selfPeerId: Int,
        preferredMicId: Int,
        micGain: Float,
        micMuted: Boolean,
        deafened: Boolean,
        visualizerEnabled: Boolean,
        callbacks: Callbacks
    ) {
        stop()

        this.roomTokenBytes = VoiceChatAudioCodec.hexToTokenBytes(roomTokenHex)
        this.selfPeerId = selfPeerId
        this.preferredMicId = preferredMicId
        this.micGain = micGain.coerceIn(0.5f, 3.0f)
        this.effectiveMicMuted = micMuted
        this.speakerDeafened = deafened
        this.visualizerEnabled = visualizerEnabled
        this.engineCallbacks = callbacks
        this.txSeq.set(0)
        this.mixer.clear()
        running.set(true)

        // Open playback first on background audio thread so HAL output path stabilizes before capture starts
        val playbackReadyLatch = CountDownLatch(1)

        playbackThread = Thread({
            try {
                Process.setThreadPriority(Process.THREAD_PRIORITY_AUDIO)
            } catch (_: Exception) {
            }
            val playback = try {
                if (running.get()) backend.openPlayback(VoiceChatAudioCodec.VC_SAMPLE_RATE) else null
            } catch (_: Exception) {
                null
            } finally {
                playbackReadyLatch.countDown()
            }
            if (running.get()) {
                runPlaybackLoop(playback)
            } else {
                try {
                    playback?.close()
                } catch (_: Exception) {
                }
            }
        }, "PhoneMic-VC-Play").apply {
            isDaemon = true
            start()
        }

        captureThread = Thread({
            try {
                Process.setThreadPriority(Process.THREAD_PRIORITY_AUDIO)
            } catch (_: Exception) {
            }
            try {
                playbackReadyLatch.await(250L, TimeUnit.MILLISECONDS)
            } catch (_: InterruptedException) {
            }
            if (running.get()) {
                runCaptureLoop()
            }
        }, "PhoneMic-VC-Capture").apply {
            isDaemon = true
            start()
        }
    }

    @Synchronized
    fun stop() {
        running.set(false)
        val cap = captureThread
        val play = playbackThread
        val capHandle = activeCapture
        val playHandle = activePlayback
        captureThread = null
        playbackThread = null
        activeCapture = null
        activePlayback = null

        try {
            capHandle?.close()
        } catch (_: Exception) {
        }
        try {
            playHandle?.close()
        } catch (_: Exception) {
        }

        cap?.interrupt()
        play?.interrupt()
        try {
            cap?.join(150L)
        } catch (_: Exception) {
        }
        try {
            play?.join(150L)
        } catch (_: Exception) {
        }
        mixer.clear()
        engineCallbacks?.onLocalMicTelemetry(-60f, -60f, VisualizerSnapshot())
        engineCallbacks = null
    }

    fun setMicMuted(muted: Boolean) {
        effectiveMicMuted = muted
        if (muted) {
            engineCallbacks?.onLocalMicTelemetry(-60f, -60f, VisualizerSnapshot())
        }
    }

    fun setSpeakerDeafened(deafened: Boolean) {
        speakerDeafened = deafened
    }

    fun setMicGain(gain: Float) {
        micGain = gain.coerceIn(0.5f, 3.0f)
    }

    fun setVisualizerEnabled(enabled: Boolean) {
        visualizerEnabled = enabled
    }

    fun setPeerAudioControl(peerId: Int, locallyMuted: Boolean, localVolume: Float) {
        mixer.setPeerControl(peerId, locallyMuted, localVolume)
    }

    fun removePeer(peerId: Int) {
        mixer.removePeer(peerId)
    }

    fun pushIncomingAudio(senderPeerId: Int, pcm16: ByteArray) {
        if (!running.get() || senderPeerId == 0 || senderPeerId == selfPeerId || pcm16.isEmpty()) return
        mixer.pushPeerAudio(senderPeerId, pcm16, System.currentTimeMillis())
    }

    fun isRunning(): Boolean = running.get()

    private fun runCaptureLoop() {
        val processor = AudioFrameProcessor()
        val frameBuf = ByteArray(VoiceChatAudioCodec.VC_FRAME_BYTES)
        var preferVoiceComm = true
        var capture = backend.openCapture(preferredMicId, preferVoiceComm)
        activeCapture = capture
        var silentStreak = 0
        var errorStreak = 0
        var recoveryAttempted = false
        var lastTelemetryMs = 0L

        try {
            if (capture == null) {
                engineCallbacks?.onEngineWarning("Microphone unavailable in Voice Chat")
            }

            while (running.get()) {
                val activeCap = capture
                if (activeCap == null) {
                    try {
                        Thread.sleep(250L)
                    } catch (_: InterruptedException) {
                        break
                    }
                    if (!running.get()) break
                    preferVoiceComm = !preferVoiceComm
                    capture = backend.openCapture(preferredMicId, preferVoiceComm)
                    activeCapture = capture
                    continue
                }

                val readBytes = try {
                    activeCap.readPcm16(frameBuf, VoiceChatAudioCodec.VC_FRAME_SAMPLES)
                } catch (_: InterruptedException) {
                    break
                } catch (_: Exception) {
                    -1
                }
                if (!running.get()) break

                if (readBytes <= 0) {
                    errorStreak++
                    if (errorStreak >= 12) {
                        errorStreak = 0
                        silentStreak = 0
                        activeCap.close()
                        preferVoiceComm = false
                        capture = backend.openCapture(preferredMicId, preferVoiceComm)
                        activeCapture = capture
                    } else {
                        try {
                            Thread.sleep(10L)
                        } catch (_: InterruptedException) {
                            break
                        }
                    }
                    continue
                }
                errorStreak = 0

                if (effectiveMicMuted) {
                    silentStreak = 0
                    continue
                }

                // Recover automatically from Xiaomi/Samsung first-launch HAL all-zero digital silence
                if (!recoveryAttempted && isDigitalZero(frameBuf, readBytes)) {
                    silentStreak++
                    if (silentStreak >= 120) {
                        recoveryAttempted = true
                        silentStreak = 0
                        activeCap.close()
                        preferVoiceComm = !preferVoiceComm
                        capture = backend.openCapture(preferredMicId, preferVoiceComm)
                        activeCapture = capture
                        continue
                    }
                } else {
                    silentStreak = 0
                }

                val nowMs = System.currentTimeMillis()
                val shouldEmitTelemetry = (nowMs - lastTelemetryMs) >= TELEMETRY_INTERVAL_MS
                val snap = processor.processFrame(
                    data = frameBuf,
                    length = readBytes,
                    format = AudioFormatOption.PCM_16BIT,
                    channels = 1,
                    gain = micGain,
                    buildVisualizer = visualizerEnabled && shouldEmitTelemetry
                )
                val rmsDb = VoiceChatAudioCodec.computePcm16RmsDb(frameBuf, readBytes)
                if (shouldEmitTelemetry) {
                    lastTelemetryMs = nowMs
                    engineCallbacks?.onLocalMicTelemetry(processor.lastDb, rmsDb, snap)
                }

                val seq = txSeq.getAndIncrement()
                val packet = VoiceChatAudioCodec.packAudioPacket(
                    roomTokenBytes = roomTokenBytes,
                    senderPeerId = selfPeerId,
                    seq = seq,
                    pcm16 = frameBuf,
                    pcmLength = readBytes,
                    sampleRate = VoiceChatAudioCodec.VC_SAMPLE_RATE,
                    channels = VoiceChatAudioCodec.VC_CHANNELS,
                    flags = 0
                )
                engineCallbacks?.onOutboundAudioPacket(packet, rmsDb)
            }
        } finally {
            activeCapture = null
            try {
                capture?.close()
            } catch (_: Exception) {
            }
        }
    }

    private fun runPlaybackLoop(initialPlayback: VoiceChatAudioPlayback?) {
        var playback = initialPlayback
        activePlayback = playback
        val silence20ms = ByteArray(VoiceChatAudioCodec.VC_FRAME_BYTES * 2)
        var tailFrames = 0
        var wasDeafened = false
        var nextTickMs = System.currentTimeMillis()
        var lastRetryMs = 0L

        try {
            while (running.get()) {
                nextTickMs += 20L
                val nowMs = System.currentTimeMillis()
                val waitMs = nextTickMs - nowMs
                if (waitMs > 0L) {
                    try {
                        Thread.sleep(waitMs)
                    } catch (_: InterruptedException) {
                        break
                    }
                } else if (waitMs < -60L) {
                    nextTickMs = System.currentTimeMillis()
                }

                if (!running.get()) break

                val curDeafened = speakerDeafened
                if (curDeafened && !wasDeafened) {
                    playback?.flush()
                }
                wasDeafened = curDeafened

                val mix = mixer.mix20msFrame(
                    nowMs = System.currentTimeMillis(),
                    masterVolume = 1.0f,
                    deafened = curDeafened
                )

                val activePlay = playback
                var wroteOk = true
                if (!curDeafened && mix.pcm16.isNotEmpty() && activePlay != null) {
                    wroteOk = activePlay.writePcm16(mix.pcm16, mix.pcm16.size) >= 0
                    tailFrames = 20
                } else if (!curDeafened && tailFrames > 0 && activePlay != null) {
                    wroteOk = activePlay.writePcm16(silence20ms, silence20ms.size) >= 0
                    tailFrames--
                }

                if (!wroteOk && (System.currentTimeMillis() - lastRetryMs) >= 800L && running.get()) {
                    lastRetryMs = System.currentTimeMillis()
                    try {
                        playback?.close()
                    } catch (_: Exception) {
                    }
                    playback = backend.openPlayback(VoiceChatAudioCodec.VC_SAMPLE_RATE)
                    activePlayback = playback
                }
            }
        } finally {
            activePlayback = null
            try {
                playback?.close()
            } catch (_: Exception) {
            }
        }
    }

    private fun isDigitalZero(buf: ByteArray, length: Int): Boolean {
        val sampleCount = minOf(length, buf.size) / 2
        for (i in 0 until sampleCount) {
            if (abs(VoiceChatAudioCodec.readSample16(buf, i)) > 1) {
                return false
            }
        }
        return true
    }
}
