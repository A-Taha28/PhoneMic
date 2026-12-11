package com.example.ui.screens

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.GraphicEq
import androidx.compose.material.icons.filled.Smartphone
import androidx.compose.material.icons.filled.Speed
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedCard
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.example.BuildConfig
import com.example.DeviceProfile
import com.example.R
import com.example.StreamTelemetry
import com.example.audio.AudioChannelOption
import com.example.audio.AudioFormatOption
import com.example.audio.AudioProtocol
import com.example.ui.components.BatteryOptimizationBanner
import com.example.ui.theme.JetBrainsMonoFontFamily
import com.example.ui.theme.PhoneMicTheme
import com.example.ui.voicechat.StatusVoiceChatSummary
import com.example.ui.voicechat.VoiceChatRole
import kotlinx.coroutines.flow.StateFlow
import java.util.Locale
import kotlin.math.roundToInt

@Composable
fun StatusScreen(
    isRunning: Boolean,
    isPaused: Boolean,
    isConnected: Boolean,
    pushToTalkEnabled: Boolean,
    isPttPressed: Boolean,
    sampleRateHz: Int,
    channels: Int,
    audioFormat: AudioFormatOption,
    transportMode: String,
    ip: String,
    port: String,
    connectionMode: String,
    gain: Float,
    isIgnoringBatteryOptimizations: Boolean,
    selectedMicName: String,
    streamTelemetryFlow: StateFlow<StreamTelemetry>,
    streamElapsedSecondsFlow: StateFlow<Long>,
    vcElapsedSecondsFlow: StateFlow<Long>,
    onBackToHome: () -> Unit,
    onBatteryDismissOrGranted: () -> Unit,
    voiceChatSummary: StatusVoiceChatSummary = StatusVoiceChatSummary(),
    modifier: Modifier = Modifier
) {
    val colors = PhoneMicTheme.colors

    val payloadBytes = remember(sampleRateHz, channels, audioFormat) {
        AudioProtocol.framePayloadBytes(sampleRateHz, channels, audioFormat)
    }
    val nominalKbps = remember(sampleRateHz, channels, audioFormat) {
        AudioProtocol.estimatedKbps(sampleRateHz, channels, audioFormat)
    }
    val channelOption = remember(channels) {
        AudioChannelOption.fromCount(channels)
    }
    val wireProtocol = remember(sampleRateHz, channels, audioFormat, transportMode) {
        if (AudioProtocol.isLegacyStandardStream(sampleRateHz, channels, audioFormat)) {
            "$transportMode (PM01–PM03)"
        } else {
            "$transportMode (PM04)"
        }
    }
    val targetReceiverText = remember(ip, port, connectionMode) {
        if (ip.isNotEmpty()) "$ip:$port ($connectionMode)" else "Not set"
    }
    val isPttMuted = pushToTalkEnabled && !isPttPressed

    BoxWithConstraints(
        modifier = modifier
            .fillMaxSize()
            .testTag("status_screen")
    ) {
        val isHorizontal = maxWidth > maxHeight && maxWidth >= 560.dp

        Column(
            modifier = Modifier.fillMaxSize()
        ) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 16.dp, vertical = 8.dp),
                horizontalArrangement = Arrangement.spacedBy(4.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                IconButton(
                    onClick = onBackToHome,
                    modifier = Modifier
                        .size(48.dp)
                        .testTag("status_back_button")
                ) {
                    Icon(
                        imageVector = Icons.AutoMirrored.Filled.ArrowBack,
                        contentDescription = stringResource(R.string.status_back_cd),
                        tint = colors.textPrimary
                    )
                }

                Text(
                    text = "Stream Status",
                    color = colors.textPrimary,
                    fontSize = 20.sp,
                    fontWeight = FontWeight.Bold,
                    modifier = Modifier.weight(1f)
                )

                val vcEffectiveMuted = voiceChatSummary.isMuted || (voiceChatSummary.isPttEnabled && !voiceChatSummary.isPttPressed)
                val (badgeColor, badgeLabel) = when {
                    voiceChatSummary.inRoom -> when {
                        voiceChatSummary.isDeafened -> colors.statusError to "VC DEAFENED"
                        vcEffectiveMuted -> colors.statusWarning to "VC MUTED"
                        else -> colors.statusConnected to "VOICE CHAT"
                    }
                    !isRunning -> colors.textMuted to "STANDBY"
                    isPaused || isPttMuted -> colors.statusWarning to "MUTED"
                    isConnected -> colors.statusConnected to "STREAMING"
                    else -> colors.statusWarning to "CONNECTING"
                }

                Surface(
                    shape = RoundedCornerShape(8.dp),
                    color = badgeColor.copy(alpha = 0.14f),
                    border = BorderStroke(1.dp, badgeColor.copy(alpha = 0.45f))
                ) {
                    Row(
                        modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(6.dp)
                    ) {
                        Box(
                            modifier = Modifier
                                .size(7.dp)
                                .background(badgeColor, CircleShape)
                        )
                        Text(
                            text = badgeLabel,
                            color = badgeColor,
                            fontSize = 10.5.sp,
                            fontFamily = JetBrainsMonoFontFamily,
                            fontWeight = FontWeight.Bold
                        )
                    }
                }
            }

            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .weight(1f)
                    .verticalScroll(rememberScrollState())
                    .padding(horizontal = 16.dp, vertical = 6.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp)
            ) {
                if (isHorizontal) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .testTag("status_horizontal_columns"),
                    horizontalArrangement = Arrangement.spacedBy(12.dp),
                    verticalAlignment = Alignment.Top
                ) {
                    Column(
                        modifier = Modifier.weight(1f),
                        verticalArrangement = Arrangement.spacedBy(12.dp)
                    ) {
                        BatteryOptimizationBanner(
                            isIgnored = isIgnoringBatteryOptimizations,
                            onDismissOrGranted = onBatteryDismissOrGranted
                        )

                        StatusLiveStreamSection(
                            isRunning = isRunning,
                            isPaused = isPaused,
                            isPttMuted = isPttMuted,
                            nominalKbps = nominalKbps,
                            streamTelemetryFlow = streamTelemetryFlow,
                            vcElapsedSecondsFlow = vcElapsedSecondsFlow,
                            voiceChatSummary = voiceChatSummary
                        )
                    }

                    Column(
                        modifier = Modifier.weight(1f),
                        verticalArrangement = Arrangement.spacedBy(12.dp)
                    ) {
                        StatusAudioSection(
                            gain = gain,
                            voiceChatSummary = voiceChatSummary,
                            sampleRateHz = sampleRateHz,
                            audioFormatLabel = audioFormat.label,
                            channelLabel = channelOption.label,
                            payloadBytes = payloadBytes,
                            wireProtocol = wireProtocol,
                            selectedMicName = selectedMicName
                        )

                        StatusDeviceSection(
                            voiceChatSummary = voiceChatSummary,
                            targetReceiverText = targetReceiverText,
                            streamElapsedSecondsFlow = streamElapsedSecondsFlow,
                            vcElapsedSecondsFlow = vcElapsedSecondsFlow
                        )
                    }
                }
            } else {
                BatteryOptimizationBanner(
                    isIgnored = isIgnoringBatteryOptimizations,
                    onDismissOrGranted = onBatteryDismissOrGranted
                )

                StatusLiveStreamSection(
                    isRunning = isRunning,
                    isPaused = isPaused,
                    isPttMuted = isPttMuted,
                    nominalKbps = nominalKbps,
                    streamTelemetryFlow = streamTelemetryFlow,
                    vcElapsedSecondsFlow = vcElapsedSecondsFlow,
                    voiceChatSummary = voiceChatSummary
                )

                StatusAudioSection(
                    gain = gain,
                    voiceChatSummary = voiceChatSummary,
                    sampleRateHz = sampleRateHz,
                    audioFormatLabel = audioFormat.label,
                    channelLabel = channelOption.label,
                    payloadBytes = payloadBytes,
                    wireProtocol = wireProtocol,
                    selectedMicName = selectedMicName
                )

                StatusDeviceSection(
                    voiceChatSummary = voiceChatSummary,
                    targetReceiverText = targetReceiverText,
                    streamElapsedSecondsFlow = streamElapsedSecondsFlow,
                    vcElapsedSecondsFlow = vcElapsedSecondsFlow
                )
            }

                Spacer(modifier = Modifier.height(8.dp))
            }
        }
    }
}

