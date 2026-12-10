package com.example.ui.voicechat

import java.security.MessageDigest
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import kotlin.math.log10
import kotlin.math.sqrt

/**
 * Binary wire codec for Voice Chat audio (`PMVA` 24-byte header + s16le mono PCM,
 * optionally authenticated with a 16-byte trailing HMAC-SHA256 when `AUDIO_FLAG_AUTH_MAC` is set).
 * Matches Termux `vc_protocol.py` (`AUDIO_HEADER_STRUCT = "!4s8sIIHBB"`).
 */
object VoiceChatAudioCodec {
    const val VC_SAMPLE_RATE = 16000
    const val VC_CHANNELS = 1
    const val VC_FRAME_SAMPLES = 160 // 10 ms at 16 kHz mono
    const val VC_FRAME_BYTES = VC_FRAME_SAMPLES * 2 // 320 bytes s16le
    const val PMVA_HEADER_BYTES = 24
    const val AUDIO_FLAG_WALKIE = 0x01
    const val AUDIO_FLAG_AUTH_MAC = 0x02
    const val VC_MAC_BYTES = 16

    private val MAGIC_BYTES = byteArrayOf(
        'P'.code.toByte(),
        'M'.code.toByte(),
        'V'.code.toByte(),
        'A'.code.toByte()
    )

    data class DecodedAudioPacket(
        val roomTokenBytes: ByteArray,
        val roomTokenHex: String,
        val senderPeerId: Int,
        val seq: Int,
        val sampleRate: Int,
        val channels: Int,
        val flags: Int,
        val pcm16: ByteArray
    )

    fun hexToTokenBytes(hex: String): ByteArray {
        val out = ByteArray(8)
        val clean = hex.trim()
        for (i in 0 until 8) {
            val idx = i * 2
            if (idx + 1 < clean.length) {
                val hi = clean[idx].digitToIntOrNull(16) ?: 0
                val lo = clean[idx + 1].digitToIntOrNull(16) ?: 0
                out[i] = ((hi shl 4) or lo).toByte()
            }
        }
        return out
    }

    fun tokenBytesToHex(bytes: ByteArray): String {
        val len = minOf(8, bytes.size)
        val sb = StringBuilder(len * 2)
        for (i in 0 until len) {
            val b = bytes[i].toInt() and 0xFF
            sb.append("0123456789abcdef"[b ushr 4])
            sb.append("0123456789abcdef"[b and 0x0F])
        }
        return sb.toString()
    }

    fun isAudioPacket(data: ByteArray, length: Int = data.size): Boolean {
        if (length < PMVA_HEADER_BYTES || data.size < PMVA_HEADER_BYTES) return false
        return data[0] == MAGIC_BYTES[0] &&
            data[1] == MAGIC_BYTES[1] &&
            data[2] == MAGIC_BYTES[2] &&
            data[3] == MAGIC_BYTES[3]
    }

    fun packAudioPacket(
        roomTokenBytes: ByteArray,
        senderPeerId: Int,
        seq: Int,
        pcm16: ByteArray,
        pcmLength: Int = pcm16.size,
        sampleRate: Int = VC_SAMPLE_RATE,
        channels: Int = VC_CHANNELS,
        flags: Int = 0
    ): ByteArray {
        val safeLen = pcmLength.coerceIn(0, pcm16.size)
        val out = ByteArray(PMVA_HEADER_BYTES + safeLen)
        out[0] = MAGIC_BYTES[0]
        out[1] = MAGIC_BYTES[1]
        out[2] = MAGIC_BYTES[2]
        out[3] = MAGIC_BYTES[3]

        val tokCopy = minOf(8, roomTokenBytes.size)
        System.arraycopy(roomTokenBytes, 0, out, 4, tokCopy)

        out[12] = ((senderPeerId ushr 24) and 0xFF).toByte()
        out[13] = ((senderPeerId ushr 16) and 0xFF).toByte()
        out[14] = ((senderPeerId ushr 8) and 0xFF).toByte()
        out[15] = (senderPeerId and 0xFF).toByte()

        out[16] = ((seq ushr 24) and 0xFF).toByte()
        out[17] = ((seq ushr 16) and 0xFF).toByte()
        out[18] = ((seq ushr 8) and 0xFF).toByte()
        out[19] = (seq and 0xFF).toByte()

        out[20] = ((sampleRate ushr 8) and 0xFF).toByte()
        out[21] = (sampleRate and 0xFF).toByte()
        out[22] = (channels and 0xFF).toByte()
        out[23] = (flags and 0xFF).toByte()

        if (safeLen > 0) {
            System.arraycopy(pcm16, 0, out, PMVA_HEADER_BYTES, safeLen)
        }
        return out
    }

