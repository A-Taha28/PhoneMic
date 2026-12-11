package com.example.ui.screens

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.MicOff
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.QrCodeScanner
import androidx.compose.material.icons.filled.Radar
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material.icons.filled.TouchApp
import androidx.compose.material.icons.filled.Usb
import androidx.compose.material.icons.filled.Wifi
import androidx.compose.material.icons.outlined.Analytics
import androidx.compose.material.icons.outlined.DarkMode
import androidx.compose.material.icons.outlined.LightMode
import androidx.compose.material.icons.outlined.Visibility
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilledTonalIconButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedCard
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.example.PhoneMicService
import com.example.R
import com.example.audio.VisualizerSnapshot
import com.example.audio.VisualizerStyle
import com.example.ui.components.AudioVisualizer
import com.example.ui.theme.JetBrainsMonoFontFamily
import com.example.ui.theme.PhoneMicTheme
import com.example.ui.voicechat.HomeVoiceChatSummary
import com.example.ui.voicechat.VoiceChatRole
import androidx.compose.material.icons.automirrored.filled.ExitToApp
import androidx.compose.material.icons.automirrored.filled.OpenInNew
import androidx.compose.material.icons.automirrored.filled.VolumeOff
import androidx.compose.material.icons.automirrored.filled.VolumeUp
import androidx.compose.material.icons.filled.RecordVoiceOver
import androidx.compose.material3.FilledTonalButton
import kotlinx.coroutines.flow.StateFlow
import java.util.Locale