@Composable
private fun StatusLiveStreamSection(
    isRunning: Boolean,
    isPaused: Boolean,
    isPttMuted: Boolean,
    nominalKbps: Int,
    streamTelemetryFlow: StateFlow<StreamTelemetry>,
    vcElapsedSecondsFlow: StateFlow<Long>,
    voiceChatSummary: StatusVoiceChatSummary
) {
    val colors = PhoneMicTheme.colors
    StatusSectionCard(
        title = if (voiceChatSummary.inRoom) {
            stringResource(R.string.status_section_voice_chat)
        } else {
            stringResource(R.string.status_section_live_stream)
        },
        icon = Icons.Default.Speed,
        tag = "status_section_live_stream"
    ) {
        if (voiceChatSummary.inRoom) {
            val vcEffectiveMuted = voiceChatSummary.isMuted || (voiceChatSummary.isPttEnabled && !voiceChatSummary.isPttPressed)
            val livePeerCount = voiceChatSummary.peerItems.count { !it.effectivelyMuted }
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                MetricTile(
                    label = stringResource(R.string.stat_vc_role),
                    value = if (voiceChatSummary.role == VoiceChatRole.HOST) "HOST" else "CLIENT",
                    sub = voiceChatSummary.activeRoomName.ifBlank { "Room" },
                    valueColor = colors.accent,
                    modifier = Modifier.weight(1f)
                )
                MetricTile(
                    label = stringResource(R.string.stat_vc_devices),
                    value = voiceChatSummary.peerItems.size.toString(),
                    sub = "$livePeerCount live",
                    modifier = Modifier.weight(1f)
                )
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                MetricTile(
                    label = stringResource(R.string.stat_vc_speaker),
                    value = voiceChatSummary.activeSpeakerName.ifBlank { "Idle" },
                    sub = if (vcEffectiveMuted) "Mic Muted" else "Mic Open",
                    valueColor = if (vcEffectiveMuted) colors.statusWarning else colors.statusConnected,
                    modifier = Modifier.weight(1f)
                )
                StatusVcOutputTile(
                    isDeafened = voiceChatSummary.isDeafened,
                    vcElapsedSecondsFlow = vcElapsedSecondsFlow,
                    modifier = Modifier.weight(1f)
                )
            }
        } else {
            StatusPcLiveMetricsGrid(
                isRunning = isRunning,
                isPaused = isPaused,
                isPttMuted = isPttMuted,
                nominalKbps = nominalKbps,
                streamTelemetryFlow = streamTelemetryFlow
            )
        }
    }
}

