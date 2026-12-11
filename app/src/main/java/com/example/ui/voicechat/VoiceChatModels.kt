package com.example.ui.voicechat

import androidx.compose.runtime.Immutable

enum class VoiceChatLobbyMode {
    JOIN,
    MAKE
}

enum class VoiceChatRole {
    HOST,
    CLIENT
}

enum class VoiceChatPlatform(val wireId: String, val displayLabel: String) {
    ANDROID("android", "Android"),
    LINUX("linux", "Linux"),
    WINDOWS("windows", "Windows"),
    TERMUX("termux", "Termux"),
    UNKNOWN("unknown", "Device");

    companion object {
        fun fromWire(platformRaw: String?, deviceModel: String? = null): VoiceChatPlatform {
            when (platformRaw?.trim()?.lowercase()) {
                "android" -> return ANDROID
                "linux" -> return LINUX
                "windows" -> return WINDOWS
                "termux" -> return TERMUX
            }
            val dev = deviceModel?.trim()?.lowercase().orEmpty()
            return when {
                dev.contains("termux") -> TERMUX
                dev.contains("windows") || dev.contains("win32") || dev.contains("win64") || dev.contains("microsoft") -> WINDOWS
                listOf("linux", "ubuntu", "debian", "fedora", "arch", "manjaro", "mint", "kde", "gnome").any { dev.contains(it) } -> LINUX
                dev.isNotEmpty() -> ANDROID
                else -> UNKNOWN
            }
        }
    }
}

@Immutable
data class VoiceChatDiscoveredRoom(
    val roomId: String,
    val roomName: String,
    val hasPassword: Boolean,
    val nonce: String,
    val hostName: String,
    val hostDevice: String,
    val hostIp: String,
    val port: Int,
    val peerCount: Int = 1,
    val rttMs: Int = 0,
    val hostPlatform: VoiceChatPlatform = VoiceChatPlatform.ANDROID,
    val protoVersion: Int = 1,
    val kdfSalt: String = "",
    val kdfIter: Int = 10_000
)

@Immutable
data class VoiceChatPeer(
    val peerId: Int,
    val nickname: String,
    val deviceModel: String,
    val ip: String = "",
    val isHost: Boolean = false,
    val isSelf: Boolean = false,
    val talking: Boolean = true,
    val muted: Boolean = false,
    val activeSpeaker: Boolean = false,
    val levelDb: Float = -60f,
    val locallyMuted: Boolean = false,
    val localVolume: Float = 1.0f,
    val platform: VoiceChatPlatform = VoiceChatPlatform.UNKNOWN
)

@Immutable
data class VoiceChatUiState(
    val nickname: String = "",
    val deviceModel: String = "",
    val lobbyMode: VoiceChatLobbyMode = VoiceChatLobbyMode.JOIN,
    val joinRoomName: String = "",
    val joinPassword: String = "",
    val makeRoomName: String = "",
    val makePassword: String = "",
    val makeRoomVisible: Boolean = true,
    val hostIpInput: String = "",
    val portInput: String = "5002",
    val showDirectHostFields: Boolean = false,
    val isScanningRooms: Boolean = false,
    val hasScannedOnce: Boolean = false,
    val scanStatusMessage: String? = null,
    val nearbyRooms: List<VoiceChatDiscoveredRoom> = emptyList(),
    val pendingJoinRoom: VoiceChatDiscoveredRoom? = null,
    val promptPassword: String = "",
    val promptPasswordError: String? = null,
    val isConnecting: Boolean = false,
    val lobbyError: String? = null,
    val inRoom: Boolean = false,
    val role: VoiceChatRole = VoiceChatRole.CLIENT,
    val activeRoomId: String = "",
    val activeRoomName: String = "",
    val activeHostIp: String = "",
    val activePort: Int = 5002,
    val activeHasPassword: Boolean = false,
    val activeRoomVisible: Boolean = true,
    val selfPeerId: Int = 0,
    val isMuted: Boolean = false,
    val isDeafened: Boolean = false,
    val isPttEnabled: Boolean = false,
    val isPttPressed: Boolean = false,
    val roomStatusText: String = "",
    val activeSpeakerName: String = "",
    val peers: List<VoiceChatPeer> = emptyList()
)

@Immutable
data class HomeVoiceChatSummary(
    val inRoom: Boolean = false,
    val role: VoiceChatRole = VoiceChatRole.CLIENT,
    val activeRoomName: String = "",
    val isMuted: Boolean = false,
    val isDeafened: Boolean = false,
    val isPttEnabled: Boolean = false,
    val isPttPressed: Boolean = false,
    val activeSpeakerName: String = "",
    val peerCount: Int = 0
)

@Immutable
data class StatusVoiceChatPeerItem(
    val peerId: Int,
    val nickname: String,
    val isHost: Boolean,
    val isSelf: Boolean,
    val effectivelyMuted: Boolean,
    val localVolume: Float
)

@Immutable
data class StatusVoiceChatSummary(
    val inRoom: Boolean = false,
    val role: VoiceChatRole = VoiceChatRole.CLIENT,
    val activeRoomName: String = "",
    val activeHostIp: String = "",
    val activePort: Int = 5002,
    val activeHasPassword: Boolean = false,
    val activeRoomVisible: Boolean = true,
    val isMuted: Boolean = false,
    val isDeafened: Boolean = false,
    val isPttEnabled: Boolean = false,
    val isPttPressed: Boolean = false,
    val activeSpeakerName: String = "",
    val peerItems: List<StatusVoiceChatPeerItem> = emptyList()
)