@Composable
fun HomeScreen(
    isRunning: Boolean,
    isPaused: Boolean,
    isConnected: Boolean,
    pushToTalkEnabled: Boolean,
    isPttPressed: Boolean,
    connectionMode: String,
    showQrScanner: Boolean,
    ip: String,
    port: String,
    isScanningPc: Boolean,
    scanFeedback: String?,
    streamKeyHex: String,
    transportMode: String,
    hasMicPermission: Boolean,
    isDarkMode: Boolean,
    visualizerEnabled: Boolean,
    visualizerStyle: VisualizerStyle,
    streamElapsedSecondsFlow: StateFlow<Long>,
    vcElapsedSecondsFlow: StateFlow<Long>,
    visualizerSnapshotFlow: StateFlow<VisualizerSnapshot>,
    isValidIp: Boolean,
    isValidPort: Boolean,
    onOpenStatus: () -> Unit,
    onToggleTheme: () -> Unit,
    onRequestMicPermission: () -> Unit,
    onConnectionModeSelected: (String) -> Unit,
    onQrCodeClick: () -> Unit,
    onIpChange: (String) -> Unit,
    onPortChange: (String) -> Unit,
    onScanClick: () -> Unit,
    onTransportModeSelected: (String) -> Unit,
    onPttToggleChange: (Boolean) -> Unit,
    onPttPressChange: (Boolean) -> Unit,
    onVisualizerEnabledChange: (Boolean) -> Unit,
    onStartClick: () -> Unit,
    onStopClick: () -> Unit,
    onPauseClick: () -> Unit,
    voiceChatSummary: HomeVoiceChatSummary = HomeVoiceChatSummary(),
    onOpenVoiceChat: () -> Unit = {},
    onVoiceChatToggleMute: () -> Unit = {},
    onVoiceChatToggleDeafen: () -> Unit = {},
    onVoiceChatLeaveRoom: () -> Unit = {},
    onVoiceChatPttToggleChange: (Boolean) -> Unit = {},
    onVoiceChatPttPressChange: (Boolean) -> Unit = {},
    onClearStreamKey: () -> Unit = {},
    modifier: Modifier = Modifier
) {
    val colors = PhoneMicTheme.colors
    val controlsEditable = !isRunning
    val isPttMuted = isRunning && pushToTalkEnabled && !isPttPressed
    val vcEffectiveMicMuted = voiceChatSummary.isMuted || (voiceChatSummary.isPttEnabled && !voiceChatSummary.isPttPressed)
    val vcPttMuted = voiceChatSummary.inRoom && voiceChatSummary.isPttEnabled && !voiceChatSummary.isPttPressed

    DisposableEffect(isRunning, pushToTalkEnabled) {
        onDispose {
            onPttPressChange(false)
        }
    }

    DisposableEffect(voiceChatSummary.inRoom, voiceChatSummary.isPttEnabled) {
        onDispose {
            onVoiceChatPttPressChange(false)
        }
    }

    BoxWithConstraints(
        modifier = modifier
            .fillMaxSize()
            .testTag("home_screen")
    ) {
        val isHorizontal = maxWidth > maxHeight && maxWidth >= 560.dp

        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(horizontal = 16.dp, vertical = if (isHorizontal) 4.dp else 10.dp),
            verticalArrangement = Arrangement.spacedBy(if (isHorizontal) 6.dp else 10.dp)
        ) {
            // =====================================================================
            // 1. TOP BAR: [Status icon] [Connection Status + Timer] [Theme toggle]
            // =====================================================================
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .testTag("home_top_bar"),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                FilledTonalIconButton(
                    onClick = onOpenStatus,
                    shape = RoundedCornerShape(10.dp),
                    colors = IconButtonDefaults.filledTonalIconButtonColors(
                        containerColor = colors.cardSurface,
                        contentColor = colors.textPrimary
                    ),
                    modifier = Modifier
                        .size(48.dp)
                        .testTag("nav_tab_status")
                ) {
                    Icon(
                        imageVector = Icons.Outlined.Analytics,
                        contentDescription = stringResource(R.string.open_status_cd),
                        modifier = Modifier.size(20.dp)
                    )
                }

                val statusColor = when {
                    voiceChatSummary.inRoom -> if (vcEffectiveMicMuted) colors.statusWarning else colors.statusConnected
                    !isRunning -> colors.textMuted
                    isPaused || isPttMuted -> colors.statusWarning
                    isConnected -> colors.statusConnected
                    else -> colors.statusWarning
                }
                val statusLabel = when {
                    voiceChatSummary.inRoom -> when {
                        voiceChatSummary.isPttEnabled && voiceChatSummary.isPttPressed -> "VC PTT Live"
                        voiceChatSummary.isPttEnabled -> "VC PTT Ready"
                        voiceChatSummary.isMuted -> "VC Muted"
                        else -> "VC • ${voiceChatSummary.activeRoomName}"
                    }
                    !isRunning -> stringResource(R.string.status_disconnected)
                    pushToTalkEnabled && isPttPressed -> "PTT Live"
                    pushToTalkEnabled -> "PTT Ready"
                    isPaused -> "Muted"
                    isConnected -> stringResource(R.string.status_connected)
                    else -> stringResource(R.string.status_connecting)
                }
                val isSessionActive = isRunning || voiceChatSummary.inRoom

                OutlinedCard(
                    modifier = Modifier.weight(1f),
                    shape = RoundedCornerShape(10.dp),
                    colors = CardDefaults.outlinedCardColors(containerColor = colors.cardSurface),
                    border = BorderStroke(1.dp, colors.border)
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 12.dp, vertical = if (isHorizontal) 10.dp else 12.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Row(
                            modifier = Modifier.weight(1f, fill = false),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(8.dp)
                        ) {
                            Box(
                                modifier = Modifier
                                    .size(9.dp)
                                    .background(statusColor, CircleShape)
                            )
                            Text(
                                text = statusLabel,
                                color = colors.textPrimary,
                                fontSize = 14.sp,
                                fontWeight = FontWeight.Bold,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                                modifier = Modifier.testTag("home_connection_status")
                            )
                        }

                        Spacer(modifier = Modifier.width(8.dp))

                        HomeSessionTimerText(
                            inRoom = voiceChatSummary.inRoom,
                            isSessionActive = isSessionActive,
                            streamElapsedSecondsFlow = streamElapsedSecondsFlow,
                            vcElapsedSecondsFlow = vcElapsedSecondsFlow
                        )
                    }
                }

                if (!visualizerEnabled) {
                    FilledTonalIconButton(
                        onClick = { onVisualizerEnabledChange(true) },
                        shape = RoundedCornerShape(10.dp),
                        colors = IconButtonDefaults.filledTonalIconButtonColors(
                            containerColor = colors.accentSoftBg,
                            contentColor = colors.accent
                        ),
                        modifier = Modifier
                            .size(48.dp)
                            .testTag("visualizer_show_button")
                    ) {
                        Icon(
                            imageVector = Icons.Outlined.Visibility,
                            contentDescription = stringResource(R.string.show_visualizer_cd),
                            modifier = Modifier.size(20.dp)
                        )
                    }
                }

                FilledTonalIconButton(
                    onClick = onToggleTheme,
                    shape = RoundedCornerShape(10.dp),
                    colors = IconButtonDefaults.filledTonalIconButtonColors(
                        containerColor = colors.cardSurface,
                        contentColor = colors.textPrimary
                    ),
                    modifier = Modifier
                        .size(48.dp)
                        .testTag("theme_toggle_button")
                ) {
                    Icon(
                        imageVector = if (isDarkMode) Icons.Outlined.LightMode else Icons.Outlined.DarkMode,
                        contentDescription = stringResource(R.string.toggle_theme_cd),
                        modifier = Modifier.size(20.dp)
                    )
                }
            }

            // Compact Permission Strip if Microphone Permission Missing
            if (!hasMicPermission) {
                OutlinedCard(
                    onClick = onRequestMicPermission,
                    shape = RoundedCornerShape(10.dp),
                    colors = CardDefaults.outlinedCardColors(
                        containerColor = colors.statusError.copy(alpha = 0.12f)
                    ),
                    border = BorderStroke(1.dp, colors.statusError.copy(alpha = 0.5f)),
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(48.dp)
                        .testTag("mic_permission_strip")
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxSize()
                            .padding(horizontal = 12.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Text(
                            text = "Microphone access required",
                            color = colors.statusError,
                            fontSize = 12.sp,
                            fontWeight = FontWeight.SemiBold
                        )
                        Text(
                            text = "GRANT",
                            color = colors.statusError,
                            fontSize = 11.sp,
                            fontWeight = FontWeight.Bold,
                            fontFamily = JetBrainsMonoFontFamily
                        )
                    }
                }
            }

            // =====================================================================
            // 2 & 3. WORKSPACE BODY (Horizontal 50/50 Split OR Portrait 2:1 Stack)
            // =====================================================================
            if (isHorizontal) {
                if (visualizerEnabled) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .weight(1f)
                            .testTag("home_horizontal_split"),
                        horizontalArrangement = Arrangement.spacedBy(12.dp),
                        verticalAlignment = Alignment.Top
                    ) {
                        HomeControlsCard(
                            isRunning = isRunning,
                            isPaused = isPaused,
                            pushToTalkEnabled = pushToTalkEnabled,
                            isPttPressed = isPttPressed,
                            connectionMode = connectionMode,
                            showQrScanner = showQrScanner,
                            ip = ip,
                            port = port,
                            isScanningPc = isScanningPc,
                            scanFeedback = scanFeedback,
                            streamKeyHex = streamKeyHex,
                            transportMode = transportMode,
                            voiceChatSummary = voiceChatSummary,
                            controlsEditable = controlsEditable,
                            isValidIp = isValidIp,
                            isValidPort = isValidPort,
                            compactHorizontal = true,
                            visualizerVisible = true,
                            onConnectionModeSelected = onConnectionModeSelected,
                            onQrCodeClick = onQrCodeClick,
                            onIpChange = onIpChange,
                            onPortChange = onPortChange,
                            onScanClick = onScanClick,
                            onTransportModeSelected = onTransportModeSelected,
                            onPttToggleChange = onPttToggleChange,
                            onPttPressChange = onPttPressChange,
                            onStartClick = onStartClick,
                            onStopClick = onStopClick,
                            onPauseClick = onPauseClick,
                            onOpenVoiceChat = onOpenVoiceChat,
                            onVoiceChatToggleMute = onVoiceChatToggleMute,
                            onVoiceChatToggleDeafen = onVoiceChatToggleDeafen,
                            onVoiceChatLeaveRoom = onVoiceChatLeaveRoom,
                            onVoiceChatPttToggleChange = onVoiceChatPttToggleChange,
                            onVoiceChatPttPressChange = onVoiceChatPttPressChange,
                            onClearStreamKey = onClearStreamKey,
                            modifier = Modifier
                                .weight(1f)
                                .fillMaxHeight()
                                .testTag("home_section_controls")
                        )

                        AudioVisualizer(
                            snapshotFlow = visualizerSnapshotFlow,
                            style = visualizerStyle,
                            isRunning = isRunning || voiceChatSummary.inRoom,
                            isPaused = if (voiceChatSummary.inRoom) voiceChatSummary.isMuted else isPaused,
                            isPttMuted = if (voiceChatSummary.inRoom) vcPttMuted else isPttMuted,
                            onHideClick = { onVisualizerEnabledChange(false) },
                            modifier = Modifier
                                .weight(1f)
                                .fillMaxHeight()
                        )
                    }
                } else {
                    Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .weight(1f)
                            .testTag("home_horizontal_split"),
                        contentAlignment = Alignment.Center
                    ) {
                        HomeControlsCard(
                            isRunning = isRunning,
                            isPaused = isPaused,
                            pushToTalkEnabled = pushToTalkEnabled,
                            isPttPressed = isPttPressed,
                            connectionMode = connectionMode,
                            showQrScanner = showQrScanner,
                            ip = ip,
                            port = port,
                            isScanningPc = isScanningPc,
                            scanFeedback = scanFeedback,
                            streamKeyHex = streamKeyHex,
                            transportMode = transportMode,
                            voiceChatSummary = voiceChatSummary,
                            controlsEditable = controlsEditable,
                            isValidIp = isValidIp,
                            isValidPort = isValidPort,
                            compactHorizontal = true,
                            visualizerVisible = false,
                            onConnectionModeSelected = onConnectionModeSelected,
                            onQrCodeClick = onQrCodeClick,
                            onIpChange = onIpChange,
                            onPortChange = onPortChange,
                            onScanClick = onScanClick,
                            onTransportModeSelected = onTransportModeSelected,
                            onPttToggleChange = onPttToggleChange,
                            onPttPressChange = onPttPressChange,
                            onStartClick = onStartClick,
                            onStopClick = onStopClick,
                            onPauseClick = onPauseClick,
                            onOpenVoiceChat = onOpenVoiceChat,
                            onVoiceChatToggleMute = onVoiceChatToggleMute,
                            onVoiceChatToggleDeafen = onVoiceChatToggleDeafen,
                            onVoiceChatLeaveRoom = onVoiceChatLeaveRoom,
                            onVoiceChatPttToggleChange = onVoiceChatPttToggleChange,
                            onVoiceChatPttPressChange = onVoiceChatPttPressChange,
                            onClearStreamKey = onClearStreamKey,
                            modifier = Modifier
                                .fillMaxWidth()
                                .widthIn(max = 820.dp)
                                .fillMaxHeight()
                                .testTag("home_section_controls")
                        )
                    }
                }
            } else {
                HomeControlsCard(
                    isRunning = isRunning,
                    isPaused = isPaused,
                    pushToTalkEnabled = pushToTalkEnabled,
                    isPttPressed = isPttPressed,
                    connectionMode = connectionMode,
                    showQrScanner = showQrScanner,
                    ip = ip,
                    port = port,
                    isScanningPc = isScanningPc,
                    scanFeedback = scanFeedback,
                    streamKeyHex = streamKeyHex,
                    transportMode = transportMode,
                    voiceChatSummary = voiceChatSummary,
                    controlsEditable = controlsEditable,
                    isValidIp = isValidIp,
                    isValidPort = isValidPort,
                    compactHorizontal = false,
                    visualizerVisible = visualizerEnabled,
                    onConnectionModeSelected = onConnectionModeSelected,
                    onQrCodeClick = onQrCodeClick,
                    onIpChange = onIpChange,
                    onPortChange = onPortChange,
                    onScanClick = onScanClick,
                    onTransportModeSelected = onTransportModeSelected,
                    onPttToggleChange = onPttToggleChange,
                    onPttPressChange = onPttPressChange,
                    onStartClick = onStartClick,
                    onStopClick = onStopClick,
                    onPauseClick = onPauseClick,
                    onOpenVoiceChat = onOpenVoiceChat,
                    onVoiceChatToggleMute = onVoiceChatToggleMute,
                    onVoiceChatToggleDeafen = onVoiceChatToggleDeafen,
                    onVoiceChatLeaveRoom = onVoiceChatLeaveRoom,
                    onVoiceChatPttToggleChange = onVoiceChatPttToggleChange,
                    onVoiceChatPttPressChange = onVoiceChatPttPressChange,
                    onClearStreamKey = onClearStreamKey,
                    modifier = Modifier
                        .fillMaxWidth()
                        .weight(if (visualizerEnabled) 2f else 1f)
                        .testTag("home_section_controls")
                )

                if (visualizerEnabled) {
                    AudioVisualizer(
                        snapshotFlow = visualizerSnapshotFlow,
                        style = visualizerStyle,
                        isRunning = isRunning || voiceChatSummary.inRoom,
                        isPaused = if (voiceChatSummary.inRoom) voiceChatSummary.isMuted else isPaused,
                        isPttMuted = if (voiceChatSummary.inRoom) vcPttMuted else isPttMuted,
                        onHideClick = { onVisualizerEnabledChange(false) },
                        modifier = Modifier
                            .fillMaxWidth()
                            .weight(1f)
                            .heightIn(min = 140.dp)
                    )
                }
            }
        }
    }
}