@Composable
private fun StatusVcOutputTile(
    isDeafened: Boolean,
    vcElapsedSecondsFlow: StateFlow<Long>,
    modifier: Modifier = Modifier
) {
    val colors = PhoneMicTheme.colors
    val elapsedSeconds by vcElapsedSecondsFlow.collectAsStateWithLifecycle()
    MetricTile(
        label = stringResource(R.string.stat_vc_output),
        value = if (isDeafened) "Muted" else "Active",
        sub = formatElapsedHms(elapsedSeconds),
        valueColor = if (isDeafened) colors.statusError else colors.textPrimary,
        modifier = modifier
    )
}

@Composable
private fun StatusPcLiveMetricsGrid(
    isRunning: Boolean,
    isPaused: Boolean,
    isPttMuted: Boolean,
    nominalKbps: Int,
    streamTelemetryFlow: StateFlow<StreamTelemetry>
) {
    val colors = PhoneMicTheme.colors
    val telemetry by streamTelemetryFlow.collectAsStateWithLifecycle()
    val totalFrames = telemetry.packetsSent + telemetry.packetsDropped
    val packetLossPct = if (totalFrames > 0L) {
        (telemetry.packetsDropped.toFloat() / totalFrames.toFloat()) * 100f
    } else 0f
    val isActivelySending = isRunning && !isPaused && !isPttMuted

    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        val lossStr = if (isRunning || totalFrames > 0L) {
            String.format(Locale.US, "%.2f%%", packetLossPct)
        } else "0.00%"
        val lossColor = when {
            packetLossPct >= 3f -> colors.statusError
            packetLossPct >= 0.5f -> colors.statusWarning
            else -> colors.textPrimary
        }
        MetricTile(
            label = stringResource(R.string.stat_packet_loss),
            value = lossStr,
            sub = "${telemetry.packetsDropped} dropped",
            valueColor = lossColor,
            modifier = Modifier.weight(1f)
        )

        val rateStr = if (isActivelySending) {
            if (telemetry.packetRate > 0f) String.format(Locale.US, "%.1f", telemetry.packetRate) else "100.0"
        } else "0.0"
        MetricTile(
            label = stringResource(R.string.stat_stream_rate),
            value = rateStr,
            sub = "pkt/sec",
            modifier = Modifier.weight(1f)
        )
    }

    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        val mb = telemetry.bytesSent / (1024f * 1024f)
        val transferredVal = when {
            telemetry.bytesSent == 0L && !isRunning -> "0.00"
            else -> String.format(Locale.US, "%.2f", mb)
        }
        MetricTile(
            label = stringResource(R.string.stat_transferred),
            value = "$transferredVal MB",
            sub = String.format(Locale.US, "%,d pkts", telemetry.packetsSent),
            modifier = Modifier.weight(1f)
        )

        val bitrateVal = if (isActivelySending) {
            String.format(Locale.US, "%d", nominalKbps)
        } else "0"
        MetricTile(
            label = stringResource(R.string.stat_bitrate),
            value = bitrateVal,
            sub = "kbps",
            modifier = Modifier.weight(1f)
        )
    }
}