    fun hmacSha256Tag16(
        keyBytes: ByteArray,
        data: ByteArray,
        offset: Int = 0,
        length: Int = data.size - offset
    ): ByteArray {
        val mac = Mac.getInstance("HmacSHA256")
        val safeKey = if (keyBytes.isEmpty()) ByteArray(64) else keyBytes
        mac.init(SecretKeySpec(safeKey, "HmacSHA256"))
        val safeLen = length.coerceIn(0, (data.size - offset).coerceAtLeast(0))
        if (safeLen > 0) {
            mac.update(data, offset, safeLen)
        }
        return mac.doFinal().copyOf(VC_MAC_BYTES)
    }

    fun signAudioPacket(packet: ByteArray, sessionKey: ByteArray, length: Int = packet.size): ByteArray {
        val safeLen = minOf(length, packet.size)
        if (!isAudioPacket(packet, safeLen) || sessionKey.isEmpty()) {
            return if (safeLen == packet.size) packet else packet.copyOf(safeLen)
        }
        val flags = packet[23].toInt() and 0xFF
        val bodyLen = if ((flags and AUDIO_FLAG_AUTH_MAC) != 0 && safeLen >= PMVA_HEADER_BYTES + VC_MAC_BYTES) {
            safeLen - VC_MAC_BYTES
        } else {
            safeLen
        }
        val out = ByteArray(bodyLen + VC_MAC_BYTES)
        System.arraycopy(packet, 0, out, 0, bodyLen)
        out[23] = (flags or AUDIO_FLAG_AUTH_MAC).toByte()
        val tag = hmacSha256Tag16(sessionKey, out, 0, bodyLen)
        System.arraycopy(tag, 0, out, bodyLen, VC_MAC_BYTES)
        return out
    }

    fun stripAudioMac(packet: ByteArray, length: Int = packet.size): ByteArray {
        val safeLen = minOf(length, packet.size)
        if (!isAudioPacket(packet, safeLen)) {
            return if (safeLen == packet.size) packet else packet.copyOf(safeLen)
        }
        val flags = packet[23].toInt() and 0xFF
        if ((flags and AUDIO_FLAG_AUTH_MAC) == 0 || safeLen < PMVA_HEADER_BYTES + VC_MAC_BYTES) {
            return if (safeLen == packet.size) packet else packet.copyOf(safeLen)
        }
        val bodyLen = safeLen - VC_MAC_BYTES
        val out = packet.copyOf(bodyLen)
        out[23] = (flags and AUDIO_FLAG_AUTH_MAC.inv()).toByte()
        return out
    }

    fun verifyAudioMac(packet: ByteArray, length: Int = packet.size, sessionKey: ByteArray): Boolean {
        val safeLen = minOf(length, packet.size)
        if (sessionKey.isEmpty() || !isAudioPacket(packet, safeLen)) return false
        val flags = packet[23].toInt() and 0xFF
        if ((flags and AUDIO_FLAG_AUTH_MAC) == 0 || safeLen < PMVA_HEADER_BYTES + VC_MAC_BYTES) return false
        val bodyLen = safeLen - VC_MAC_BYTES
        val expected = hmacSha256Tag16(sessionKey, packet, 0, bodyLen)
        val actual = packet.copyOfRange(bodyLen, safeLen)
        return MessageDigest.isEqual(expected, actual)
    }

    fun unpackAudioPacket(data: ByteArray, length: Int = data.size): DecodedAudioPacket? {
        if (!isAudioPacket(data, length)) return null
        val safeLen = minOf(length, data.size)
        val flags = data[23].toInt() and 0xFF
        val payloadLen = if ((flags and AUDIO_FLAG_AUTH_MAC) != 0) {
            if (safeLen < PMVA_HEADER_BYTES + VC_MAC_BYTES) return null
            safeLen - PMVA_HEADER_BYTES - VC_MAC_BYTES
        } else {
            safeLen - PMVA_HEADER_BYTES
        }
        val token = ByteArray(8)
        System.arraycopy(data, 4, token, 0, 8)

        val senderId = ((data[12].toInt() and 0xFF) shl 24) or
            ((data[13].toInt() and 0xFF) shl 16) or
            ((data[14].toInt() and 0xFF) shl 8) or
            (data[15].toInt() and 0xFF)

        val seq = ((data[16].toInt() and 0xFF) shl 24) or
            ((data[17].toInt() and 0xFF) shl 16) or
            ((data[18].toInt() and 0xFF) shl 8) or
            (data[19].toInt() and 0xFF)

        val rate = ((data[20].toInt() and 0xFF) shl 8) or (data[21].toInt() and 0xFF)
        val channels = data[22].toInt() and 0xFF
        val pcm = ByteArray(payloadLen)
        if (payloadLen > 0) {
            System.arraycopy(data, PMVA_HEADER_BYTES, pcm, 0, payloadLen)
        }

        return DecodedAudioPacket(
            roomTokenBytes = token,
            roomTokenHex = tokenBytesToHex(token),
            senderPeerId = senderId,
            seq = seq,
            sampleRate = rate,
            channels = channels,
            flags = flags,
            pcm16 = pcm
        )
    }