@Composable
private fun HomeSessionTimerText(
    inRoom: Boolean,
    isSessionActive: Boolean,
    streamElapsedSecondsFlow: StateFlow<Long>,
    vcElapsedSecondsFlow: StateFlow<Long>
) {
    val colors = PhoneMicTheme.colors
    val elapsedSeconds by (if (inRoom) vcElapsedSecondsFlow else streamElapsedSecondsFlow).collectAsStateWithLifecycle()
    Text(
        text = formatElapsedHms(elapsedSeconds),
        color = if (isSessionActive) colors.accent else colors.textMuted,
        fontSize = 14.sp,
        fontFamily = JetBrainsMonoFontFamily,
        fontWeight = FontWeight.Bold,
        modifier = Modifier.testTag("home_connection_timer")
    )
}

@Composable
private fun HomeControlsCard(
    isRunning: Boolean,
    isPaused: Boolean,
    pushToTalkEnabled: Boolean,
    isPttPressed: Boolean,
    connectionMode: String,
    showQrScanner: Boolean,
    ip: String,
    port: String,
    isScanningPc: Boolean,
    scanFeedback: String?,
    streamKeyHex: String,
    transportMode: String,
    voiceChatSummary: HomeVoiceChatSummary,
    controlsEditable: Boolean,
    isValidIp: Boolean,
    isValidPort: Boolean,
    compactHorizontal: Boolean,
    visualizerVisible: Boolean,
    onConnectionModeSelected: (String) -> Unit,
    onQrCodeClick: () -> Unit,
    onIpChange: (String) -> Unit,
    onPortChange: (String) -> Unit,
    onScanClick: () -> Unit,
    onTransportModeSelected: (String) -> Unit,
    onPttToggleChange: (Boolean) -> Unit,
    onPttPressChange: (Boolean) -> Unit,
    onStartClick: () -> Unit,
    onStopClick: () -> Unit,
    onPauseClick: () -> Unit,
    onOpenVoiceChat: () -> Unit,
    onVoiceChatToggleMute: () -> Unit,
    onVoiceChatToggleDeafen: () -> Unit,
    onVoiceChatLeaveRoom: () -> Unit,
    onVoiceChatPttToggleChange: (Boolean) -> Unit,
    onVoiceChatPttPressChange: (Boolean) -> Unit,
    onClearStreamKey: () -> Unit = {},
    modifier: Modifier = Modifier
) {
    val colors = PhoneMicTheme.colors
    val segmentedColors = SegmentedButtonDefaults.colors(
        activeContainerColor = colors.accent,
        activeContentColor = colors.onAccent,
        activeBorderColor = colors.accent,
        inactiveContainerColor = colors.nestedSurface,
        inactiveContentColor = colors.textPrimary,
        inactiveBorderColor = colors.border,
        disabledActiveContainerColor = colors.accent.copy(alpha = 0.5f),
        disabledInactiveContainerColor = colors.nestedSurface.copy(alpha = 0.5f)
    )

    OutlinedCard(
        modifier = modifier,
        shape = RoundedCornerShape(14.dp),
        colors = CardDefaults.outlinedCardColors(containerColor = colors.cardSurface),
        border = BorderStroke(1.dp, colors.border)
    ) {
        BoxWithConstraints(
            modifier = Modifier
                .fillMaxSize()
                .padding(
                    horizontal = if (compactHorizontal) 14.dp else 14.dp,
                    vertical = if (compactHorizontal) 8.dp else 10.dp
                )
        ) {
            val twoColumnExpanded = compactHorizontal && !visualizerVisible && maxWidth >= 560.dp

            if (voiceChatSummary.inRoom) {
                HomeVoiceChatControlsContent(
                    voiceChatSummary = voiceChatSummary,
                    compactHorizontal = compactHorizontal,
                    twoColumnExpanded = twoColumnExpanded,
                    onOpenVoiceChat = onOpenVoiceChat,
                    onToggleMute = onVoiceChatToggleMute,
                    onToggleDeafen = onVoiceChatToggleDeafen,
                    onLeaveRoom = onVoiceChatLeaveRoom,
                    onPttToggleChange = onVoiceChatPttToggleChange,
                    onPttPressChange = onVoiceChatPttPressChange
                )
            } else if (twoColumnExpanded) {
                val needTwoColScroll = maxHeight < 185.dp
                Row(
                    modifier = Modifier
                        .fillMaxSize()
                        .then(if (needTwoColScroll) Modifier.verticalScroll(rememberScrollState()) else Modifier)
                        .testTag("home_controls_two_column"),
                    horizontalArrangement = Arrangement.spacedBy(16.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    // Left Half inside Section 2: Connection Mode + Target IP/Port/Scan
                    Column(
                        modifier = Modifier
                            .weight(1.1f)
                            .then(if (needTwoColScroll) Modifier else Modifier.fillMaxHeight()),
                        verticalArrangement = Arrangement.spacedBy(10.dp, Alignment.CenterVertically)
                    ) {
                        Text(
                            text = "CONNECTION & TARGET",
                            color = colors.textSecondary,
                            fontSize = 10.5.sp,
                            fontWeight = FontWeight.Bold,
                            letterSpacing = 0.7.sp
                        )

                        ConnectionModeSegmentedRow(
                            connectionMode = connectionMode,
                            showQrScanner = showQrScanner,
                            controlsEditable = controlsEditable,
                            segmentedColors = segmentedColors,
                            onConnectionModeSelected = onConnectionModeSelected,
                            onQrCodeClick = onQrCodeClick
                        )

                        IpPortScanSection(
                            ip = ip,
                            port = port,
                            isScanningPc = isScanningPc,
                            scanFeedback = scanFeedback,
                            streamKeyHex = streamKeyHex,
                            controlsEditable = controlsEditable,
                            isValidIp = isValidIp,
                            isValidPort = isValidPort,
                            compactHorizontal = true,
                            onIpChange = onIpChange,
                            onPortChange = onPortChange,
                            onScanClick = onScanClick,
                            onClearStreamKey = onClearStreamKey
                        )
                    }

                    Box(
                        modifier = Modifier
                            .width(1.dp)
                            .fillMaxHeight(0.84f)
                            .background(colors.border)
                    )

                    // Right Half inside Section 2: Transport Protocol + Push-to-Talk + Primary Actions
                    Column(
                        modifier = Modifier
                            .weight(1f)
                            .then(if (needTwoColScroll) Modifier else Modifier.fillMaxHeight()),
                        verticalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterVertically)
                    ) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Text(
                                text = "TRANSPORT & STREAM",
                                color = colors.textSecondary,
                                fontSize = 10.5.sp,
                                fontWeight = FontWeight.Bold,
                                letterSpacing = 0.7.sp
                            )
                            if (!controlsEditable) {
                                Text(
                                    text = "Locked while live",
                                    color = colors.textMuted,
                                    fontSize = 10.5.sp
                                )
                            }
                        }

                        TransportSegmentedRow(
                            transportMode = transportMode,
                            controlsEditable = controlsEditable,
                            segmentedColors = segmentedColors,
                            shortLabels = false,
                            onTransportModeSelected = onTransportModeSelected,
                            modifier = Modifier.fillMaxWidth()
                        )

                        PttQuickToggleSurface(
                            pushToTalkEnabled = pushToTalkEnabled,
                            showIcon = true,
                            labelText = "Push-to-Talk",
                            onPttToggleChange = onPttToggleChange,
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(48.dp)
                        )

                        PrimaryStreamActionsRow(
                            isRunning = isRunning,
                            isPaused = isPaused,
                            pushToTalkEnabled = pushToTalkEnabled,
                            isPttPressed = isPttPressed,
                            actionHeight = 48.dp,
                            onPttPressChange = onPttPressChange,
                            onStartClick = onStartClick,
                            onStopClick = onStopClick,
                            onPauseClick = onPauseClick
                        )
                    }
                }
            } else {
                val useInternalScroll = compactHorizontal && maxHeight < 192.dp
                val compactSpacing = compactHorizontal && maxHeight < 228.dp
                val wideInlineRow = compactHorizontal && maxWidth >= 460.dp

                Column(
                    modifier = if (useInternalScroll) {
                        Modifier
                            .fillMaxWidth()
                            .verticalScroll(rememberScrollState())
                    } else {
                        Modifier.fillMaxSize()
                    },
                    verticalArrangement = when {
                        useInternalScroll -> Arrangement.spacedBy(6.dp)
                        compactSpacing -> Arrangement.spacedBy(4.dp, Alignment.CenterVertically)
                        else -> Arrangement.SpaceEvenly
                    }
                ) {

                    // 2A. M3 SingleChoiceSegmentedButtonRow: Wi-Fi | USB | QR Code
                    ConnectionModeSegmentedRow(
                        connectionMode = connectionMode,
                        showQrScanner = showQrScanner,
                        controlsEditable = controlsEditable,
                        segmentedColors = segmentedColors,
                        onConnectionModeSelected = onConnectionModeSelected,
                        onQrCodeClick = onQrCodeClick
                    )

                    // 2B. Target IP + Port + Instant Scan Button (+ feedback)
                    IpPortScanSection(
                        ip = ip,
                        port = port,
                        isScanningPc = isScanningPc,
                        scanFeedback = scanFeedback,
                        streamKeyHex = streamKeyHex,
                        controlsEditable = controlsEditable,
                        isValidIp = isValidIp,
                        isValidPort = isValidPort,
                        compactHorizontal = compactHorizontal,
                        onIpChange = onIpChange,
                        onPortChange = onPortChange,
                        onScanClick = onScanClick,
                        onClearStreamKey = onClearStreamKey
                    )

                    // 2C & 2D. Transport Protocol + Push-to-Talk
                    if (compactHorizontal) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            TransportSegmentedRow(
                                transportMode = transportMode,
                                controlsEditable = controlsEditable,
                                segmentedColors = segmentedColors,
                                shortLabels = !wideInlineRow,
                                onTransportModeSelected = onTransportModeSelected,
                                modifier = Modifier.weight(1.35f)
                            )

                            PttQuickToggleSurface(
                                pushToTalkEnabled = pushToTalkEnabled,
                                showIcon = false,
                                labelText = if (wideInlineRow) "Push-to-Talk" else "PTT",
                                onPttToggleChange = onPttToggleChange,
                                modifier = Modifier
                                    .weight(1f)
                                    .height(48.dp)
                            )
                        }
                    } else {
                        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                Text(
                                    text = "TRANSPORT PROTOCOL",
                                    color = colors.textSecondary,
                                    fontSize = 10.5.sp,
                                    fontWeight = FontWeight.Bold,
                                    letterSpacing = 0.7.sp
                                )
                                if (!controlsEditable) {
                                    Text(
                                        text = "Locked while streaming",
                                        color = colors.textMuted,
                                        fontSize = 10.5.sp
                                    )
                                }
                            }

                            TransportSegmentedRow(
                                transportMode = transportMode,
                                controlsEditable = controlsEditable,
                                segmentedColors = segmentedColors,
                                shortLabels = false,
                                onTransportModeSelected = onTransportModeSelected,
                                modifier = Modifier.fillMaxWidth()
                            )
                        }

                        PttQuickToggleSurface(
                            pushToTalkEnabled = pushToTalkEnabled,
                            showIcon = true,
                            labelText = "Push-to-Talk",
                            onPttToggleChange = onPttToggleChange,
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(48.dp)
                        )
                    }

                    // 2E. Primary Actions: Start / Stop + Mute (or Hold to Talk when PTT active)
                    PrimaryStreamActionsRow(
                        isRunning = isRunning,
                        isPaused = isPaused,
                        pushToTalkEnabled = pushToTalkEnabled,
                        isPttPressed = isPttPressed,
                        actionHeight = if (compactHorizontal) 48.dp else 50.dp,
                        onPttPressChange = onPttPressChange,
                        onStartClick = onStartClick,
                        onStopClick = onStopClick,
                        onPauseClick = onPauseClick
                    )
                }
            }
        }
    }
}

