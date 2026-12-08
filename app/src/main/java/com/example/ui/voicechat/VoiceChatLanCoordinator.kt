package com.example.ui.voicechat

import android.content.Context
import android.net.wifi.WifiManager
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONArray
import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.Inet4Address
import java.net.InetAddress
import java.net.NetworkInterface
import java.net.SocketTimeoutException
import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.concurrent.ConcurrentHashMap
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import kotlin.math.max

/**
 * Real-time UDP control, discovery & audio relay coordinator for PhoneMic Voice Chat.
 * Wire-compatible with Termux `vc_protocol.py` (`PMVD`, `PMVR`, `PMVJ`, `PMVK`, `PMVP`, `PMVL`, `PMVA`).
 */
class VoiceChatLanCoordinator(
    private val appContext: Context? = null
) {

    companion object {
        const val DEFAULT_VC_PORT = 5002
        const val ACTIVE_SPEAKER_HOLD_MS = 550L
        const val HOST_HEARTBEAT_TIMEOUT_MS = 10_000L
        const val PEER_TIMEOUT_MS = 12_000L

        private const val MAGIC_DISCOVER = "PMVD"
        private const val MAGIC_ROOM_INFO = "PMVR"
        private const val MAGIC_JOIN = "PMVJ"
        private const val MAGIC_JOIN_ACK = "PMVK"
        private const val MAGIC_PEER_SYNC = "PMVP"
        private const val MAGIC_LEAVE = "PMVL"

        private val USB_TETHER_CANDIDATES = listOf(
            "192.168.42.129",
            "192.168.42.1",
            "192.168.42.2",
            "192.168.42.255",
            "192.168.43.1",
            "192.168.43.255",
            "192.168.137.1",
            "192.168.137.255"
        )
        private val random = SecureRandom()

        fun makePasswordProof(roomName: String, password: String, nonce: String): String {
            val mac = Mac.getInstance("HmacSHA256")
            val rawKey = password.toByteArray(StandardCharsets.UTF_8)
            val keyBytes = if (rawKey.isEmpty()) ByteArray(64) else rawKey
            val keySpec = SecretKeySpec(keyBytes, "HmacSHA256")
            mac.init(keySpec)
            val msg = "phonemic-vc:$roomName:$nonce".toByteArray(StandardCharsets.UTF_8)
            return mac.doFinal(msg).joinToString("") { "%02x".format(it) }
        }

        fun verifyPasswordProof(
            roomName: String,
            expectedPassword: String,
            nonce: String,
            proof: String
        ): Boolean {
            val expected = makePasswordProof(roomName, expectedPassword, nonce)
            return MessageDigest.isEqual(
                expected.toByteArray(StandardCharsets.UTF_8),
                proof.toByteArray(StandardCharsets.UTF_8)
            )
        }

        fun deriveRoomTokenHex(roomId: String, roomName: String, password: String): String {
            val digest = MessageDigest.getInstance("SHA-256")
            val raw = "$roomId\u0000$roomName\u0000$password".toByteArray(StandardCharsets.UTF_8)
            return digest.digest(raw).take(8).joinToString("") { "%02x".format(it) }
        }

        fun randomHex(byteCount: Int = 6): String {
            val bytes = ByteArray(byteCount)
            random.nextBytes(bytes)
            return bytes.joinToString("") { "%02x".format(it) }
        }

        fun randomPeerId(): Int {
            var id = random.nextInt(Int.MAX_VALUE - 10) + 2
            if (id <= 1) id = 2
            return id
        }

        private fun encodePacket(magic: String, json: JSONObject): ByteArray {
            return (magic + json.toString()).toByteArray(StandardCharsets.UTF_8)
        }

        private fun decodePacket(data: ByteArray, length: Int): Pair<String, JSONObject>? {
            if (length < 6) return null
            val raw = String(data, 0, length, StandardCharsets.UTF_8)
            val magic = raw.substring(0, 4)
            if (magic !in listOf(
                    MAGIC_DISCOVER,
                    MAGIC_ROOM_INFO,
                    MAGIC_JOIN,
                    MAGIC_JOIN_ACK,
                    MAGIC_PEER_SYNC,
                    MAGIC_LEAVE
                )
            ) {
                return null
            }
            return try {
                magic to JSONObject(raw.substring(4))
            } catch (_: Exception) {
                null
            }
        }

        private data class SubnetSweepInfo(
            val subnetPrefix: String,
            val selfHostNum: Int
        )

        fun getLocalIpv4Addresses(): List<String> {
            val ips = mutableListOf<String>()
            try {
                val interfaces = NetworkInterface.getNetworkInterfaces() ?: return ips
                while (interfaces.hasMoreElements()) {
                    val nif = interfaces.nextElement()
                    if (!nif.isUp || nif.isLoopback) continue
                    for (ifAddr in nif.interfaceAddresses) {
                        val addr = ifAddr.address
                        if (addr is Inet4Address && !addr.isLoopbackAddress) {
                            addr.hostAddress?.let { ips.add(it) }
                        }
                    }
                }
            } catch (_: Exception) {
            }
            return ips.distinct()
        }

        private fun collectProbeInfo(explicitHost: String): Pair<List<String>, List<SubnetSweepInfo>> {
            val cleanExplicit = explicitHost.trim()
            if (cleanExplicit.isNotEmpty()) {
                return listOf(cleanExplicit) to emptyList()
            }
            val targets = linkedSetOf<String>()
            val sweeps = mutableListOf<SubnetSweepInfo>()
            targets.add("255.255.255.255")
            try {
                val interfaces = NetworkInterface.getNetworkInterfaces()
                if (interfaces != null) {
                    while (interfaces.hasMoreElements()) {
                        val nif = interfaces.nextElement()
                        if (!nif.isUp || nif.isLoopback) continue
                        for (ifAddr in nif.interfaceAddresses) {
                            val addr = ifAddr.address
                            if (addr is Inet4Address && !addr.isLoopbackAddress) {
                                ifAddr.broadcast?.hostAddress?.let { targets.add(it) }
                                val hostIp = addr.hostAddress ?: continue
                                val parts = hostIp.split(".")
                                if (parts.size == 4) {
                                    val prefix = "${parts[0]}.${parts[1]}.${parts[2]}"
                                    val hostNum = parts[3].toIntOrNull() ?: -1
                                    if (sweeps.none { it.subnetPrefix == prefix }) {
                                        sweeps.add(SubnetSweepInfo(prefix, hostNum))
                                    }
                                }
                            }
                        }
                    }
                }
            } catch (_: Exception) {
            }
            USB_TETHER_CANDIDATES.forEach { targets.add(it) }
            targets.add("127.0.0.1")
            return targets.toList() to sweeps
        }
    }

    data class HostStartResult(
        val localIp: String,
        val roomTokenHex: String,
        val peers: List<VoiceChatPeer>
    )

    sealed class JoinOutcome {
        data class Success(
            val roomId: String,
            val roomName: String,
            val roomTokenHex: String,
            val hasPassword: Boolean,
            val isVisible: Boolean,
            val hostIp: String,
            val port: Int,
            val selfPeerId: Int,
            val peers: List<VoiceChatPeer>,
            val activeSpeakerName: String
        ) : JoinOutcome()

        data class Failure(val reason: String, val wrongPassword: Boolean = false) : JoinOutcome()
    }

    interface SessionCallbacks {
        fun onPeersUpdated(peers: List<VoiceChatPeer>, activeSpeakerName: String)
        fun onRoomClosed(reason: String)
        fun onHostBindingNotice(boundPort: Int?, localIp: String)
        fun onAudioPacketReceived(senderPeerId: Int, pcm16: ByteArray, levelDb: Float) {}
        fun onRoomVisibilityUpdated(isVisible: Boolean) {}
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val syncWakeChannel = Channel<Unit>(Channel.CONFLATED)
    private var sessionJob: Job? = null
    private var syncJob: Job? = null
    @Volatile
    private var cleanupJob: Job? = null
    private var activeSocket: DatagramSocket? = null

    private fun acquireMulticastLock(tag: String): WifiManager.MulticastLock? {
        val ctx = appContext?.applicationContext ?: return null
        return try {
            val wm = ctx.getSystemService(Context.WIFI_SERVICE) as? WifiManager
            wm?.createMulticastLock("PhoneMicVC-$tag")?.apply {
                setReferenceCounted(false)
                acquire()
            }
        } catch (_: Exception) {
            null
        }
    }

    private fun releaseMulticastLock(lock: WifiManager.MulticastLock?) {
        if (lock == null) return
        try {
            if (lock.isHeld) {
                lock.release()
            }
        } catch (_: Exception) {
        }
    }

    @Volatile
    private var hostRoomId: String = ""

    @Volatile
    private var hostRoomName: String = ""

    @Volatile
    private var hostPassword: String = ""

    @Volatile
    private var hostVisible: Boolean = true

    @Volatile
    private var hostNickname: String = ""

    @Volatile
    private var hostDeviceModel: String = ""

    @Volatile
    private var hostMuted: Boolean = false

    @Volatile
    private var hostLastAudioAtMs: Long = 0L

    @Volatile
    private var hostLevelDb: Float = -60f

    @Volatile
    private var hostFallbackNonce: String = randomHex(8)

    @Volatile
    private var hostTokenHex: String = ""

    @Volatile
    private var hostTokenBytes: ByteArray = ByteArray(8)

    @Volatile
    private var hostLocalIp: String = "127.0.0.1"

    @Volatile
    private var hostCallbacks: SessionCallbacks? = null

    @Volatile
    private var lastSpeakerNotifyMs: Long = 0L

    @Volatile
    private var lastKnownActiveSpeakerId: Int = 0

    private data class RemotePeerEntry(
        val peerId: Int,
        var nickname: String,
        var deviceModel: String,
        var platform: VoiceChatPlatform,
        var ip: String,
        var address: InetAddress,
        var port: Int,
        var muted: Boolean = false,
        var talking: Boolean = true,
        var lastSeenMs: Long = System.currentTimeMillis(),
        var lastAudioAtMs: Long = 0L,
        var levelDb: Float = -60f
    )

    private val hostClientNonces = ConcurrentHashMap<String, String>()
    private val hostRemotePeers = ConcurrentHashMap<Int, RemotePeerEntry>()

    @Volatile
    private var clientHostAddress: InetAddress? = null

    @Volatile
    private var clientHostPort: Int = DEFAULT_VC_PORT

    @Volatile
    private var clientRoomId: String = ""

    @Volatile
    private var clientRoomTokenHex: String = ""

    @Volatile
    private var clientRoomTokenBytes: ByteArray = ByteArray(8)

    @Volatile
    private var clientSelfPeerId: Int = 0

    @Volatile
    private var clientNickname: String = ""

    @Volatile
    private var clientDeviceModel: String = ""

    @Volatile
    private var clientMuted: Boolean = false

    @Volatile
    private var clientLastHostContactMs: Long = 0L

    @Volatile
    private var clientCallbacks: SessionCallbacks? = null

    suspend fun discoverRooms(
        port: Int = DEFAULT_VC_PORT,
        explicitHost: String = "",
        roomNameFilter: String = "",
        timeoutMs: Long = 1100L
    ): List<VoiceChatDiscoveredRoom> = withContext(Dispatchers.IO) {
        val found = linkedMapOf<String, VoiceChatDiscoveredRoom>()
        val (targets, sweepSubnets) = collectProbeInfo(explicitHost)
        val reqPayload = JSONObject().apply {
            put("room_name", roomNameFilter.trim())
            put("nonce_req", randomHex(4))
        }
        val reqBytes = encodePacket(MAGIC_DISCOVER, reqPayload)
        val startedAt = System.currentTimeMillis()
        var sock: DatagramSocket? = null
        val mcastLock = acquireMulticastLock("discover")
        try {
            sock = DatagramSocket().apply {
                broadcast = true
                soTimeout = 150
            }
            fun sendBurst() {
                for (host in targets) {
                    try {
                        val addr = InetAddress.getByName(host)
                        sock.send(DatagramPacket(reqBytes, reqBytes.size, addr, port))
                    } catch (_: Exception) {
                    }
                }
            }
            sendBurst()
            var lastBurst = startedAt
            var sweptSubnets = false
            val buf = ByteArray(4096)
            while (System.currentTimeMillis() - startedAt < timeoutMs) {
                val now = System.currentTimeMillis()
                if (found.isEmpty() && !sweptSubnets && (now - startedAt) >= 320L && sweepSubnets.isNotEmpty()) {
                    sweptSubnets = true
                    for (sub in sweepSubnets) {
                        for (hostNum in 1..254) {
                            if (System.currentTimeMillis() - startedAt >= timeoutMs) break
                            if (hostNum == sub.selfHostNum) continue
                            try {
                                val addr = InetAddress.getByName("${sub.subnetPrefix}.$hostNum")
                                sock.send(DatagramPacket(reqBytes, reqBytes.size, addr, port))
                            } catch (_: Exception) {
                            }
                            if (hostNum % 48 == 0) {
                                Thread.sleep(2L)
                            }
                        }
                    }
                } else if (now - lastBurst >= 420L) {
                    sendBurst()
                    lastBurst = now
                }

                val pkt = DatagramPacket(buf, buf.size)
                try {
                    sock.receive(pkt)
                } catch (_: SocketTimeoutException) {
                    continue
                } catch (_: Exception) {
                    break
                }
                val decoded = decodePacket(pkt.data, pkt.length) ?: continue
                if (decoded.first != MAGIC_ROOM_INFO) continue
                val payload = decoded.second
                val rName = payload.optString("room_name", "").trim()
                if (rName.isEmpty()) continue
                val rId = payload.optString("room_id", rName).trim().ifEmpty { rName }
                val senderIp = pkt.address?.hostAddress ?: continue
                val key = "$senderIp:${pkt.port}:$rId"
                val hostDevice = payload.optString("host_device", "")
                val hostPlatform = VoiceChatPlatform.fromWire(payload.optString("host_platform", ""), hostDevice)
                found[key] = VoiceChatDiscoveredRoom(
                    roomId = rId,
                    roomName = rName,
                    hasPassword = payload.optBoolean("has_password", false),
                    nonce = payload.optString("nonce", ""),
                    hostName = payload.optString("host_name", senderIp).ifBlank { senderIp },
                    hostDevice = hostDevice,
                    hostIp = senderIp,
                    port = pkt.port,
                    peerCount = max(1, payload.optInt("peer_count", 1)),
                    rttMs = max(1, (System.currentTimeMillis() - startedAt).toInt()),
                    hostPlatform = hostPlatform
                )
            }
        } catch (_: Exception) {
        } finally {
            try {
                sock?.close()
            } catch (_: Exception) {
            }
            releaseMulticastLock(mcastLock)
        }
        found.values.sortedWith(compareBy<VoiceChatDiscoveredRoom> { it.rttMs }.thenBy { it.roomName.lowercase() })
    }

    fun startHosting(
        roomId: String,
        roomName: String,
        password: String,
        isVisible: Boolean,
        port: Int,
        nickname: String,
        deviceModel: String,
        callbacks: SessionCallbacks
    ): HostStartResult {
        stop()

        hostRoomId = roomId
        hostRoomName = roomName
        hostPassword = password
        hostVisible = isVisible
        hostNickname = nickname
        hostDeviceModel = deviceModel
        hostMuted = false
        hostLastAudioAtMs = 0L
        hostLevelDb = -60f
        hostFallbackNonce = randomHex(8)
        hostTokenHex = deriveRoomTokenHex(roomId, roomName, password)
        hostTokenBytes = VoiceChatAudioCodec.hexToTokenBytes(hostTokenHex)
        hostClientNonces.clear()
        hostRemotePeers.clear()
        lastKnownActiveSpeakerId = 0
        lastSpeakerNotifyMs = 0L

        val localIp = getLocalIpv4Addresses().firstOrNull() ?: "127.0.0.1"
        hostLocalIp = localIp
        hostCallbacks = callbacks
        val initialPeers = buildHostRoster(localIp)

        val pendingCleanup = cleanupJob
        sessionJob = scope.launch {
            try {
                pendingCleanup?.join()
            } catch (_: Exception) {
            }
            val mcastLock = acquireMulticastLock("host")
            var boundSocket: DatagramSocket? = null
            try {
                try {
                    boundSocket = DatagramSocket(port).apply {
                        reuseAddress = true
                        soTimeout = 250
                    }
                    activeSocket = boundSocket
                    callbacks.onHostBindingNotice(boundSocket.localPort, localIp)
                } catch (_: Exception) {
                    callbacks.onHostBindingNotice(null, localIp)
                    return@launch
                }

                val buf = ByteArray(4096)
                while (isActive) {
                    val pkt = DatagramPacket(buf, buf.size)
                    try {
                        boundSocket.receive(pkt)
                    } catch (_: SocketTimeoutException) {
                        pruneExpiredPeers(localIp, callbacks)
                        continue
                    } catch (_: Exception) {
                        break
                    }

                    // Fast binary audio path before JSON parsing
                    if (VoiceChatAudioCodec.isAudioPacket(pkt.data, pkt.length)) {
                        handleHostAudioPacket(boundSocket, pkt, localIp, callbacks)
                        continue
                    }

                    val decoded = decodePacket(pkt.data, pkt.length) ?: continue
                    handleHostControlPacket(boundSocket, pkt.address, pkt.port, decoded.first, decoded.second, localIp, callbacks)
                }
            } finally {
                releaseMulticastLock(mcastLock)
            }
        }

        syncJob = scope.launch {
            while (isActive) {
                withTimeoutOrNull(900L) {
                    syncWakeChannel.receive()
                }
                if (!isActive) break
                broadcastHostRoster(localIp)
            }
        }

        return HostStartResult(
            localIp = localIp,
            roomTokenHex = hostTokenHex,
            peers = initialPeers
        )
    }

    fun updateHostSettings(isVisible: Boolean, isMuted: Boolean) {
        hostVisible = isVisible
        hostMuted = isMuted
        if (isMuted) {
            hostLevelDb = -60f
            hostLastAudioAtMs = 0L
        }
        syncWakeChannel.trySend(Unit)
    }

    fun updateSelfNickname(nickname: String) {
        val clean = nickname.trim().take(28)
        if (clean.isEmpty()) return
        if (hostRoomName.isNotEmpty()) {
            hostNickname = clean
            val roster = buildHostRoster(hostLocalIp)
            val speaker = roster.firstOrNull { it.activeSpeaker }?.nickname ?: ""
            hostCallbacks?.onPeersUpdated(roster, speaker)
            syncWakeChannel.trySend(Unit)
        } else if (clientHostAddress != null) {
            clientNickname = clean
            syncWakeChannel.trySend(Unit)
        }
    }

    fun sendAudioPacket(packetBytes: ByteArray, rmsDb: Float) {
        val sock = activeSocket ?: return
        if (sock.isClosed || packetBytes.isEmpty()) return
        val now = System.currentTimeMillis()

        if (hostRoomName.isNotEmpty()) {
            hostLastAudioAtMs = now
            hostLevelDb = rmsDb
            if (hostRemotePeers.isNotEmpty()) {
                val outPkt = DatagramPacket(packetBytes, packetBytes.size)
                for (peer in hostRemotePeers.values) {
                    try {
                        outPkt.address = peer.address
                        outPkt.port = peer.port
                        sock.send(outPkt)
                    } catch (_: Exception) {
                    }
                }
            }
            maybeNotifySpeakerChange(hostLocalIp, hostCallbacks, now)
        } else {
            val hAddr = clientHostAddress ?: return
            try {
                sock.send(DatagramPacket(packetBytes, packetBytes.size, hAddr, clientHostPort))
            } catch (_: Exception) {
            }
        }
    }

    fun kickPeer(
        peerId: Int,
        reason: String = "You were removed from the room by the host."
    ): Pair<List<VoiceChatPeer>, String>? {
        if (hostRoomName.isEmpty() || peerId <= 1) return null
        val removed = hostRemotePeers.remove(peerId) ?: return null
        val sock = activeSocket
        if (sock != null && !sock.isClosed) {
            val pkt = encodePacket(
                MAGIC_LEAVE,
                JSONObject()
                    .put("reason", reason)
                    .put("kicked", true)
                    .put("peer_id", peerId)
            )
            scope.launch {
                repeat(2) {
                    try {
                        sock.send(DatagramPacket(pkt, pkt.size, removed.address, removed.port))
                    } catch (_: Exception) {
                    }
                }
            }
        }
        val roster = buildHostRoster(hostLocalIp)
        val speaker = roster.firstOrNull { it.activeSpeaker }?.nickname ?: ""
        hostCallbacks?.onPeersUpdated(roster, speaker)
        syncWakeChannel.trySend(Unit)
        return roster to speaker
    }

    suspend fun joinRoom(
        targetRoom: VoiceChatDiscoveredRoom?,
        roomName: String,
        password: String,
        explicitHost: String,
        port: Int,
        nickname: String,
        deviceModel: String,
        callbacks: SessionCallbacks
    ): JoinOutcome = withContext(Dispatchers.IO) {
        stop()
        try {
            cleanupJob?.join()
        } catch (_: Exception) {
        }

        val cleanName = roomName.trim()
        val resolvedRoom = targetRoom ?: run {
            val matches = discoverRooms(
                port = port,
                explicitHost = explicitHost,
                roomNameFilter = cleanName,
                timeoutMs = 1200L
            )
            matches.firstOrNull { it.roomName.equals(cleanName, ignoreCase = false) }
                ?: matches.firstOrNull { it.roomName.equals(cleanName, ignoreCase = true) }
        }

        if (resolvedRoom == null) {
            return@withContext JoinOutcome.Failure(
                reason = if (explicitHost.isNotBlank()) {
                    "No room named \"$cleanName\" answered at ${explicitHost.trim()}:$port."
                } else {
                    "Could not find room \"$cleanName\" on Wi-Fi or USB. Try specifying the host IP."
                }
            )
        }

        if (resolvedRoom.hasPassword && password.isEmpty()) {
            return@withContext JoinOutcome.Failure(
                reason = "This room requires a password.",
                wrongPassword = true
            )
        }

        val selfPid = randomPeerId()
        val proof = makePasswordProof(resolvedRoom.roomName, password, resolvedRoom.nonce)
        val joinPayload = JSONObject().apply {
            put("room_name", resolvedRoom.roomName)
            put("proof", proof)
            put("peer_id", selfPid)
            put("nickname", nickname)
            put("device_model", deviceModel)
            put("platform", VoiceChatPlatform.ANDROID.wireId)
            put("mode", "voicechat")
        }
        val joinBytes = encodePacket(MAGIC_JOIN, joinPayload)

        var sock: DatagramSocket? = null
        try {
            sock = DatagramSocket().apply {
                soTimeout = 700
            }
            val hostAddr = InetAddress.getByName(resolvedRoom.hostIp)
            sock.send(DatagramPacket(joinBytes, joinBytes.size, hostAddr, resolvedRoom.port))
            var lastSendMs = System.currentTimeMillis()

            val deadline = lastSendMs + 2200L
            val buf = ByteArray(4096)
            while (System.currentTimeMillis() < deadline) {
                val now = System.currentTimeMillis()
                if (now - lastSendMs >= 750L) {
                    sock.send(DatagramPacket(joinBytes, joinBytes.size, hostAddr, resolvedRoom.port))
                    lastSendMs = now
                }
                val pkt = DatagramPacket(buf, buf.size)
                try {
                    sock.receive(pkt)
                } catch (_: SocketTimeoutException) {
                    continue
                }
                val decoded = decodePacket(pkt.data, pkt.length) ?: continue
                if (decoded.first != MAGIC_JOIN_ACK) continue
                val ack = decoded.second
                if (!ack.optBoolean("ok", false)) {
                    val err = ack.optString("error", "Host rejected join request.")
                    val badPw = err.contains("password", ignoreCase = true)
                    sock.close()
                    return@withContext JoinOutcome.Failure(err, wrongPassword = badPw)
                }

                val tokHex = ack.optString("room_token", "")
                clientHostAddress = hostAddr
                clientHostPort = resolvedRoom.port
                clientRoomId = ack.optString("room_id", resolvedRoom.roomId)
                clientRoomTokenHex = tokHex
                clientRoomTokenBytes = VoiceChatAudioCodec.hexToTokenBytes(tokHex)
                clientSelfPeerId = selfPid
                clientNickname = nickname
                clientDeviceModel = deviceModel
                clientMuted = false
                clientLastHostContactMs = System.currentTimeMillis()
                clientCallbacks = callbacks
                activeSocket = sock

                val initialPeers = parsePeersArray(ack.optJSONArray("peers"), selfPid)
                val speakerName = ack.optString("active_speaker_name", "")
                val roomVisible = ack.optBoolean("is_visible", targetRoom != null)

                startClientLoops(sock, callbacks)

                return@withContext JoinOutcome.Success(
                    roomId = clientRoomId,
                    roomName = ack.optString("room_name", resolvedRoom.roomName),
                    roomTokenHex = tokHex,
                    hasPassword = ack.optBoolean("has_password", resolvedRoom.hasPassword),
                    isVisible = roomVisible,
                    hostIp = resolvedRoom.hostIp,
                    port = resolvedRoom.port,
                    selfPeerId = selfPid,
                    peers = initialPeers,
                    activeSpeakerName = speakerName
                )
            }
            sock.close()
            JoinOutcome.Failure("Timed out waiting for response from ${resolvedRoom.hostIp}:${resolvedRoom.port}.")
        } catch (e: Exception) {
            try {
                sock?.close()
            } catch (_: Exception) {
            }
            JoinOutcome.Failure("Connection error: ${e.message ?: "Unable to reach host"}")
        }
    }

    fun updateClientMuted(muted: Boolean) {
        clientMuted = muted
        syncWakeChannel.trySend(Unit)
    }

    fun stop() {
        val sock = activeSocket
        val hAddr = clientHostAddress
        val token = clientRoomTokenHex
        val pid = clientSelfPeerId
        val wasHosting = hostRoomName.isNotEmpty()
        val remoteAddrs = hostRemotePeers.values.map { it.address to it.port }

        sessionJob?.cancel()
        syncJob?.cancel()
        sessionJob = null
        syncJob = null
        activeSocket = null

        if (sock != null && !sock.isClosed) {
            val prevCleanup = cleanupJob
            cleanupJob = scope.launch {
                try {
                    prevCleanup?.join()
                } catch (_: Exception) {
                }
                try {
                    if (wasHosting) {
                        val pkt = encodePacket(
                            MAGIC_LEAVE,
                            JSONObject().put("reason", "Host closed the room.")
                        )
                        for ((addr, port) in remoteAddrs) {
                            try {
                                sock.send(DatagramPacket(pkt, pkt.size, addr, port))
                            } catch (_: Exception) {
                            }
                        }
                    } else if (hAddr != null && token.isNotEmpty()) {
                        val pkt = encodePacket(
                            MAGIC_LEAVE,
                            JSONObject()
                                .put("peer_id", pid)
                                .put("room_token", token)
                        )
                        sock.send(DatagramPacket(pkt, pkt.size, hAddr, clientHostPort))
                    }
                } catch (_: Exception) {
                } finally {
                    try {
                        sock.close()
                    } catch (_: Exception) {
                    }
                }
            }
        }

        hostRoomId = ""
        hostRoomName = ""
        hostPassword = ""
        hostMuted = false
        hostLastAudioAtMs = 0L
        hostLevelDb = -60f
        hostTokenHex = ""
        hostTokenBytes = ByteArray(8)
        hostCallbacks = null
        hostRemotePeers.clear()
        hostClientNonces.clear()
        lastKnownActiveSpeakerId = 0
        lastSpeakerNotifyMs = 0L
        clientHostAddress = null
        clientRoomId = ""
        clientSelfPeerId = 0
        clientMuted = false
        clientRoomTokenHex = ""
        clientRoomTokenBytes = ByteArray(8)
        clientCallbacks = null
        clientLastHostContactMs = 0L
    }

    fun shutdown() {
        stop()
    }

    private fun startClientLoops(sock: DatagramSocket, callbacks: SessionCallbacks) {
        sock.soTimeout = 300
        clientLastHostContactMs = System.currentTimeMillis()
        sessionJob = scope.launch {
            val buf = ByteArray(4096)
            while (isActive) {
                val pkt = DatagramPacket(buf, buf.size)
                try {
                    sock.receive(pkt)
                } catch (_: SocketTimeoutException) {
                    val elapsed = System.currentTimeMillis() - clientLastHostContactMs
                    if (elapsed > HOST_HEARTBEAT_TIMEOUT_MS) {
                        closeClientSession(sock, callbacks, "Lost connection to room host.")
                        break
                    }
                    continue
                } catch (_: Exception) {
                    break
                }

                // Fast binary audio path before JSON parsing
                if (VoiceChatAudioCodec.isAudioPacket(pkt.data, pkt.length)) {
                    val audio = VoiceChatAudioCodec.unpackAudioPacket(pkt.data, pkt.length)
                    if (audio != null &&
                        audio.senderPeerId != clientSelfPeerId &&
                        audio.pcm16.isNotEmpty() &&
                        MessageDigest.isEqual(audio.roomTokenBytes, clientRoomTokenBytes)
                    ) {
                        clientLastHostContactMs = System.currentTimeMillis()
                        val rmsDb = VoiceChatAudioCodec.computePcm16RmsDb(audio.pcm16)
                        callbacks.onAudioPacketReceived(audio.senderPeerId, audio.pcm16, rmsDb)
                    }
                    continue
                }

                val decoded = decodePacket(pkt.data, pkt.length) ?: continue
                when (decoded.first) {
                    MAGIC_PEER_SYNC -> {
                        if (decoded.second.optString("room_id") == clientRoomId) {
                            clientLastHostContactMs = System.currentTimeMillis()
                            if (decoded.second.has("is_visible")) {
                                callbacks.onRoomVisibilityUpdated(decoded.second.optBoolean("is_visible", true))
                            }
                            val peers = parsePeersArray(decoded.second.optJSONArray("peers"), clientSelfPeerId)
                            val speaker = decoded.second.optString("active_speaker_name", "")
                            callbacks.onPeersUpdated(peers, speaker)
                        }
                    }
                    MAGIC_LEAVE -> {
                        val reason = decoded.second.optString("reason", "Host closed the room.")
                        closeClientSession(sock, callbacks, reason)
                        break
                    }
                }
            }
        }

        syncJob = scope.launch {
            while (isActive) {
                val addr = clientHostAddress ?: break
                val payload = JSONObject().apply {
                    put("room_token", clientRoomTokenHex)
                    put("peer_id", clientSelfPeerId)
                    put("nickname", clientNickname)
                    put("device_model", clientDeviceModel)
                    put("platform", VoiceChatPlatform.ANDROID.wireId)
                    put("mode", "voicechat")
                    put("talking", !clientMuted)
                    put("muted", clientMuted)
                }
                val bytes = encodePacket(MAGIC_PEER_SYNC, payload)
                try {
                    sock.send(DatagramPacket(bytes, bytes.size, addr, clientHostPort))
                } catch (_: Exception) {
                }
                withTimeoutOrNull(900L) {
                    syncWakeChannel.receive()
                }
            }
        }
    }

    private fun closeClientSession(
        sock: DatagramSocket,
        callbacks: SessionCallbacks,
        reason: String
    ) {
        syncJob?.cancel()
        syncJob = null
        clientHostAddress = null
        clientRoomTokenHex = ""
        clientRoomTokenBytes = ByteArray(8)
        clientCallbacks = null
        try {
            sock.close()
        } catch (_: Exception) {
        }
        if (activeSocket === sock) {
            activeSocket = null
        }
        callbacks.onRoomClosed(reason)
    }

    private fun handleHostAudioPacket(
        sock: DatagramSocket,
        pkt: DatagramPacket,
        localIp: String,
        callbacks: SessionCallbacks
    ) {
        val audio = VoiceChatAudioCodec.unpackAudioPacket(pkt.data, pkt.length) ?: return
        if (audio.senderPeerId == 1 || audio.pcm16.isEmpty()) return
        if (!MessageDigest.isEqual(audio.roomTokenBytes, hostTokenBytes)) return

        val entry = hostRemotePeers[audio.senderPeerId] ?: return
        val now = System.currentTimeMillis()
        val rmsDb = VoiceChatAudioCodec.computePcm16RmsDb(audio.pcm16)

        entry.lastSeenMs = now
        entry.lastAudioAtMs = now
        entry.levelDb = rmsDb
        entry.address = pkt.address
        entry.port = pkt.port
        pkt.address?.hostAddress?.let { entry.ip = it }

        // Forward packet to all other authenticated room peers
        if (hostRemotePeers.size > 1) {
            val fwdPkt = DatagramPacket(pkt.data, pkt.length)
            for ((pid, target) in hostRemotePeers.entries) {
                if (pid == audio.senderPeerId) continue
                try {
                    fwdPkt.address = target.address
                    fwdPkt.port = target.port
                    sock.send(fwdPkt)
                } catch (_: Exception) {
                }
            }
        }

        // Feed host playback mixer
        callbacks.onAudioPacketReceived(audio.senderPeerId, audio.pcm16, rmsDb)
        maybeNotifySpeakerChange(localIp, callbacks, now)
    }

    private fun maybeNotifySpeakerChange(
        localIp: String,
        callbacks: SessionCallbacks?,
        now: Long
    ) {
        if (callbacks == null) return
        val (activeId, activeName) = computeActiveSpeaker(now)
        val changed = activeId != lastKnownActiveSpeakerId
        if (changed || (now - lastSpeakerNotifyMs) >= 350L) {
            lastKnownActiveSpeakerId = activeId
            lastSpeakerNotifyMs = now
            callbacks.onPeersUpdated(buildHostRoster(localIp, now), activeName)
        }
    }

    private fun handleHostControlPacket(
        sock: DatagramSocket,
        addr: InetAddress,
        port: Int,
        magic: String,
        payload: JSONObject,
        localIp: String,
        callbacks: SessionCallbacks
    ) {
        val senderIp = addr.hostAddress ?: return
        when (magic) {
            MAGIC_DISCOVER -> {
                val requestedRoom = payload.optString("room_name", "").trim()
                val isExactMatch = requestedRoom.equals(hostRoomName, ignoreCase = false)
                // Hidden rooms never appear on wildcard scans, only respond when exact room name is entered
                if (!hostVisible && !isExactMatch) {
                    return
                }
                if (requestedRoom.isNotEmpty() && !isExactMatch) {
                    return
                }
                val nonce = randomHex(8)
                if (hostClientNonces.size > 256) {
                    hostClientNonces.clear()
                }
                hostClientNonces[senderIp] = nonce
                val info = JSONObject().apply {
                    put("v", 1)
                    put("room_id", hostRoomId)
                    put("room_name", hostRoomName)
                    put("has_password", hostPassword.isNotEmpty())
                    put("is_visible", hostVisible)
                    put("nonce", nonce)
                    put("host_name", hostNickname)
                    put("host_device", hostDeviceModel)
                    put("host_platform", VoiceChatPlatform.ANDROID.wireId)
                    put("peer_count", 1 + hostRemotePeers.size)
                    put("mode_hint", "voicechat")
                }
                val bytes = encodePacket(MAGIC_ROOM_INFO, info)
                try {
                    sock.send(DatagramPacket(bytes, bytes.size, addr, port))
                } catch (_: Exception) {
                }
            }

            MAGIC_JOIN -> {
                val reqRoom = payload.optString("room_name", "").trim()
                if (reqRoom != hostRoomName) {
                    val ack = JSONObject().apply {
                        put("ok", false)
                        put("error", "Room \"$reqRoom\" does not match hosted room \"$hostRoomName\".")
                    }
                    val bytes = encodePacket(MAGIC_JOIN_ACK, ack)
                    try {
                        sock.send(DatagramPacket(bytes, bytes.size, addr, port))
                    } catch (_: Exception) {
                    }
                    return
                }
                val nonce = hostClientNonces[senderIp] ?: hostFallbackNonce
                val proof = payload.optString("proof", "")
                if (!verifyPasswordProof(hostRoomName, hostPassword, nonce, proof)) {
                    val ack = JSONObject().apply {
                        put("ok", false)
                        put(
                            "error",
                            if (hostPassword.isNotEmpty()) "Incorrect room password." else "Room verification failed."
                        )
                    }
                    val bytes = encodePacket(MAGIC_JOIN_ACK, ack)
                    try {
                        sock.send(DatagramPacket(bytes, bytes.size, addr, port))
                    } catch (_: Exception) {
                    }
                    return
                }

                val pid = payload.optInt("peer_id", 0).let { if (it > 1) it else randomPeerId() }
                val nick = payload.optString("nickname", senderIp).trim().take(28).ifEmpty { senderIp }
                val dev = payload.optString("device_model", "").trim().take(28)
                val plat = VoiceChatPlatform.fromWire(payload.optString("platform", ""), dev)

                // Deduplicate stale session from exact same ip:port if peer quickly restarted/rejoined
                for ((oldPid, oldEntry) in hostRemotePeers.entries) {
                    if (oldPid != pid && oldEntry.ip == senderIp && oldEntry.port == port) {
                        hostRemotePeers.remove(oldPid)
                    }
                }

                hostRemotePeers[pid] = RemotePeerEntry(
                    peerId = pid,
                    nickname = nick,
                    deviceModel = dev,
                    platform = plat,
                    ip = senderIp,
                    address = addr,
                    port = port,
                    muted = false,
                    talking = true,
                    lastSeenMs = System.currentTimeMillis()
                )

                val now = System.currentTimeMillis()
                val roster = buildHostRoster(localIp, now)
                val (activeId, speaker) = computeActiveSpeaker(now)
                val ack = JSONObject().apply {
                    put("ok", true)
                    put("room_id", hostRoomId)
                    put("room_name", hostRoomName)
                    put("has_password", hostPassword.isNotEmpty())
                    put("is_visible", hostVisible)
                    put("room_token", hostTokenHex)
                    put("sample_rate", VoiceChatAudioCodec.VC_SAMPLE_RATE)
                    put("peers", peersToJsonArray(roster))
                    put("active_speaker_id", activeId)
                    put("active_speaker_name", speaker)
                }
                val bytes = encodePacket(MAGIC_JOIN_ACK, ack)
                try {
                    sock.send(DatagramPacket(bytes, bytes.size, addr, port))
                } catch (_: Exception) {
                }
                callbacks.onPeersUpdated(roster, speaker)
                syncWakeChannel.trySend(Unit)
            }

            MAGIC_PEER_SYNC -> {
                if (payload.optString("room_token") != hostTokenHex) return
                val pid = payload.optInt("peer_id", 0)
                if (pid <= 1) return
                val existing = hostRemotePeers[pid] ?: return
                val now = System.currentTimeMillis()
                existing.lastSeenMs = now
                existing.ip = senderIp
                existing.address = addr
                existing.port = port
                existing.muted = payload.optBoolean("muted", existing.muted)
                if (existing.muted) {
                    existing.levelDb = -60f
                    existing.lastAudioAtMs = 0L
                }
                existing.talking = !existing.muted
                val newNick = payload.optString("nickname", "").trim().take(28)
                if (newNick.isNotEmpty()) existing.nickname = newNick
                val newDev = payload.optString("device_model", "").trim().take(28)
                if (newDev.isNotEmpty()) existing.deviceModel = newDev
                if (payload.has("platform")) {
                    existing.platform = VoiceChatPlatform.fromWire(
                        payload.optString("platform", ""),
                        existing.deviceModel
                    )
                }

                val roster = buildHostRoster(localIp, now)
                val (_, speaker) = computeActiveSpeaker(now)
                callbacks.onPeersUpdated(roster, speaker)
            }

            MAGIC_LEAVE -> {
                if (payload.optString("room_token") != hostTokenHex) return
                val pid = payload.optInt("peer_id", 0)
                if (hostRemotePeers.remove(pid) != null) {
                    val now = System.currentTimeMillis()
                    val roster = buildHostRoster(localIp, now)
                    val (_, speaker) = computeActiveSpeaker(now)
                    callbacks.onPeersUpdated(roster, speaker)
                    syncWakeChannel.trySend(Unit)
                }
            }
        }
    }

    private fun pruneExpiredPeers(localIp: String, callbacks: SessionCallbacks) {
        val now = System.currentTimeMillis()
        var removedAny = false
        for ((pid, entry) in hostRemotePeers.entries) {
            if (now - entry.lastSeenMs > PEER_TIMEOUT_MS) {
                if (hostRemotePeers.remove(pid) != null) {
                    removedAny = true
                }
            }
        }
        if (removedAny) {
            val roster = buildHostRoster(localIp, now)
            val (_, speaker) = computeActiveSpeaker(now)
            callbacks.onPeersUpdated(roster, speaker)
            syncWakeChannel.trySend(Unit)
        }
    }

    private fun broadcastHostRoster(localIp: String) {
        val sock = activeSocket ?: return
        if (hostRoomName.isEmpty() || hostRemotePeers.isEmpty()) return
        val now = System.currentTimeMillis()
        val roster = buildHostRoster(localIp, now)
        val (activeId, speaker) = computeActiveSpeaker(now)
        val payload = JSONObject().apply {
            put("room_id", hostRoomId)
            put("room_name", hostRoomName)
            put("is_visible", hostVisible)
            put("peers", peersToJsonArray(roster))
            put("active_speaker_id", activeId)
            put("active_speaker_name", speaker)
        }
        val bytes = encodePacket(MAGIC_PEER_SYNC, payload)
        val outPkt = DatagramPacket(bytes, bytes.size)
        for (peer in hostRemotePeers.values) {
            try {
                outPkt.address = peer.address
                outPkt.port = peer.port
                sock.send(outPkt)
            } catch (_: Exception) {
            }
        }
    }

    private fun computeActiveSpeaker(now: Long): Pair<Int, String> {
        var bestId = 0
        var bestScore = -1000f
        var bestName = ""

        if (!hostMuted && hostLastAudioAtMs > 0L && (now - hostLastAudioAtMs) <= ACTIVE_SPEAKER_HOLD_MS) {
            val score = hostLevelDb + 100f
            if (score > bestScore) {
                bestScore = score
                bestId = 1
                bestName = hostNickname
            }
        }

        for (p in hostRemotePeers.values) {
            if (!p.muted && p.lastAudioAtMs > 0L && (now - p.lastAudioAtMs) <= ACTIVE_SPEAKER_HOLD_MS) {
                val score = p.levelDb + 100f
                if (score > bestScore) {
                    bestScore = score
                    bestId = p.peerId
                    bestName = p.nickname
                }
            }
        }
        return bestId to bestName
    }

    private fun buildHostRoster(
        localIp: String,
        now: Long = System.currentTimeMillis()
    ): List<VoiceChatPeer> {
        val (activeId, _) = computeActiveSpeaker(now)
        val list = mutableListOf<VoiceChatPeer>()
        val hostSpeakingNow = !hostMuted && hostLastAudioAtMs > 0L && (now - hostLastAudioAtMs) <= ACTIVE_SPEAKER_HOLD_MS
        list.add(
            VoiceChatPeer(
                peerId = 1,
                nickname = hostNickname,
                deviceModel = hostDeviceModel,
                ip = localIp,
                isHost = true,
                isSelf = true,
                talking = !hostMuted && (hostSpeakingNow || hostLastAudioAtMs == 0L),
                muted = hostMuted,
                activeSpeaker = activeId == 1,
                levelDb = if (!hostMuted && hostSpeakingNow) hostLevelDb else -60f,
                platform = VoiceChatPlatform.ANDROID
            )
        )
        hostRemotePeers.values
            .sortedBy { it.nickname.lowercase() }
            .forEach { p ->
                val pSpeakingNow = !p.muted && p.lastAudioAtMs > 0L && (now - p.lastAudioAtMs) <= ACTIVE_SPEAKER_HOLD_MS
                list.add(
                    VoiceChatPeer(
                        peerId = p.peerId,
                        nickname = p.nickname,
                        deviceModel = p.deviceModel,
                        ip = p.ip,
                        isHost = false,
                        isSelf = false,
                        talking = !p.muted && (pSpeakingNow || p.lastAudioAtMs == 0L),
                        muted = p.muted,
                        activeSpeaker = activeId == p.peerId,
                        levelDb = if (!p.muted && pSpeakingNow) p.levelDb else -60f,
                        platform = p.platform
                    )
                )
            }
        return list
    }

    private fun peersToJsonArray(peers: List<VoiceChatPeer>): JSONArray {
        val arr = JSONArray()
        for (p in peers) {
            arr.put(
                JSONObject().apply {
                    put("peer_id", p.peerId)
                    put("nickname", p.nickname)
                    put("device_model", p.deviceModel)
                    put("platform", p.platform.wireId)
                    put("ip", p.ip)
                    put("mode", "voicechat")
                    put("is_host", p.isHost)
                    put("talking", p.talking)
                    put("muted", p.muted)
                    put("active_speaker", p.activeSpeaker)
                    put("level_db", p.levelDb.toDouble())
                }
            )
        }
        return arr
    }

    private fun parsePeersArray(arr: JSONArray?, selfPid: Int): List<VoiceChatPeer> {
        if (arr == null) return emptyList()
        val list = mutableListOf<VoiceChatPeer>()
        for (i in 0 until arr.length()) {
            val obj = arr.optJSONObject(i) ?: continue
            val pid = obj.optInt("peer_id", 0)
            val dev = obj.optString("device_model", "")
            val plat = if (pid == selfPid) {
                VoiceChatPlatform.ANDROID
            } else {
                VoiceChatPlatform.fromWire(obj.optString("platform", ""), dev)
            }
            list.add(
                VoiceChatPeer(
                    peerId = pid,
                    nickname = obj.optString("nickname", "Device"),
                    deviceModel = dev,
                    ip = obj.optString("ip", ""),
                    isHost = obj.optBoolean("is_host", false),
                    isSelf = pid == selfPid,
                    talking = obj.optBoolean("talking", true),
                    muted = obj.optBoolean("muted", false),
                    activeSpeaker = obj.optBoolean("active_speaker", false),
                    levelDb = obj.optDouble("level_db", -60.0).toFloat(),
                    platform = plat
                )
            )
        }
        return list
    }
}
