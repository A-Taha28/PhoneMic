package com.example.ui.voicechat

import java.util.ArrayDeque
import java.util.concurrent.ConcurrentHashMap
import kotlin.math.abs
import kotlin.math.log10
import kotlin.math.roundToInt
import kotlin.math.sqrt

/**
 * Per-peer 10 ms jitter cushion with startup prefill, smooth linear fade-in,
 * and reversed-taper packet loss concealment matching Termux `PeerJitterBuffer`.
 */
class PeerJitterBuffer(
    prebufferFrames: Int = 8,
    maxFrames: Int = 26
) {
    private val prebufferTarget = maxOf(1, prebufferFrames)
    private val maxQueueFrames = maxOf(prebufferTarget + 6, maxFrames)
    private val queue = ArrayDeque<ByteArray>()
    private var primed = false
    private var lastPushAtMs = 0L
    private var lastFrame: ByteArray? = null
    private var missStreak = 0
    private var needFadeIn = false

    @Synchronized
    fun push(pcm16: ByteArray, nowMs: Long = System.currentTimeMillis()) {
        if (pcm16.isEmpty()) return
        if (pcm16.size > VoiceChatAudioCodec.VC_FRAME_BYTES &&
            pcm16.size % VoiceChatAudioCodec.VC_FRAME_BYTES == 0
        ) {
            var offset = 0
            while (offset < pcm16.size) {
                val slice = pcm16.copyOfRange(offset, offset + VoiceChatAudioCodec.VC_FRAME_BYTES)
                pushSingleFrame(slice, nowMs)
                offset += VoiceChatAudioCodec.VC_FRAME_BYTES
            }
            return
        }
        pushSingleFrame(pcm16, nowMs)
    }

    private fun pushSingleFrame(raw: ByteArray, nowMs: Long) {
        val frame = when {
            raw.size == VoiceChatAudioCodec.VC_FRAME_BYTES -> raw.copyOf()
            raw.size < VoiceChatAudioCodec.VC_FRAME_BYTES -> ByteArray(VoiceChatAudioCodec.VC_FRAME_BYTES).also {
                System.arraycopy(raw, 0, it, 0, raw.size)
            }
            else -> raw.copyOf(VoiceChatAudioCodec.VC_FRAME_BYTES)
        }

        val targetTrim = minOf(maxQueueFrames - 4, maxOf(prebufferTarget + 4, 14))
        while (queue.size >= maxQueueFrames) {
            queue.removeFirst()
        }
        if (queue.size > targetTrim && queue.size > prebufferTarget + 10) {
            while (queue.size > targetTrim) {
                queue.removeFirst()
            }
        }
        queue.addLast(frame)
        lastPushAtMs = nowMs
    }

    @Synchronized
    fun pop(nowMs: Long = System.currentTimeMillis()): ByteArray? {
        if (!primed) {
            if (queue.size >= prebufferTarget) {
                primed = true
                needFadeIn = true
                missStreak = 0
            } else if (queue.isNotEmpty() && lastPushAtMs > 0L && (nowMs - lastPushAtMs) >= 85L) {
                // Flush short end-of-phrase burst instead of stranding <80ms audio
                primed = true
                needFadeIn = true
                missStreak = 0
            } else {
                return null
            }
        }

        if (queue.isNotEmpty()) {
            var frame = queue.removeFirst()
            missStreak = 0
            if (needFadeIn) {
                frame = applyPcm16Ramp(frame, startGain = 0f, endGain = 1f, rampSamples = 48, reverse = false)
                needFadeIn = false
            }
            lastFrame = frame
            return frame
        }

        missStreak++
        val prev = lastFrame
        if (missStreak == 1 && prev != null) {
            return applyPcm16Ramp(prev, startGain = 0.78f, endGain = 0.22f, rampSamples = null, reverse = true)
        }
        if (missStreak == 2 && prev != null) {
            return applyPcm16Ramp(prev, startGain = 0.22f, endGain = 0f, rampSamples = null, reverse = false)
        }

        primed = false
        lastFrame = null
        return null
    }

    @Synchronized
    fun reset() {
        queue.clear()
        primed = false
        lastPushAtMs = 0L
        lastFrame = null
        missStreak = 0
        needFadeIn = false
    }

    companion object {
        fun applyPcm16Ramp(
            pcm16: ByteArray,
            startGain: Float,
            endGain: Float,
            rampSamples: Int? = null,
            reverse: Boolean = false
        ): ByteArray {
            val sampleCount = pcm16.size / 2
            if (sampleCount <= 0) return pcm16
            val out = ByteArray(sampleCount * 2)
            val limit = if (rampSamples == null) sampleCount else rampSamples.coerceIn(1, sampleCount)
            val denom = if (limit > 1) (limit - 1).toFloat() else 1f
            for (i in 0 until sampleCount) {
                val srcIdx = if (reverse) (sampleCount - 1 - i) else i
                val s = VoiceChatAudioCodec.readSample16(pcm16, srcIdx)
                val t = if (i < limit) (i / denom) else 1f
                val g = startGain + (endGain - startGain) * t
                val scaled = (s * g).roundToInt().coerceIn(-32768, 32767)
                VoiceChatAudioCodec.writeSample16(out, i, scaled)
            }
            return out
        }
    }
}