@Composable
private fun ConnectionModeSegmentedRow(
    connectionMode: String,
    showQrScanner: Boolean,
    controlsEditable: Boolean,
    segmentedColors: androidx.compose.material3.SegmentedButtonColors,
    onConnectionModeSelected: (String) -> Unit,
    onQrCodeClick: () -> Unit
) {
    SingleChoiceSegmentedButtonRow(
        modifier = Modifier
            .fillMaxWidth()
            .testTag("connection_segmented_bar")
    ) {
        SegmentedButton(
            selected = connectionMode == PhoneMicService.CONNECTION_WIFI && !showQrScanner,
            onClick = { onConnectionModeSelected(PhoneMicService.CONNECTION_WIFI) },
            enabled = controlsEditable,
            shape = SegmentedButtonDefaults.itemShape(index = 0, count = 3),
            colors = segmentedColors,
            icon = {},
            label = {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(5.dp)
                ) {
                    Icon(Icons.Default.Wifi, contentDescription = null, modifier = Modifier.size(16.dp))
                    Text(stringResource(R.string.conn_wifi), fontSize = 12.sp, maxLines = 1)
                }
            },
            modifier = Modifier.testTag("conn_mode_wifi")
        )

        SegmentedButton(
            selected = connectionMode == PhoneMicService.CONNECTION_USB && !showQrScanner,
            onClick = { onConnectionModeSelected(PhoneMicService.CONNECTION_USB) },
            enabled = controlsEditable,
            shape = SegmentedButtonDefaults.itemShape(index = 1, count = 3),
            colors = segmentedColors,
            icon = {},
            label = {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(5.dp)
                ) {
                    Icon(Icons.Default.Usb, contentDescription = null, modifier = Modifier.size(16.dp))
                    Text(stringResource(R.string.conn_usb), fontSize = 12.sp, maxLines = 1)
                }
            },
            modifier = Modifier.testTag("conn_mode_usb")
        )

        SegmentedButton(
            selected = showQrScanner,
            onClick = onQrCodeClick,
            enabled = controlsEditable,
            shape = SegmentedButtonDefaults.itemShape(index = 2, count = 3),
            colors = segmentedColors,
            icon = {},
            label = {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(5.dp)
                ) {
                    Icon(Icons.Default.QrCodeScanner, contentDescription = null, modifier = Modifier.size(16.dp))
                    Text(stringResource(R.string.conn_qr_code), fontSize = 12.sp, maxLines = 1)
                }
            },
            modifier = Modifier.testTag("conn_mode_qr")
        )
    }
}