    fun readSample16(buf: ByteArray, sampleIndex: Int): Int {
        val byteIdx = sampleIndex * 2
        if (byteIdx + 1 >= buf.size) return 0
        val lo = buf[byteIdx].toInt() and 0xFF
        val hi = buf[byteIdx + 1].toInt()
        var s = (hi shl 8) or lo
        if (s > 32767) s -= 65536
        return s
    }

    fun writeSample16(buf: ByteArray, sampleIndex: Int, value: Int) {
        val byteIdx = sampleIndex * 2
        if (byteIdx + 1 >= buf.size) return
        val clamped = value.coerceIn(-32768, 32767)
        buf[byteIdx] = (clamped and 0xFF).toByte()
        buf[byteIdx + 1] = ((clamped ushr 8) and 0xFF).toByte()
    }

    fun computePcm16RmsDb(pcm16: ByteArray, lengthBytes: Int = pcm16.size): Float {
        val usable = minOf(lengthBytes, pcm16.size)
        val sampleCount = usable / 2
        if (sampleCount <= 0) return -60f
        var sqSum = 0.0
        for (i in 0 until sampleCount) {
            val s = readSample16(pcm16, i).toDouble()
            sqSum += s * s
        }
        val rms = sqrt(sqSum / sampleCount) / 32768.0
        val db = 20.0 * log10(maxOf(rms, 1e-5))
        return db.toFloat().coerceIn(-60f, 0f)
    }

    /**
     * Downsample 48 kHz mono s16le (480 samples / 960 bytes) to 16 kHz mono s16le (160 samples / 320 bytes)
     * with a clean 3-tap box average anti-alias filter.
     */
    fun downsample48kTo16k(src48k: ByteArray, srcLen: Int, dst16k: ByteArray): Int {
        val srcSamples = minOf(srcLen, src48k.size) / 2
        val dstSamples = minOf(srcSamples / 3, dst16k.size / 2)
        for (i in 0 until dstSamples) {
            val base = i * 3
            val avg = (
                readSample16(src48k, base) +
                    readSample16(src48k, base + 1) +
                    readSample16(src48k, base + 2)
                ) / 3
            writeSample16(dst16k, i, avg)
        }
        return dstSamples * 2
    }

    /**
     * Linearly resample arbitrary mono s16le PCM (e.g. 44.1 kHz) into a caller-provided 16 kHz buffer.
     * Returns bytes written.
     */
    fun resampleTo16kInto(src: ByteArray, srcLen: Int, srcRate: Int, dst16k: ByteArray): Int {
        val srcSamples = minOf(srcLen, src.size) / 2
        if (srcSamples <= 0 || srcRate <= 0 || dst16k.size < 2) return 0
        if (srcRate == VC_SAMPLE_RATE) {
            val copyBytes = minOf(srcSamples * 2, dst16k.size)
            System.arraycopy(src, 0, dst16k, 0, copyBytes)
            return copyBytes
        }
        val rawDstSamples = maxOf(1, (srcSamples.toLong() * VC_SAMPLE_RATE / srcRate).toInt())
        val dstSamples = minOf(rawDstSamples, dst16k.size / 2)
        val step = srcRate.toDouble() / VC_SAMPLE_RATE.toDouble()
        for (i in 0 until dstSamples) {
            val pos = i * step
            val idx = pos.toInt().coerceIn(0, srcSamples - 1)
            val nextIdx = (idx + 1).coerceAtMost(srcSamples - 1)
            val frac = pos - idx
            val s0 = readSample16(src, idx)
            val s1 = readSample16(src, nextIdx)
            val interp = (s0 + (s1 - s0) * frac).toInt()
            writeSample16(dst16k, i, interp)
        }
        return dstSamples * 2
    }

    /**
     * Linearly resample arbitrary mono s16le PCM (e.g. 44.1 kHz) to 16 kHz mono s16le.
     */
    fun resampleTo16k(src: ByteArray, srcLen: Int, srcRate: Int): ByteArray {
        val srcSamples = minOf(srcLen, src.size) / 2
        if (srcSamples <= 0 || srcRate <= 0) return ByteArray(0)
        if (srcRate == VC_SAMPLE_RATE) {
            return src.copyOf(srcSamples * 2)
        }
        val dstSamples = maxOf(1, (srcSamples.toLong() * VC_SAMPLE_RATE / srcRate).toInt())
        val out = ByteArray(dstSamples * 2)
        resampleTo16kInto(src, srcLen, srcRate, out)
        return out
    }
}