@Composable
private fun StatusAudioSection(
    gain: Float,
    voiceChatSummary: StatusVoiceChatSummary,
    sampleRateHz: Int,
    audioFormatLabel: String,
    channelLabel: String,
    payloadBytes: Int,
    wireProtocol: String,
    selectedMicName: String
) {
    val activeRate = if (voiceChatSummary.inRoom) 16000 else sampleRateHz
    val activeFormat = if (voiceChatSummary.inRoom) "PCM 16-bit" else audioFormatLabel
    val activeChannel = if (voiceChatSummary.inRoom) "Mono (1 ch)" else channelLabel
    val bufferLabel = remember(payloadBytes) { "10 ms ($payloadBytes B)" }
    val activeBufferLabel = if (voiceChatSummary.inRoom) "10 ms (320 B)" else bufferLabel
    val sampleRateLabel = remember(activeRate) { String.format(Locale.US, "%,d Hz", activeRate) }
    StatusSectionCard(
        title = stringResource(R.string.status_section_audio),
        icon = Icons.Default.GraphicEq,
        tag = "status_section_audio"
    ) {
        StatusSpecRow(label = "Sampling Rate", value = sampleRateLabel)
        StatusSpecRow(label = "Audio Format", value = activeFormat)
        StatusSpecRow(label = "Channels", value = activeChannel)
        StatusSpecRow(label = "Packet Buffer", value = activeBufferLabel)
        if (voiceChatSummary.inRoom) {
            val micStateText = when {
                voiceChatSummary.isMuted -> "Muted"
                voiceChatSummary.isPttEnabled && voiceChatSummary.isPttPressed -> "PTT Talking"
                voiceChatSummary.isPttEnabled -> "PTT Ready"
                else -> "Live"
            }
            StatusSpecRow(label = "Protocol", value = "UDP (PMVA + PMV*)")
            StatusSpecRow(label = "Mic State", value = micStateText)
            StatusSpecRow(
                label = "Speaker Output",
                value = if (voiceChatSummary.isDeafened) "Muted (Deafened)" else "Active"
            )
            StatusSpecRow(label = "Mic Gain", value = String.format(Locale.US, "%.1fx", gain))
        } else {
            StatusSpecRow(label = "Protocol", value = wireProtocol)
        }
        StatusSpecRow(label = "Input Device", value = selectedMicName)
    }
}