/**
 * Thread-safe multi-peer 20 ms Voice Chat mixer supporting per-peer mute, per-peer volume,
 * global deafen, and soft headroom limiting so overlapping speakers never clip.
 */
class VoiceChatAudioMixer(
    private val prebufferFrames: Int = 8,
    private val maxFrames: Int = 26
) {
    private val peerBuffers = ConcurrentHashMap<Int, PeerJitterBuffer>()
    private val peerControls = ConcurrentHashMap<Int, Pair<Boolean, Float>>()

    private val emptyPcm = ByteArray(0)
    private val frame1Samples = VoiceChatAudioCodec.VC_FRAME_SAMPLES
    private val mixSampleCount = frame1Samples * 2 // 320 samples (20 ms)
    private val summedScratch = IntArray(mixSampleCount)
    private val peerF1 = ArrayList<ByteArray>(8)
    private val peerF2 = ArrayList<ByteArray?>(8)
    private val peerWeights = ArrayList<Float>(8)

    data class MixResult(
        val pcm16: ByteArray,
        val db: Float
    )

    fun pushPeerAudio(peerId: Int, pcm16: ByteArray, nowMs: Long = System.currentTimeMillis()) {
        if (peerId == 0 || pcm16.isEmpty()) return
        val jb = peerBuffers.getOrPut(peerId) {
            PeerJitterBuffer(prebufferFrames = prebufferFrames, maxFrames = maxFrames)
        }
        jb.push(pcm16, nowMs)
    }

    fun setPeerControl(peerId: Int, locallyMuted: Boolean, localVolume: Float) {
        peerControls[peerId] = locallyMuted to localVolume.coerceIn(0f, 1f)
    }

    fun removePeer(peerId: Int) {
        peerBuffers.remove(peerId)
        peerControls.remove(peerId)
    }

    fun clear() {
        peerBuffers.clear()
        peerControls.clear()
    }

    fun activePeerCount(): Int = peerBuffers.size

    @Synchronized
    fun mix20msFrame(
        nowMs: Long = System.currentTimeMillis(),
        masterVolume: Float = 1.0f,
        deafened: Boolean = false
    ): MixResult {
        peerF1.clear()
        peerF2.clear()
        peerWeights.clear()
        val mVol = masterVolume.coerceIn(0f, 2f)

        for ((peerId, jb) in peerBuffers.entries) {
            val f1 = jb.pop(nowMs) ?: continue
            val f2 = jb.pop(nowMs)
            val ctrl = peerControls[peerId]
            val locallyMuted = ctrl?.first ?: false
            val localVol = (ctrl?.second ?: 1.0f).coerceIn(0f, 1f)
            // Always drain jitter buffer even when muted/deafened so stale speech never replays later
            if (deafened || locallyMuted || localVol <= 0.005f || mVol <= 0.005f) {
                continue
            }
            peerF1.add(f1)
            peerF2.add(f2)
            peerWeights.add(localVol * mVol)
        }

        val activeCount = peerF1.size
        if (activeCount == 0) {
            return MixResult(emptyPcm, -60f)
        }

        summedScratch.fill(0)
        var maxAbs = 0
        for (pIdx in 0 until activeCount) {
            val f1 = peerF1[pIdx]
            val f2 = peerF2[pIdx]
            val weight = peerWeights[pIdx]
            val unity = abs(weight - 1f) < 1e-3f
            val f1Samples = minOf(frame1Samples, f1.size / 2)
            for (i in 0 until f1Samples) {
                val s = VoiceChatAudioCodec.readSample16(f1, i)
                summedScratch[i] += if (unity) s else (s * weight).roundToInt()
            }
            if (f2 != null) {
                val f2Samples = minOf(frame1Samples, f2.size / 2)
                for (i in 0 until f2Samples) {
                    val s = VoiceChatAudioCodec.readSample16(f2, i)
                    summedScratch[frame1Samples + i] += if (unity) s else (s * weight).roundToInt()
                }
            }
        }
        peerF1.clear()
        peerF2.clear()

        for (i in 0 until mixSampleCount) {
            val a = abs(summedScratch[i])
            if (a > maxAbs) maxAbs = a
        }

        val headroomScale = if (maxAbs > 32767) 32767f / maxAbs.toFloat() else 1f
        val out = ByteArray(mixSampleCount * 2)
        var sqSum = 0.0
        for (i in 0 until mixSampleCount) {
            val v = if (headroomScale < 1f) {
                (summedScratch[i] * headroomScale).roundToInt()
            } else {
                summedScratch[i]
            }.coerceIn(-32768, 32767)
            VoiceChatAudioCodec.writeSample16(out, i, v)
            sqSum += v.toDouble() * v.toDouble()
        }

        val rms = sqrt(sqSum / mixSampleCount) / 32768.0
        val db = (20.0 * log10(maxOf(rms, 1e-5))).toFloat().coerceIn(-60f, 0f)
        return MixResult(out, db)
    }
}