@Composable
private fun IpPortScanSection(
    ip: String,
    port: String,
    isScanningPc: Boolean,
    scanFeedback: String?,
    streamKeyHex: String,
    controlsEditable: Boolean,
    isValidIp: Boolean,
    isValidPort: Boolean,
    compactHorizontal: Boolean,
    onIpChange: (String) -> Unit,
    onPortChange: (String) -> Unit,
    onScanClick: () -> Unit,
    onClearStreamKey: () -> Unit = {}
) {
    val colors = PhoneMicTheme.colors
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            OutlinedTextField(
                value = ip,
                onValueChange = onIpChange,
                enabled = controlsEditable,
                singleLine = true,
                isError = !isValidIp && ip.isNotEmpty(),
                label = { Text("IP Address", fontSize = 11.sp) },
                textStyle = TextStyle(
                    fontFamily = JetBrainsMonoFontFamily,
                    fontSize = 13.sp,
                    fontWeight = FontWeight.Medium,
                    color = colors.textPrimary
                ),
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
                shape = RoundedCornerShape(10.dp),
                colors = OutlinedTextFieldDefaults.colors(
                    focusedBorderColor = colors.accent,
                    unfocusedBorderColor = colors.border,
                    focusedLabelColor = colors.accent,
                    unfocusedLabelColor = colors.textSecondary,
                    focusedContainerColor = colors.nestedSurface,
                    unfocusedContainerColor = colors.nestedSurface,
                    disabledContainerColor = colors.nestedSurface.copy(alpha = 0.6f),
                    disabledBorderColor = colors.border.copy(alpha = 0.6f),
                    disabledTextColor = colors.textMuted
                ),
                modifier = Modifier
                    .weight(1.65f)
                    .testTag("ip_address_input")
            )

            OutlinedTextField(
                value = port,
                onValueChange = onPortChange,
                enabled = controlsEditable,
                singleLine = true,
                isError = !isValidPort && port.isNotEmpty(),
                label = { Text("Port", fontSize = 11.sp) },
                textStyle = TextStyle(
                    fontFamily = JetBrainsMonoFontFamily,
                    fontSize = 13.sp,
                    fontWeight = FontWeight.Medium,
                    color = colors.textPrimary
                ),
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                shape = RoundedCornerShape(10.dp),
                colors = OutlinedTextFieldDefaults.colors(
                    focusedBorderColor = colors.accent,
                    unfocusedBorderColor = colors.border,
                    focusedLabelColor = colors.accent,
                    unfocusedLabelColor = colors.textSecondary,
                    focusedContainerColor = colors.nestedSurface,
                    unfocusedContainerColor = colors.nestedSurface,
                    disabledContainerColor = colors.nestedSurface.copy(alpha = 0.6f),
                    disabledBorderColor = colors.border.copy(alpha = 0.6f),
                    disabledTextColor = colors.textMuted
                ),
                modifier = Modifier
                    .weight(0.95f)
                    .testTag("port_input")
            )

            OutlinedButton(
                onClick = onScanClick,
                enabled = controlsEditable && !isScanningPc,
                shape = RoundedCornerShape(10.dp),
                border = BorderStroke(1.dp, if (controlsEditable) colors.accent else colors.border),
                colors = ButtonDefaults.outlinedButtonColors(
                    contentColor = colors.accent,
                    containerColor = colors.accentSoftBg
                ),
                modifier = Modifier
                    .padding(top = if (compactHorizontal) 3.dp else 5.dp)
                    .height(if (compactHorizontal) 48.dp else 52.dp)
                    .testTag("scan_pc_button")
            ) {
                if (isScanningPc) {
                    CircularProgressIndicator(
                        modifier = Modifier.size(16.dp),
                        strokeWidth = 2.dp,
                        color = colors.accent
                    )
                } else {
                    Icon(
                        imageVector = Icons.Default.Radar,
                        contentDescription = "Auto-detect PC",
                        modifier = Modifier.size(16.dp)
                    )
                    Spacer(modifier = Modifier.width(4.dp))
                    Text(
                        text = stringResource(R.string.btn_scan_auto),
                        fontSize = 12.sp,
                        fontWeight = FontWeight.Bold,
                        maxLines = 1
                    )
                }
            }
        }

        if (!scanFeedback.isNullOrBlank()) {
            Text(
                text = scanFeedback,
                color = colors.accent,
                fontSize = 11.sp,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
        }

        if (streamKeyHex.isNotEmpty()) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .testTag("stream_key_active_row"),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = "PM05 Auth: ****${streamKeyHex.takeLast(4)}",
                    color = colors.statusConnected,
                    fontSize = 11.sp,
                    fontFamily = JetBrainsMonoFontFamily,
                    fontWeight = FontWeight.SemiBold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
                androidx.compose.material3.TextButton(
                    onClick = onClearStreamKey,
                    enabled = controlsEditable,
                    modifier = Modifier.testTag("clear_stream_key_button")
                ) {
                    Text(
                        text = "Clear Key",
                        fontSize = 11.sp,
                        fontWeight = FontWeight.Bold
                    )
                }
            }
        }
    }
}