@Composable
private fun StatusDeviceSection(
    voiceChatSummary: StatusVoiceChatSummary,
    targetReceiverText: String,
    streamElapsedSecondsFlow: StateFlow<Long>,
    vcElapsedSecondsFlow: StateFlow<Long>
) {
    StatusSectionCard(
        title = stringResource(R.string.status_section_device),
        icon = Icons.Default.Smartphone,
        tag = "status_section_device"
    ) {
        StatusSpecRow(label = "Device Model", value = DeviceProfile.deviceDisplayName)
        if (voiceChatSummary.inRoom) {
            StatusSpecRow(
                label = "Room Endpoint",
                value = "${voiceChatSummary.activeHostIp}:${voiceChatSummary.activePort}"
            )
            StatusSpecRow(
                label = "Room Visibility",
                value = if (voiceChatSummary.activeRoomVisible) "Visible on LAN" else "Hidden Room"
            )
            StatusSpecRow(
                label = "Room Access",
                value = if (voiceChatSummary.activeHasPassword) "Password Locked" else "Open"
            )
            StatusElapsedSpecRow(
                label = "Room Timer",
                elapsedSecondsFlow = vcElapsedSecondsFlow
            )
            voiceChatSummary.peerItems.forEach { peer ->
                key(peer.peerId) {
                    val summary = buildString {
                        append(if (peer.isHost) "HOST" else if (peer.isSelf) "YOU" else "PEER")
                        append(" • ")
                        append(if (peer.effectivelyMuted) "MUTED" else "LIVE")
                        if (!peer.isSelf && !peer.effectivelyMuted && peer.localVolume < 0.99f) {
                            append(" • ${(peer.localVolume * 100f).roundToInt()}%")
                        }
                    }
                    StatusSpecRow(
                        label = peer.nickname,
                        value = summary
                    )
                }
            }
        } else {
            StatusSpecRow(label = "Platform OS", value = DeviceProfile.osDisplayName)
            StatusSpecRow(label = "Chipset / SoC", value = DeviceProfile.chipsetDisplayName)
            StatusSpecRow(label = "Target Receiver", value = targetReceiverText)
            StatusElapsedSpecRow(
                label = "Session Timer",
                elapsedSecondsFlow = streamElapsedSecondsFlow
            )
            StatusSpecRow(label = "Receiver Version", value = "v${BuildConfig.VERSION_NAME}")
        }
    }
}

@Composable
private fun StatusElapsedSpecRow(
    label: String,
    elapsedSecondsFlow: StateFlow<Long>
) {
    val elapsedSeconds by elapsedSecondsFlow.collectAsStateWithLifecycle()
    StatusSpecRow(label = label, value = formatElapsedHms(elapsedSeconds))
}

@Composable
private fun StatusSectionCard(
    title: String,
    icon: ImageVector,
    tag: String,
    content: @Composable () -> Unit
) {
    val colors = PhoneMicTheme.colors
    OutlinedCard(
        modifier = Modifier
            .fillMaxWidth()
            .testTag(tag),
        shape = RoundedCornerShape(14.dp),
        colors = CardDefaults.outlinedCardColors(containerColor = colors.cardSurface),
        border = BorderStroke(1.dp, colors.border)
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                Icon(
                    imageVector = icon,
                    contentDescription = null,
                    tint = colors.accent,
                    modifier = Modifier.size(16.dp)
                )
                Text(
                    text = title,
                    color = colors.accent,
                    fontSize = 11.sp,
                    fontWeight = FontWeight.Bold,
                    letterSpacing = 0.8.sp
                )
            }
            content()
        }
    }
}

@Composable
private fun MetricTile(
    label: String,
    value: String,
    sub: String,
    modifier: Modifier = Modifier,
    valueColor: Color = PhoneMicTheme.colors.textPrimary
) {
    val colors = PhoneMicTheme.colors
    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(10.dp),
        color = colors.nestedSurface,
        border = BorderStroke(1.dp, colors.border)
    ) {
        Column(
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 10.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(2.dp)
        ) {
            Text(
                text = label,
                color = colors.textMuted,
                fontSize = 9.5.sp,
                fontWeight = FontWeight.Bold,
                letterSpacing = 0.5.sp,
                maxLines = 1
            )
            Text(
                text = value,
                color = valueColor,
                fontSize = 16.sp,
                fontFamily = JetBrainsMonoFontFamily,
                fontWeight = FontWeight.Bold,
                maxLines = 1
            )
            Text(
                text = sub,
                color = colors.accent,
                fontSize = 10.sp,
                fontFamily = JetBrainsMonoFontFamily,
                maxLines = 1
            )
        }
    }
}

@Composable
private fun StatusSpecRow(label: String, value: String) {
    val colors = PhoneMicTheme.colors
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(8.dp),
        color = colors.nestedSurface
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 10.dp, vertical = 9.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Text(
                text = label,
                color = colors.textSecondary,
                fontSize = 12.sp,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f, fill = false)
            )
            Spacer(modifier = Modifier.width(8.dp))
            Text(
                text = value,
                color = colors.textPrimary,
                fontSize = 12.sp,
                fontFamily = JetBrainsMonoFontFamily,
                fontWeight = FontWeight.Medium,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
        }
    }
}