@Composable
private fun TransportSegmentedRow(
    transportMode: String,
    controlsEditable: Boolean,
    segmentedColors: androidx.compose.material3.SegmentedButtonColors,
    shortLabels: Boolean,
    onTransportModeSelected: (String) -> Unit,
    modifier: Modifier = Modifier
) {
    SingleChoiceSegmentedButtonRow(
        modifier = modifier.testTag("transport_segmented_bar")
    ) {
        SegmentedButton(
            selected = transportMode == PhoneMicService.TRANSPORT_UDP,
            onClick = { onTransportModeSelected(PhoneMicService.TRANSPORT_UDP) },
            enabled = controlsEditable,
            shape = SegmentedButtonDefaults.itemShape(index = 0, count = 2),
            colors = segmentedColors,
            icon = {},
            label = {
                Text(
                    text = if (shortLabels) "UDP" else stringResource(R.string.transport_udp_short),
                    fontSize = 12.sp,
                    fontWeight = FontWeight.SemiBold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
            },
            modifier = Modifier.testTag("home_transport_udp")
        )

        SegmentedButton(
            selected = transportMode == PhoneMicService.TRANSPORT_TCP,
            onClick = { onTransportModeSelected(PhoneMicService.TRANSPORT_TCP) },
            enabled = controlsEditable,
            shape = SegmentedButtonDefaults.itemShape(index = 1, count = 2),
            colors = segmentedColors,
            icon = {},
            label = {
                Text(
                    text = if (shortLabels) "TCP" else stringResource(R.string.transport_tcp_short),
                    fontSize = 12.sp,
                    fontWeight = FontWeight.SemiBold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
            },
            modifier = Modifier.testTag("home_transport_tcp")
        )
    }
}

@Composable
private fun PttQuickToggleSurface(
    pushToTalkEnabled: Boolean,
    showIcon: Boolean,
    labelText: String,
    onPttToggleChange: (Boolean) -> Unit,
    modifier: Modifier = Modifier
) {
    val colors = PhoneMicTheme.colors
    Surface(
        onClick = { onPttToggleChange(!pushToTalkEnabled) },
        shape = RoundedCornerShape(10.dp),
        color = colors.nestedSurface,
        border = BorderStroke(1.dp, colors.border),
        modifier = modifier
    ) {
        Row(
            modifier = Modifier
                .fillMaxSize()
                .padding(horizontal = if (showIcon) 12.dp else 10.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                if (showIcon) {
                    Icon(
                        imageVector = Icons.Default.TouchApp,
                        contentDescription = null,
                        tint = if (pushToTalkEnabled) colors.accent else colors.textSecondary,
                        modifier = Modifier.size(18.dp)
                    )
                }
                Text(
                    text = labelText,
                    color = colors.textPrimary,
                    fontSize = if (showIcon) 13.sp else 12.5.sp,
                    fontWeight = FontWeight.SemiBold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
            }

            Switch(
                checked = pushToTalkEnabled,
                onCheckedChange = onPttToggleChange,
                modifier = Modifier.testTag("home_ptt_toggle"),
                colors = SwitchDefaults.colors(
                    checkedThumbColor = colors.onAccent,
                    checkedTrackColor = colors.accent,
                    uncheckedThumbColor = colors.textSecondary,
                    uncheckedTrackColor = colors.cardSurface
                )
            )
        }
    }
}

@Composable
private fun PrimaryStreamActionsRow(
    isRunning: Boolean,
    isPaused: Boolean,
    pushToTalkEnabled: Boolean,
    isPttPressed: Boolean,
    actionHeight: androidx.compose.ui.unit.Dp,
    onPttPressChange: (Boolean) -> Unit,
    onStartClick: () -> Unit,
    onStopClick: () -> Unit,
    onPauseClick: () -> Unit
) {
    val colors = PhoneMicTheme.colors
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        if (!isRunning) {
            Button(
                onClick = onStartClick,
                shape = RoundedCornerShape(10.dp),
                colors = ButtonDefaults.buttonColors(
                    containerColor = colors.accent,
                    contentColor = colors.onAccent
                ),
                elevation = ButtonDefaults.buttonElevation(0.dp, 0.dp, 0.dp),
                modifier = Modifier
                    .weight(1.45f)
                    .height(actionHeight)
                    .testTag("start_streaming_button")
            ) {
                Icon(
                    imageVector = Icons.Default.PlayArrow,
                    contentDescription = null,
                    modifier = Modifier.size(19.dp)
                )
                Spacer(modifier = Modifier.width(6.dp))
                Text(
                    text = stringResource(R.string.btn_start_short),
                    fontSize = 14.sp,
                    fontWeight = FontWeight.Bold
                )
            }

            OutlinedButton(
                onClick = {},
                enabled = false,
                shape = RoundedCornerShape(10.dp),
                border = BorderStroke(1.dp, colors.border.copy(alpha = 0.6f)),
                colors = ButtonDefaults.outlinedButtonColors(
                    disabledContentColor = colors.textMuted
                ),
                modifier = Modifier
                    .weight(1f)
                    .height(actionHeight)
                    .testTag("pause_resume_button")
            ) {
                Icon(
                    imageVector = Icons.Default.MicOff,
                    contentDescription = null,
                    modifier = Modifier.size(17.dp)
                )
                Spacer(modifier = Modifier.width(5.dp))
                Text(
                    text = stringResource(R.string.btn_mute_short),
                    fontSize = 13.sp,
                    fontWeight = FontWeight.SemiBold
                )
            }
        } else if (pushToTalkEnabled) {
            Button(
                onClick = onStopClick,
                shape = RoundedCornerShape(10.dp),
                colors = ButtonDefaults.buttonColors(
                    containerColor = colors.statusError,
                    contentColor = Color.White
                ),
                elevation = ButtonDefaults.buttonElevation(0.dp, 0.dp, 0.dp),
                modifier = Modifier
                    .weight(0.9f)
                    .height(actionHeight)
                    .testTag("stop_streaming_button")
            ) {
                Icon(
                    imageVector = Icons.Default.Stop,
                    contentDescription = null,
                    modifier = Modifier.size(18.dp)
                )
                Spacer(modifier = Modifier.width(4.dp))
                Text(
                    text = stringResource(R.string.btn_stop_short),
                    fontSize = 13.sp,
                    fontWeight = FontWeight.Bold
                )
            }

            Surface(
                shape = RoundedCornerShape(10.dp),
                color = if (isPttPressed) colors.statusConnected else colors.accentSoftBg,
                border = BorderStroke(
                    width = 1.5.dp,
                    color = if (isPttPressed) colors.statusConnected else colors.accent
                ),
                modifier = Modifier
                    .weight(1.6f)
                    .height(actionHeight)
                    .pointerInput(Unit) {
                        detectTapGestures(
                            onPress = {
                                onPttPressChange(true)
                                try {
                                    awaitRelease()
                                } finally {
                                    onPttPressChange(false)
                                }
                            }
                        )
                    }
                    .testTag("ptt_hold_button")
            ) {
                Row(
                    modifier = Modifier.fillMaxSize(),
                    horizontalArrangement = Arrangement.Center,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Icon(
                        imageVector = if (isPttPressed) Icons.Default.Mic else Icons.Default.TouchApp,
                        contentDescription = "Hold to talk",
                        tint = if (isPttPressed) Color.White else colors.accent,
                        modifier = Modifier.size(18.dp)
                    )
                    Spacer(modifier = Modifier.width(6.dp))
                    Text(
                        text = if (isPttPressed) "TALKING" else "HOLD TO TALK",
                        color = if (isPttPressed) Color.White else colors.accent,
                        fontSize = 12.5.sp,
                        fontWeight = FontWeight.Bold,
                        maxLines = 1
                    )
                }
            }
        } else {
            Button(
                onClick = onStopClick,
                shape = RoundedCornerShape(10.dp),
                colors = ButtonDefaults.buttonColors(
                    containerColor = colors.statusError,
                    contentColor = Color.White
                ),
                elevation = ButtonDefaults.buttonElevation(0.dp, 0.dp, 0.dp),
                modifier = Modifier
                    .weight(1.25f)
                    .height(actionHeight)
                    .testTag("stop_streaming_button")
            ) {
                Icon(
                    imageVector = Icons.Default.Stop,
                    contentDescription = null,
                    modifier = Modifier.size(18.dp)
                )
                Spacer(modifier = Modifier.width(6.dp))
                Text(
                    text = stringResource(R.string.btn_stop_short),
                    fontSize = 14.sp,
                    fontWeight = FontWeight.Bold
                )
            }

            OutlinedButton(
                onClick = onPauseClick,
                shape = RoundedCornerShape(10.dp),
                border = BorderStroke(
                    1.5.dp,
                    if (isPaused) colors.statusWarning else colors.border
                ),
                colors = ButtonDefaults.outlinedButtonColors(
                    containerColor = if (isPaused) colors.statusWarning.copy(alpha = 0.14f) else colors.nestedSurface,
                    contentColor = if (isPaused) colors.statusWarning else colors.textPrimary
                ),
                modifier = Modifier
                    .weight(1f)
                    .height(actionHeight)
                    .testTag("pause_resume_button")
            ) {
                Icon(
                    imageVector = if (isPaused) Icons.Default.PlayArrow else Icons.Default.Pause,
                    contentDescription = null,
                    modifier = Modifier.size(18.dp)
                )
                Spacer(modifier = Modifier.width(5.dp))
                Text(
                    text = stringResource(if (isPaused) R.string.btn_resume_short else R.string.btn_mute_short),
                    fontSize = 13.sp,
                    fontWeight = FontWeight.Bold
                )
            }
        }
    }
}

@Composable
private fun HomeVoiceChatControlsContent(
    voiceChatSummary: HomeVoiceChatSummary,
    compactHorizontal: Boolean,
    twoColumnExpanded: Boolean,
    onOpenVoiceChat: () -> Unit,
    onToggleMute: () -> Unit,
    onToggleDeafen: () -> Unit,
    onLeaveRoom: () -> Unit,
    onPttToggleChange: (Boolean) -> Unit,
    onPttPressChange: (Boolean) -> Unit
) {
    val colors = PhoneMicTheme.colors
    val isHost = voiceChatSummary.role == VoiceChatRole.HOST
    val effectiveMuted = voiceChatSummary.isMuted || (voiceChatSummary.isPttEnabled && !voiceChatSummary.isPttPressed)
    val actionHeight = if (compactHorizontal) 48.dp else 50.dp

    val roomSummaryStrip: @Composable () -> Unit = {
        Surface(
            shape = RoundedCornerShape(10.dp),
            color = colors.nestedSurface,
            border = BorderStroke(1.dp, colors.border),
            modifier = Modifier
                .fillMaxWidth()
                .testTag("home_vc_room_strip")
        ) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 12.dp, vertical = 10.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Surface(
                    shape = CircleShape,
                    color = colors.accentSoftBg,
                    modifier = Modifier.size(36.dp)
                ) {
                    Box(contentAlignment = Alignment.Center) {
                        Icon(
                            imageVector = Icons.Filled.RecordVoiceOver,
                            contentDescription = null,
                            tint = colors.accent,
                            modifier = Modifier.size(18.dp)
                        )
                    }
                }

                Column(
                    modifier = Modifier.weight(1f),
                    verticalArrangement = Arrangement.spacedBy(2.dp)
                ) {
                    Text(
                        text = voiceChatSummary.activeRoomName,
                        color = colors.textPrimary,
                        fontSize = 14.sp,
                        fontWeight = FontWeight.Bold,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis
                    )
                    Text(
                        text = buildString {
                            append(if (isHost) "Host" else "Client")
                            append(" • ${voiceChatSummary.peerCount} online")
                            if (voiceChatSummary.activeSpeakerName.isNotBlank()) {
                                append(" • ${voiceChatSummary.activeSpeakerName}")
                            }
                        },
                        color = colors.textSecondary,
                        fontSize = 11.sp,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis
                    )
                }

                FilledTonalIconButton(
                    onClick = onToggleDeafen,
                    colors = IconButtonDefaults.filledTonalIconButtonColors(
                        containerColor = if (voiceChatSummary.isDeafened) colors.statusError.copy(alpha = 0.16f) else colors.cardSurface,
                        contentColor = if (voiceChatSummary.isDeafened) colors.statusError else colors.textPrimary
                    ),
                    modifier = Modifier
                        .size(48.dp)
                        .testTag("home_vc_deafen_button")
                ) {
                    Icon(
                        imageVector = if (voiceChatSummary.isDeafened) {
                            Icons.AutoMirrored.Filled.VolumeOff
                        } else {
                            Icons.AutoMirrored.Filled.VolumeUp
                        },
                        contentDescription = stringResource(
                            if (voiceChatSummary.isDeafened) R.string.vc_unmute_spk_btn else R.string.vc_mute_spk_btn
                        ),
                        modifier = Modifier.size(18.dp)
                    )
                }

                FilledTonalButton(
                    onClick = onOpenVoiceChat,
                    shape = RoundedCornerShape(9.dp),
                    colors = ButtonDefaults.filledTonalButtonColors(
                        containerColor = colors.accentSoftBg,
                        contentColor = colors.accent
                    ),
                    modifier = Modifier
                        .heightIn(min = 48.dp)
                        .testTag("home_vc_open_room_button")
                ) {
                    Text(
                        text = stringResource(R.string.home_vc_room_btn),
                        fontSize = 12.sp,
                        fontWeight = FontWeight.Bold
                    )
                    Spacer(modifier = Modifier.width(4.dp))
                    Icon(
                        imageVector = Icons.AutoMirrored.Filled.OpenInNew,
                        contentDescription = null,
                        modifier = Modifier.size(14.dp)
                    )
                }
            }
        }
    }

    val micActionsRow: @Composable () -> Unit = {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(10.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            if (voiceChatSummary.isPttEnabled) {
                OutlinedButton(
                    onClick = onLeaveRoom,
                    shape = RoundedCornerShape(10.dp),
                    border = BorderStroke(1.dp, colors.statusError.copy(alpha = 0.6f)),
                    colors = ButtonDefaults.outlinedButtonColors(contentColor = colors.statusError),
                    modifier = Modifier
                        .weight(0.95f)
                        .height(actionHeight)
                        .testTag("home_vc_leave_button")
                ) {
                    Icon(
                        imageVector = Icons.AutoMirrored.Filled.ExitToApp,
                        contentDescription = null,
                        modifier = Modifier.size(17.dp)
                    )
                    Spacer(modifier = Modifier.width(5.dp))
                    Text(
                        text = stringResource(if (isHost) R.string.btn_close_short else R.string.btn_exit_short),
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Bold,
                        maxLines = 1
                    )
                }

                Surface(
                    shape = RoundedCornerShape(10.dp),
                    color = if (voiceChatSummary.isPttPressed) colors.statusConnected else colors.accentSoftBg,
                    border = BorderStroke(
                        width = 1.5.dp,
                        color = if (voiceChatSummary.isPttPressed) colors.statusConnected else colors.accent
                    ),
                    modifier = Modifier
                        .weight(1.55f)
                        .height(actionHeight)
                        .pointerInput(Unit) {
                            detectTapGestures(
                                onPress = {
                                    onPttPressChange(true)
                                    try {
                                        awaitRelease()
                                    } finally {
                                        onPttPressChange(false)
                                    }
                                }
                            )
                        }
                        .testTag("ptt_hold_button")
                ) {
                    Row(
                        modifier = Modifier.fillMaxSize(),
                        horizontalArrangement = Arrangement.Center,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Icon(
                            imageVector = if (voiceChatSummary.isPttPressed) Icons.Default.Mic else Icons.Default.TouchApp,
                            contentDescription = "Hold to talk",
                            tint = if (voiceChatSummary.isPttPressed) Color.White else colors.accent,
                            modifier = Modifier.size(18.dp)
                        )
                        Spacer(modifier = Modifier.width(6.dp))
                        Text(
                            text = if (voiceChatSummary.isPttPressed) "TALKING" else "HOLD TO TALK",
                            color = if (voiceChatSummary.isPttPressed) Color.White else colors.accent,
                            fontSize = 12.5.sp,
                            fontWeight = FontWeight.Bold,
                            maxLines = 1
                        )
                    }
                }
            } else {
                Button(
                    onClick = onToggleMute,
                    shape = RoundedCornerShape(10.dp),
                    colors = ButtonDefaults.buttonColors(
                        containerColor = if (effectiveMuted) colors.statusWarning else colors.accent,
                        contentColor = if (effectiveMuted) Color.Black else colors.onAccent
                    ),
                    elevation = ButtonDefaults.buttonElevation(0.dp, 0.dp, 0.dp),
                    modifier = Modifier
                        .weight(1.35f)
                        .height(actionHeight)
                        .testTag("pause_resume_button")
                ) {
                    Icon(
                        imageVector = if (effectiveMuted) Icons.Default.MicOff else Icons.Default.Mic,
                        contentDescription = null,
                        modifier = Modifier.size(18.dp)
                    )
                    Spacer(modifier = Modifier.width(6.dp))
                    Text(
                        text = stringResource(
                            if (voiceChatSummary.isMuted) R.string.vc_unmute_mic_btn else R.string.vc_mute_mic_btn
                        ),
                        fontSize = 13.5.sp,
                        fontWeight = FontWeight.Bold,
                        maxLines = 1
                    )
                }

                OutlinedButton(
                    onClick = onLeaveRoom,
                    shape = RoundedCornerShape(10.dp),
                    border = BorderStroke(1.dp, colors.statusError.copy(alpha = 0.6f)),
                    colors = ButtonDefaults.outlinedButtonColors(contentColor = colors.statusError),
                    modifier = Modifier
                        .weight(1f)
                        .height(actionHeight)
                        .testTag("home_vc_leave_button")
                ) {
                    Icon(
                        imageVector = Icons.AutoMirrored.Filled.ExitToApp,
                        contentDescription = null,
                        modifier = Modifier.size(17.dp)
                    )
                    Spacer(modifier = Modifier.width(5.dp))
                    Text(
                        text = stringResource(if (isHost) R.string.btn_close_short else R.string.btn_exit_short),
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Bold,
                        maxLines = 1
                    )
                }
            }
        }
    }

    if (twoColumnExpanded) {
        Row(
            modifier = Modifier
                .fillMaxSize()
                .testTag("home_vc_controls_two_column"),
            horizontalArrangement = Arrangement.spacedBy(16.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Column(
                modifier = Modifier.weight(1.05f),
                verticalArrangement = Arrangement.spacedBy(10.dp, Alignment.CenterVertically)
            ) {
                Text(
                    text = "ACTIVE VOICE ROOM",
                    color = colors.textSecondary,
                    fontSize = 10.5.sp,
                    fontWeight = FontWeight.Bold,
                    letterSpacing = 0.7.sp
                )
                roomSummaryStrip()
            }

            Box(
                modifier = Modifier
                    .width(1.dp)
                    .fillMaxHeight(0.84f)
                    .background(colors.border)
            )

            Column(
                modifier = Modifier.weight(1f),
                verticalArrangement = Arrangement.spacedBy(10.dp, Alignment.CenterVertically)
            ) {
                Text(
                    text = "VOICE CHAT MIC",
                    color = colors.textSecondary,
                    fontSize = 10.5.sp,
                    fontWeight = FontWeight.Bold,
                    letterSpacing = 0.7.sp
                )
                PttQuickToggleSurface(
                    pushToTalkEnabled = voiceChatSummary.isPttEnabled,
                    showIcon = true,
                    labelText = "Push-to-Talk",
                    onPttToggleChange = onPttToggleChange,
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(48.dp)
                )
                micActionsRow()
            }
        }
    } else {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .testTag("home_vc_controls"),
            verticalArrangement = Arrangement.spacedBy(10.dp, Alignment.CenterVertically)
        ) {
            Text(
                text = "VOICE CHAT MIC CONTROL",
                color = colors.textSecondary,
                fontSize = 10.5.sp,
                fontWeight = FontWeight.Bold,
                letterSpacing = 0.7.sp
            )
            roomSummaryStrip()
            PttQuickToggleSurface(
                pushToTalkEnabled = voiceChatSummary.isPttEnabled,
                showIcon = true,
                labelText = "Push-to-Talk",
                onPttToggleChange = onPttToggleChange,
                modifier = Modifier
                    .fillMaxWidth()
                    .height(48.dp)
            )
            micActionsRow()
        }
    }
}

internal fun formatElapsedHms(elapsedSeconds: Long): String {
    val hrs = elapsedSeconds / 3600
    val mins = (elapsedSeconds % 3600) / 60
    val secs = elapsedSeconds % 60
    return String.format(Locale.US, "%02d:%02d:%02d", hrs, mins, secs)
}
