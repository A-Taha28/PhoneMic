package com.example.ui.screens

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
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
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ExitToApp
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material.icons.automirrored.filled.Login
import androidx.compose.material.icons.automirrored.filled.VolumeOff
import androidx.compose.material.icons.automirrored.filled.VolumeUp
import androidx.compose.material.icons.filled.AddCircleOutline
import androidx.compose.material.icons.filled.Android
import androidx.compose.material.icons.filled.Computer
import androidx.compose.material.icons.filled.GraphicEq
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.LockOpen
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.MicOff
import androidx.compose.material.icons.filled.PersonRemove
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Terminal
import androidx.compose.material.icons.filled.Window
import androidx.compose.material.icons.outlined.Badge
import androidx.compose.material.icons.outlined.Devices
import androidx.compose.material.icons.outlined.Edit
import androidx.compose.material.icons.outlined.ExpandLess
import androidx.compose.material.icons.outlined.ExpandMore
import androidx.compose.material.icons.outlined.Lock
import androidx.compose.material.icons.outlined.LockOpen
import androidx.compose.material.icons.outlined.MeetingRoom
import androidx.compose.material.icons.outlined.Person
import androidx.compose.material.icons.outlined.Public
import androidx.compose.material.icons.outlined.Radar
import androidx.compose.material.icons.outlined.Visibility
import androidx.compose.material.icons.outlined.VisibilityOff
import androidx.compose.material.icons.outlined.WifiFind
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilledTonalIconButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedCard
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.example.R
import com.example.ui.components.VoiceChatNicknameDialog
import com.example.ui.components.VoiceChatPasswordPromptDialog
import com.example.ui.theme.JetBrainsMonoFontFamily
import com.example.ui.theme.PhoneMicTheme
import com.example.ui.voicechat.VoiceChatDiscoveredRoom
import com.example.ui.voicechat.VoiceChatLobbyMode
import com.example.ui.voicechat.VoiceChatPeer
import com.example.ui.voicechat.VoiceChatPlatform
import com.example.ui.voicechat.VoiceChatRole
import com.example.ui.voicechat.VoiceChatUiState
import kotlinx.coroutines.flow.StateFlow
import java.util.Locale
import kotlin.math.roundToInt

@Composable
fun VoiceChatScreen(
    uiState: VoiceChatUiState,
    vcElapsedSecondsFlow: StateFlow<Long>,
    onLobbyModeSelected: (VoiceChatLobbyMode) -> Unit,
    onNicknameSave: (String) -> Unit,
    onJoinRoomNameChange: (String) -> Unit,
    onJoinPasswordChange: (String) -> Unit,
    onMakeRoomNameChange: (String) -> Unit,
    onMakePasswordChange: (String) -> Unit,
    onMakeRoomVisibleChange: (Boolean) -> Unit,
    onToggleDirectHostFields: (Boolean) -> Unit,
    onHostIpChange: (String) -> Unit,
    onPortChange: (String) -> Unit,
    onScanRoomsClick: () -> Unit,
    onCreateRoomClick: () -> Unit,
    onJoinRoomClick: () -> Unit,
    onTapDiscoveredRoom: (VoiceChatDiscoveredRoom) -> Unit,
    onPromptPasswordChange: (String) -> Unit,
    onDismissPasswordPrompt: () -> Unit,
    onSubmitPasswordPrompt: () -> Unit,
    onActiveRoomVisibleChange: (Boolean) -> Unit,
    onToggleMute: () -> Unit,
    onToggleDeafen: () -> Unit,
    onLeaveRoomClick: () -> Unit,
    onTogglePeerMute: (Int) -> Unit,
    onPeerVolumeChange: (Int, Float) -> Unit,
    onKickPeer: (Int) -> Unit,
    modifier: Modifier = Modifier
) {
    val colors = PhoneMicTheme.colors
    var showNicknameDialog by remember { mutableStateOf(false) }

    BoxWithConstraints(
        modifier = modifier
            .fillMaxSize()
            .testTag("voice_chat_screen")
    ) {
        val isHorizontal = maxWidth > maxHeight && maxWidth >= 560.dp

        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(horizontal = 16.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            // Sticky Header Row (Lobby only — when inRoom, Section 1 sits compactly at the top)
            if (!uiState.inRoom) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .testTag("vc_header_bar"),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            text = stringResource(R.string.voice_chat_title),
                            color = colors.textPrimary,
                            fontSize = 20.sp,
                            fontWeight = FontWeight.Bold
                        )
                        Text(
                            text = stringResource(R.string.voice_chat_subtitle),
                            color = colors.textMuted,
                            fontSize = 11.sp
                        )
                    }

                    FilledTonalButton(
                        onClick = { showNicknameDialog = true },
                        shape = RoundedCornerShape(10.dp),
                        colors = ButtonDefaults.filledTonalButtonColors(
                            containerColor = colors.cardSurface,
                            contentColor = colors.textPrimary
                        ),
                        border = BorderStroke(1.dp, colors.border),
                        modifier = Modifier
                            .heightIn(min = 48.dp)
                            .testTag("vc_nickname_chip")
                    ) {
                        Icon(
                            imageVector = Icons.Outlined.Badge,
                            contentDescription = null,
                            tint = colors.accent,
                            modifier = Modifier.size(16.dp)
                        )
                        Spacer(modifier = Modifier.width(6.dp))
                        Text(
                            text = uiState.nickname.ifBlank { uiState.deviceModel },
                            fontSize = 12.sp,
                            fontWeight = FontWeight.SemiBold,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis
                        )
                        Spacer(modifier = Modifier.width(4.dp))
                        Icon(
                            imageVector = Icons.Outlined.Edit,
                            contentDescription = stringResource(R.string.vc_edit_nickname_cd),
                            tint = colors.textMuted,
                            modifier = Modifier.size(14.dp)
                        )
                    }
                }
            }

            if (uiState.inRoom) {
                ActiveVoiceChatRoomContent(
                    uiState = uiState,
                    vcElapsedSecondsFlow = vcElapsedSecondsFlow,
                    isHorizontal = isHorizontal,
                    onEditNicknameClick = { showNicknameDialog = true },
                    onActiveRoomVisibleChange = onActiveRoomVisibleChange,
                    onToggleMute = onToggleMute,
                    onToggleDeafen = onToggleDeafen,
                    onLeaveRoomClick = onLeaveRoomClick,
                    onTogglePeerMute = onTogglePeerMute,
                    onPeerVolumeChange = onPeerVolumeChange,
                    onKickPeer = onKickPeer,
                    modifier = Modifier
                        .fillMaxWidth()
                        .weight(1f)
                )
            } else {
                VoiceChatLobbyContent(
                    uiState = uiState,
                    isHorizontal = isHorizontal,
                    onLobbyModeSelected = onLobbyModeSelected,
                    onJoinRoomNameChange = onJoinRoomNameChange,
                    onJoinPasswordChange = onJoinPasswordChange,
                    onMakeRoomNameChange = onMakeRoomNameChange,
                    onMakePasswordChange = onMakePasswordChange,
                    onMakeRoomVisibleChange = onMakeRoomVisibleChange,
                    onToggleDirectHostFields = onToggleDirectHostFields,
                    onHostIpChange = onHostIpChange,
                    onPortChange = onPortChange,
                    onScanRoomsClick = onScanRoomsClick,
                    onCreateRoomClick = onCreateRoomClick,
                    onJoinRoomClick = onJoinRoomClick,
                    onTapDiscoveredRoom = onTapDiscoveredRoom,
                    modifier = Modifier
                        .fillMaxWidth()
                        .weight(1f)
                )
            }
        }
    }

    val pendingRoom = uiState.pendingJoinRoom
    if (pendingRoom != null) {
        VoiceChatPasswordPromptDialog(
            room = pendingRoom,
            password = uiState.promptPassword,
            errorMessage = uiState.promptPasswordError,
            isConnecting = uiState.isConnecting,
            onPasswordChange = onPromptPasswordChange,
            onDismiss = onDismissPasswordPrompt,
            onConfirmJoin = onSubmitPasswordPrompt
        )
    }

    if (showNicknameDialog) {
        VoiceChatNicknameDialog(
            currentNickname = uiState.nickname,
            deviceModel = uiState.deviceModel,
            onDismiss = { showNicknameDialog = false },
            onSaveNickname = { newNick ->
                onNicknameSave(newNick)
                showNicknameDialog = false
            }
        )
    }
}

@Composable
private fun VoiceChatLobbyContent(
    uiState: VoiceChatUiState,
    isHorizontal: Boolean,
    onLobbyModeSelected: (VoiceChatLobbyMode) -> Unit,
    onJoinRoomNameChange: (String) -> Unit,
    onJoinPasswordChange: (String) -> Unit,
    onMakeRoomNameChange: (String) -> Unit,
    onMakePasswordChange: (String) -> Unit,
    onMakeRoomVisibleChange: (Boolean) -> Unit,
    onToggleDirectHostFields: (Boolean) -> Unit,
    onHostIpChange: (String) -> Unit,
    onPortChange: (String) -> Unit,
    onScanRoomsClick: () -> Unit,
    onCreateRoomClick: () -> Unit,
    onJoinRoomClick: () -> Unit,
    onTapDiscoveredRoom: (VoiceChatDiscoveredRoom) -> Unit,
    modifier: Modifier = Modifier
) {
    if (isHorizontal) {
        Row(
            modifier = modifier.testTag("vc_lobby_horizontal"),
            horizontalArrangement = Arrangement.spacedBy(12.dp),
            verticalAlignment = Alignment.Top
        ) {
            Column(
                modifier = Modifier
                    .weight(1f)
                    .verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                RoomSetupCard(
                    uiState = uiState,
                    onLobbyModeSelected = onLobbyModeSelected,
                    onJoinRoomNameChange = onJoinRoomNameChange,
                    onJoinPasswordChange = onJoinPasswordChange,
                    onMakeRoomNameChange = onMakeRoomNameChange,
                    onMakePasswordChange = onMakePasswordChange,
                    onMakeRoomVisibleChange = onMakeRoomVisibleChange,
                    onToggleDirectHostFields = onToggleDirectHostFields,
                    onHostIpChange = onHostIpChange,
                    onPortChange = onPortChange,
                    onCreateRoomClick = onCreateRoomClick,
                    onJoinRoomClick = onJoinRoomClick
                )
            }

            Column(
                modifier = Modifier
                    .weight(1f)
                    .verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                NearbyRoomsCard(
                    uiState = uiState,
                    onScanRoomsClick = onScanRoomsClick,
                    onTapDiscoveredRoom = onTapDiscoveredRoom
                )
            }
        }
    } else {
        Column(
            modifier = modifier
                .verticalScroll(rememberScrollState())
                .testTag("vc_lobby_portrait"),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            RoomSetupCard(
                uiState = uiState,
                onLobbyModeSelected = onLobbyModeSelected,
                onJoinRoomNameChange = onJoinRoomNameChange,
                onJoinPasswordChange = onJoinPasswordChange,
                onMakeRoomNameChange = onMakeRoomNameChange,
                onMakePasswordChange = onMakePasswordChange,
                onMakeRoomVisibleChange = onMakeRoomVisibleChange,
                onToggleDirectHostFields = onToggleDirectHostFields,
                onHostIpChange = onHostIpChange,
                onPortChange = onPortChange,
                onCreateRoomClick = onCreateRoomClick,
                onJoinRoomClick = onJoinRoomClick
            )

            NearbyRoomsCard(
                uiState = uiState,
                onScanRoomsClick = onScanRoomsClick,
                onTapDiscoveredRoom = onTapDiscoveredRoom
            )

            Spacer(modifier = Modifier.height(6.dp))
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun RoomSetupCard(
    uiState: VoiceChatUiState,
    onLobbyModeSelected: (VoiceChatLobbyMode) -> Unit,
    onJoinRoomNameChange: (String) -> Unit,
    onJoinPasswordChange: (String) -> Unit,
    onMakeRoomNameChange: (String) -> Unit,
    onMakePasswordChange: (String) -> Unit,
    onMakeRoomVisibleChange: (Boolean) -> Unit,
    onToggleDirectHostFields: (Boolean) -> Unit,
    onHostIpChange: (String) -> Unit,
    onPortChange: (String) -> Unit,
    onCreateRoomClick: () -> Unit,
    onJoinRoomClick: () -> Unit
) {
    val colors = PhoneMicTheme.colors
    val segmentedColors = SegmentedButtonDefaults.colors(
        activeContainerColor = colors.accent,
        activeContentColor = colors.onAccent,
        activeBorderColor = colors.accent,
        inactiveContainerColor = colors.nestedSurface,
        inactiveContentColor = colors.textPrimary,
        inactiveBorderColor = colors.border
    )
    var showJoinPassword by remember { mutableStateOf(false) }
    var showMakePassword by remember { mutableStateOf(false) }

    val fieldColors = OutlinedTextFieldDefaults.colors(
        focusedBorderColor = colors.accent,
        unfocusedBorderColor = colors.border,
        focusedLabelColor = colors.accent,
        unfocusedLabelColor = colors.textSecondary,
        focusedTextColor = colors.textPrimary,
        unfocusedTextColor = colors.textPrimary
    )

    OutlinedCard(
        modifier = Modifier
            .fillMaxWidth()
            .testTag("vc_setup_card"),
        shape = RoundedCornerShape(14.dp),
        colors = CardDefaults.outlinedCardColors(containerColor = colors.cardSurface),
        border = BorderStroke(1.dp, colors.border)
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            SingleChoiceSegmentedButtonRow(
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(min = 48.dp)
            ) {
                SegmentedButton(
                    selected = uiState.lobbyMode == VoiceChatLobbyMode.JOIN,
                    onClick = { onLobbyModeSelected(VoiceChatLobbyMode.JOIN) },
                    shape = SegmentedButtonDefaults.itemShape(index = 0, count = 2),
                    colors = segmentedColors,
                    icon = {
                        Icon(
                            imageVector = Icons.AutoMirrored.Filled.Login,
                            contentDescription = null,
                            modifier = Modifier.size(16.dp)
                        )
                    },
                    modifier = Modifier.testTag("vc_mode_join")
                ) {
                    Text(
                        text = stringResource(R.string.vc_tab_join_room),
                        fontSize = 13.sp,
                        fontWeight = FontWeight.SemiBold,
                        maxLines = 1
                    )
                }

                SegmentedButton(
                    selected = uiState.lobbyMode == VoiceChatLobbyMode.MAKE,
                    onClick = { onLobbyModeSelected(VoiceChatLobbyMode.MAKE) },
                    shape = SegmentedButtonDefaults.itemShape(index = 1, count = 2),
                    colors = segmentedColors,
                    icon = {
                        Icon(
                            imageVector = Icons.Filled.AddCircleOutline,
                            contentDescription = null,
                            modifier = Modifier.size(16.dp)
                        )
                    },
                    modifier = Modifier.testTag("vc_mode_make")
                ) {
                    Text(
                        text = stringResource(R.string.vc_tab_make_room),
                        fontSize = 13.sp,
                        fontWeight = FontWeight.SemiBold,
                        maxLines = 1
                    )
                }
            }

            if (uiState.lobbyMode == VoiceChatLobbyMode.JOIN) {
                OutlinedTextField(
                    value = uiState.joinRoomName,
                    onValueChange = onJoinRoomNameChange,
                    singleLine = true,
                    enabled = !uiState.isConnecting,
                    label = { Text(stringResource(R.string.vc_room_name_label)) },
                    placeholder = { Text(stringResource(R.string.vc_join_room_name_hint)) },
                    leadingIcon = {
                        Icon(imageVector = Icons.Outlined.MeetingRoom, contentDescription = null)
                    },
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Next),
                    colors = fieldColors,
                    shape = RoundedCornerShape(10.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .testTag("vc_join_room_name_input")
                )

                OutlinedTextField(
                    value = uiState.joinPassword,
                    onValueChange = onJoinPasswordChange,
                    singleLine = true,
                    enabled = !uiState.isConnecting,
                    label = { Text(stringResource(R.string.vc_room_password_optional_label)) },
                    placeholder = { Text(stringResource(R.string.vc_join_password_hint)) },
                    leadingIcon = {
                        Icon(imageVector = Icons.Outlined.Lock, contentDescription = null)
                    },
                    trailingIcon = {
                        IconButton(
                            onClick = { showJoinPassword = !showJoinPassword },
                            modifier = Modifier.size(48.dp)
                        ) {
                            Icon(
                                imageVector = if (showJoinPassword) Icons.Outlined.VisibilityOff else Icons.Outlined.Visibility,
                                contentDescription = stringResource(R.string.vc_toggle_password_visibility_cd)
                            )
                        }
                    },
                    visualTransformation = if (showJoinPassword) VisualTransformation.None else PasswordVisualTransformation(),
                    keyboardOptions = KeyboardOptions(
                        keyboardType = KeyboardType.Password,
                        imeAction = ImeAction.Done
                    ),
                    keyboardActions = KeyboardActions(onDone = { onJoinRoomClick() }),
                    colors = fieldColors,
                    shape = RoundedCornerShape(10.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .testTag("vc_join_password_input")
                )

                TextButton(
                    onClick = { onToggleDirectHostFields(!uiState.showDirectHostFields) },
                    modifier = Modifier
                        .heightIn(min = 48.dp)
                        .testTag("vc_toggle_direct_host_button")
                ) {
                    Icon(
                        imageVector = if (uiState.showDirectHostFields) Icons.Outlined.ExpandLess else Icons.Outlined.ExpandMore,
                        contentDescription = null,
                        modifier = Modifier.size(18.dp)
                    )
                    Spacer(modifier = Modifier.width(6.dp))
                    Text(
                        text = stringResource(R.string.vc_direct_host_toggle, uiState.portInput.ifBlank { "5002" }),
                        fontSize = 12.sp,
                        fontWeight = FontWeight.Medium
                    )
                }

                AnimatedVisibility(visible = uiState.showDirectHostFields) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        OutlinedTextField(
                            value = uiState.hostIpInput,
                            onValueChange = onHostIpChange,
                            singleLine = true,
                            label = { Text(stringResource(R.string.vc_host_ip_label)) },
                            placeholder = { Text("Auto LAN") },
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Ascii),
                            colors = fieldColors,
                            shape = RoundedCornerShape(10.dp),
                            modifier = Modifier
                                .weight(1.5f)
                                .testTag("vc_host_ip_input")
                        )
                        OutlinedTextField(
                            value = uiState.portInput,
                            onValueChange = onPortChange,
                            singleLine = true,
                            label = { Text(stringResource(R.string.vc_port_label)) },
                            placeholder = { Text("5002") },
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                            colors = fieldColors,
                            shape = RoundedCornerShape(10.dp),
                            modifier = Modifier
                                .weight(1f)
                                .testTag("vc_port_input")
                        )
                    }
                }

                if (uiState.lobbyError != null) {
                    ErrorNoticeStrip(
                        message = uiState.lobbyError,
                        modifier = Modifier.testTag("vc_lobby_error")
                    )
                }

                Button(
                    onClick = onJoinRoomClick,
                    enabled = !uiState.isConnecting,
                    shape = RoundedCornerShape(10.dp),
                    colors = ButtonDefaults.buttonColors(
                        containerColor = colors.accent,
                        contentColor = colors.onAccent
                    ),
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(min = 48.dp)
                        .testTag("vc_join_submit_button")
                ) {
                    if (uiState.isConnecting) {
                        CircularProgressIndicator(
                            modifier = Modifier.size(18.dp),
                            strokeWidth = 2.dp,
                            color = colors.onAccent
                        )
                        Spacer(modifier = Modifier.width(8.dp))
                        Text(stringResource(R.string.vc_joining_btn), fontWeight = FontWeight.Bold)
                    } else {
                        Icon(
                            imageVector = Icons.AutoMirrored.Filled.Login,
                            contentDescription = null,
                            modifier = Modifier.size(18.dp)
                        )
                        Spacer(modifier = Modifier.width(8.dp))
                        Text(stringResource(R.string.vc_join_room_btn), fontWeight = FontWeight.Bold)
                    }
                }
            } else {
                OutlinedTextField(
                    value = uiState.makeRoomName,
                    onValueChange = onMakeRoomNameChange,
                    singleLine = true,
                    enabled = !uiState.isConnecting,
                    label = { Text(stringResource(R.string.vc_room_name_label)) },
                    placeholder = { Text(stringResource(R.string.vc_make_room_name_hint)) },
                    leadingIcon = {
                        Icon(imageVector = Icons.Outlined.MeetingRoom, contentDescription = null)
                    },
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Next),
                    colors = fieldColors,
                    shape = RoundedCornerShape(10.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .testTag("vc_make_room_name_input")
                )

                OutlinedTextField(
                    value = uiState.makePassword,
                    onValueChange = onMakePasswordChange,
                    singleLine = true,
                    enabled = !uiState.isConnecting,
                    label = { Text(stringResource(R.string.vc_room_password_optional_label)) },
                    placeholder = { Text(stringResource(R.string.vc_make_password_hint)) },
                    leadingIcon = {
                        Icon(
                            imageVector = if (uiState.makePassword.isEmpty()) Icons.Outlined.LockOpen else Icons.Outlined.Lock,
                            contentDescription = null
                        )
                    },
                    trailingIcon = {
                        IconButton(
                            onClick = { showMakePassword = !showMakePassword },
                            modifier = Modifier.size(48.dp)
                        ) {
                            Icon(
                                imageVector = if (showMakePassword) Icons.Outlined.VisibilityOff else Icons.Outlined.Visibility,
                                contentDescription = stringResource(R.string.vc_toggle_password_visibility_cd)
                            )
                        }
                    },
                    visualTransformation = if (showMakePassword) VisualTransformation.None else PasswordVisualTransformation(),
                    keyboardOptions = KeyboardOptions(
                        keyboardType = KeyboardType.Password,
                        imeAction = ImeAction.Done
                    ),
                    keyboardActions = KeyboardActions(onDone = { onCreateRoomClick() }),
                    colors = fieldColors,
                    shape = RoundedCornerShape(10.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .testTag("vc_make_password_input")
                )

                Surface(
                    onClick = { onMakeRoomVisibleChange(!uiState.makeRoomVisible) },
                    shape = RoundedCornerShape(10.dp),
                    color = colors.nestedSurface,
                    border = BorderStroke(
                        1.dp,
                        if (uiState.makeRoomVisible) colors.accent.copy(alpha = 0.45f) else colors.border
                    ),
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(min = 56.dp)
                        .testTag("vc_visibility_row")
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 12.dp, vertical = 10.dp),
                        horizontalArrangement = Arrangement.spacedBy(12.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Icon(
                            imageVector = if (uiState.makeRoomVisible) Icons.Outlined.Public else Icons.Outlined.VisibilityOff,
                            contentDescription = null,
                            tint = if (uiState.makeRoomVisible) colors.accent else colors.textMuted,
                            modifier = Modifier.size(20.dp)
                        )
                        Column(
                            modifier = Modifier.weight(1f),
                            verticalArrangement = Arrangement.spacedBy(2.dp)
                        ) {
                            Text(
                                text = stringResource(R.string.vc_visible_toggle_title),
                                color = colors.textPrimary,
                                fontSize = 13.5.sp,
                                fontWeight = FontWeight.SemiBold
                            )
                            Text(
                                text = if (uiState.makeRoomVisible) {
                                    stringResource(R.string.vc_visible_toggle_desc_on)
                                } else {
                                    stringResource(R.string.vc_visible_toggle_desc_off)
                                },
                                color = colors.textSecondary,
                                fontSize = 11.5.sp,
                                lineHeight = 15.sp
                            )
                        }
                        Switch(
                            checked = uiState.makeRoomVisible,
                            onCheckedChange = onMakeRoomVisibleChange,
                            colors = SwitchDefaults.colors(
                                checkedThumbColor = colors.onAccent,
                                checkedTrackColor = colors.accent
                            ),
                            modifier = Modifier.testTag("vc_visibility_switch")
                        )
                    }
                }

                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp)
                ) {
                    RoomAttributeBadge(
                        icon = if (uiState.makeRoomVisible) Icons.Outlined.Public else Icons.Outlined.VisibilityOff,
                        label = if (uiState.makeRoomVisible) "Visible on LAN" else "Hidden Room",
                        tint = if (uiState.makeRoomVisible) colors.accent else colors.textSecondary
                    )
                    RoomAttributeBadge(
                        icon = if (uiState.makePassword.isEmpty()) Icons.Filled.LockOpen else Icons.Filled.Lock,
                        label = if (uiState.makePassword.isEmpty()) "Tap-to-Join Open" else "Password Required",
                        tint = if (uiState.makePassword.isEmpty()) colors.statusConnected else colors.statusWarning
                    )
                }

                if (uiState.lobbyError != null) {
                    ErrorNoticeStrip(
                        message = uiState.lobbyError,
                        modifier = Modifier.testTag("vc_lobby_error")
                    )
                }

                Button(
                    onClick = onCreateRoomClick,
                    enabled = !uiState.isConnecting,
                    shape = RoundedCornerShape(10.dp),
                    colors = ButtonDefaults.buttonColors(
                        containerColor = colors.accent,
                        contentColor = colors.onAccent
                    ),
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(min = 48.dp)
                        .testTag("vc_create_room_button")
                ) {
                    Icon(
                        imageVector = Icons.Filled.AddCircleOutline,
                        contentDescription = null,
                        modifier = Modifier.size(18.dp)
                    )
                    Spacer(modifier = Modifier.width(8.dp))
                    Text(stringResource(R.string.vc_create_room_btn), fontWeight = FontWeight.Bold)
                }
            }
        }
    }
}

@Composable
private fun NearbyRoomsCard(
    uiState: VoiceChatUiState,
    onScanRoomsClick: () -> Unit,
    onTapDiscoveredRoom: (VoiceChatDiscoveredRoom) -> Unit
) {
    val colors = PhoneMicTheme.colors

    OutlinedCard(
        modifier = Modifier
            .fillMaxWidth()
            .testTag("vc_nearby_rooms_card"),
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
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Row(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Icon(
                        imageVector = Icons.Outlined.Radar,
                        contentDescription = null,
                        tint = colors.accent,
                        modifier = Modifier.size(18.dp)
                    )
                    Text(
                        text = stringResource(R.string.vc_nearby_rooms_title),
                        color = colors.textSecondary,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.Bold,
                        letterSpacing = 0.7.sp
                    )
                    if (uiState.nearbyRooms.isNotEmpty()) {
                        Surface(
                            shape = CircleShape,
                            color = colors.accentSoftBg
                        ) {
                            Text(
                                text = uiState.nearbyRooms.size.toString(),
                                color = colors.accent,
                                fontSize = 10.5.sp,
                                fontWeight = FontWeight.Bold,
                                fontFamily = JetBrainsMonoFontFamily,
                                modifier = Modifier.padding(horizontal = 7.dp, vertical = 2.dp)
                            )
                        }
                    }
                }

                FilledTonalButton(
                    onClick = onScanRoomsClick,
                    enabled = !uiState.isScanningRooms && !uiState.isConnecting,
                    shape = RoundedCornerShape(9.dp),
                    colors = ButtonDefaults.filledTonalButtonColors(
                        containerColor = colors.accentSoftBg,
                        contentColor = colors.accent
                    ),
                    modifier = Modifier
                        .heightIn(min = 48.dp)
                        .testTag("vc_scan_rooms_button")
                ) {
                    if (uiState.isScanningRooms) {
                        CircularProgressIndicator(
                            modifier = Modifier.size(15.dp),
                            strokeWidth = 2.dp,
                            color = colors.accent
                        )
                        Spacer(modifier = Modifier.width(6.dp))
                        Text(stringResource(R.string.vc_scanning_btn), fontSize = 12.sp, fontWeight = FontWeight.Bold)
                    } else {
                        Icon(
                            imageVector = Icons.Filled.Refresh,
                            contentDescription = null,
                            modifier = Modifier.size(16.dp)
                        )
                        Spacer(modifier = Modifier.width(5.dp))
                        Text(stringResource(R.string.vc_scan_btn), fontSize = 12.sp, fontWeight = FontWeight.Bold)
                    }
                }
            }

            if (uiState.scanStatusMessage != null) {
                Text(
                    text = uiState.scanStatusMessage,
                    color = colors.textMuted,
                    fontSize = 11.5.sp,
                    modifier = Modifier.testTag("vc_scan_status")
                )
            }

            if (uiState.nearbyRooms.isEmpty()) {
                Surface(
                    shape = RoundedCornerShape(10.dp),
                    color = colors.nestedSurface,
                    modifier = Modifier
                        .fillMaxWidth()
                        .testTag("vc_nearby_empty_state")
                ) {
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 16.dp, vertical = 20.dp),
                        horizontalAlignment = Alignment.CenterHorizontally,
                        verticalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        Icon(
                            imageVector = Icons.Outlined.WifiFind,
                            contentDescription = null,
                            tint = colors.textMuted,
                            modifier = Modifier.size(28.dp)
                        )
                        Text(
                            text = stringResource(R.string.vc_no_rooms_title),
                            color = colors.textPrimary,
                            fontSize = 13.5.sp,
                            fontWeight = FontWeight.SemiBold,
                            textAlign = TextAlign.Center
                        )
                        Text(
                            text = stringResource(R.string.vc_no_rooms_desc),
                            color = colors.textSecondary,
                            fontSize = 11.5.sp,
                            lineHeight = 16.sp,
                            textAlign = TextAlign.Center
                        )
                    }
                }
            } else {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    uiState.nearbyRooms.forEach { room ->
                        key(room.hostIp, room.port, room.roomId) {
                            DiscoveredRoomRow(
                                room = room,
                                enabled = !uiState.isConnecting,
                                onClick = { onTapDiscoveredRoom(room) }
                            )
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun DiscoveredRoomRow(
    room: VoiceChatDiscoveredRoom,
    enabled: Boolean,
    onClick: () -> Unit
) {
    val colors = PhoneMicTheme.colors
    val statusAccent = if (room.hasPassword) colors.statusWarning else colors.statusConnected

    Surface(
        onClick = onClick,
        enabled = enabled,
        shape = RoundedCornerShape(12.dp),
        color = colors.nestedSurface,
        border = BorderStroke(1.dp, colors.border),
        modifier = Modifier
            .fillMaxWidth()
            .heightIn(min = 60.dp)
            .testTag("vc_room_item_${room.roomId}")
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 12.dp, vertical = 10.dp),
            horizontalArrangement = Arrangement.spacedBy(10.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Surface(
                shape = CircleShape,
                color = statusAccent.copy(alpha = 0.14f),
                modifier = Modifier.size(38.dp)
            ) {
                Box(contentAlignment = Alignment.Center) {
                    Icon(
                        imageVector = if (room.hasPassword) Icons.Filled.Lock else Icons.Filled.LockOpen,
                        contentDescription = if (room.hasPassword) "Password protected" else "Open room",
                        tint = statusAccent,
                        modifier = Modifier.size(18.dp)
                    )
                }
            }

            Column(
                modifier = Modifier.weight(1f),
                verticalArrangement = Arrangement.spacedBy(2.dp)
            ) {
                val resolvedHostPlatform = if (room.hostPlatform == VoiceChatPlatform.UNKNOWN && room.hostDevice.isNotBlank()) {
                    VoiceChatPlatform.fromWire(null, room.hostDevice)
                } else {
                    room.hostPlatform
                }
                Row(
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = room.roomName,
                        color = colors.textPrimary,
                        fontSize = 14.sp,
                        fontWeight = FontWeight.Bold,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f, fill = false)
                    )
                    PlatformIconBadge(
                        platform = resolvedHostPlatform,
                        testTag = "vc_room_host_platform_${room.roomId}"
                    )
                    if (room.rttMs > 0) {
                        Text(
                            text = "${room.rttMs}ms",
                            color = colors.textMuted,
                            fontSize = 10.sp,
                            fontFamily = JetBrainsMonoFontFamily
                        )
                    }
                }

                Text(
                    text = buildString {
                        append(room.hostName)
                        if (room.hostDevice.isNotBlank()) {
                            append(" • ${room.hostDevice}")
                        }
                        append(" • ${room.peerCount} online")
                    },
                    color = colors.textSecondary,
                    fontSize = 11.5.sp,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )

                Text(
                    text = "${room.hostIp}:${room.port}",
                    color = colors.textMuted,
                    fontSize = 10.5.sp,
                    fontFamily = JetBrainsMonoFontFamily
                )
            }

            Surface(
                shape = RoundedCornerShape(8.dp),
                color = colors.accentSoftBg
            ) {
                Row(
                    modifier = Modifier.padding(horizontal = 8.dp, vertical = 6.dp),
                    horizontalArrangement = Arrangement.spacedBy(4.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = if (room.hasPassword) "Unlock" else "Join",
                        color = colors.accent,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.Bold
                    )
                    Icon(
                        imageVector = Icons.AutoMirrored.Filled.KeyboardArrowRight,
                        contentDescription = null,
                        tint = colors.accent,
                        modifier = Modifier.size(15.dp)
                    )
                }
            }
        }
    }
}

@Composable
private fun ActiveVoiceChatRoomContent(
    uiState: VoiceChatUiState,
    vcElapsedSecondsFlow: StateFlow<Long>,
    isHorizontal: Boolean,
    onEditNicknameClick: () -> Unit,
    onActiveRoomVisibleChange: (Boolean) -> Unit,
    onToggleMute: () -> Unit,
    onToggleDeafen: () -> Unit,
    onLeaveRoomClick: () -> Unit,
    onTogglePeerMute: (Int) -> Unit,
    onPeerVolumeChange: (Int, Float) -> Unit,
    onKickPeer: (Int) -> Unit,
    modifier: Modifier = Modifier
) {
    val colors = PhoneMicTheme.colors
    val isHost = uiState.role == VoiceChatRole.HOST
    val effectiveMicMuted = uiState.isMuted || (uiState.isPttEnabled && !uiState.isPttPressed)
    val displayNick = uiState.nickname.ifBlank { uiState.deviceModel }

    Column(
        modifier = modifier
            .verticalScroll(rememberScrollState())
            .testTag("vc_active_room_screen"),
        verticalArrangement = Arrangement.spacedBy(10.dp)
    ) {
        // =====================================================================
        // SECTION 1 (COMPACT TOP BAR): Room + Device Name + Timer + Visibility
        // =====================================================================
        OutlinedCard(
            modifier = Modifier
                .fillMaxWidth()
                .testTag("vc_active_room_card"),
            shape = RoundedCornerShape(14.dp),
            colors = CardDefaults.outlinedCardColors(containerColor = colors.cardSurface),
            border = BorderStroke(1.dp, colors.border)
        ) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 12.dp, vertical = 8.dp),
                verticalArrangement = Arrangement.spacedBy(4.dp)
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Row(
                        modifier = Modifier.weight(1f),
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Box(
                            modifier = Modifier
                                .size(8.dp)
                                .background(colors.statusConnected, CircleShape)
                        )
                        Text(
                            text = uiState.activeRoomName,
                            color = colors.textPrimary,
                            fontSize = 14.5.sp,
                            fontWeight = FontWeight.Bold,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                            modifier = Modifier
                                .weight(1f, fill = false)
                                .testTag("vc_active_room_name")
                        )
                        SmallTagBadge(
                            label = if (isHost) "HOST" else "CLIENT",
                            color = if (isHost) colors.accent else colors.statusConnected
                        )
                        if (uiState.activeHasPassword) {
                            Icon(
                                imageVector = Icons.Filled.Lock,
                                contentDescription = "Password protected",
                                tint = colors.statusWarning,
                                modifier = Modifier.size(13.dp)
                            )
                        }
                    }

                    Row(
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Surface(
                            onClick = onEditNicknameClick,
                            shape = RoundedCornerShape(8.dp),
                            color = colors.nestedSurface,
                            border = BorderStroke(1.dp, colors.border),
                            modifier = Modifier
                                .widthIn(max = 128.dp)
                                .testTag("vc_nickname_chip")
                        ) {
                            Row(
                                modifier = Modifier.padding(horizontal = 7.dp, vertical = 4.dp),
                                horizontalArrangement = Arrangement.spacedBy(4.dp),
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                Icon(
                                    imageVector = Icons.Outlined.Badge,
                                    contentDescription = stringResource(R.string.vc_edit_nickname_cd),
                                    tint = colors.accent,
                                    modifier = Modifier.size(13.dp)
                                )
                                Text(
                                    text = displayNick,
                                    color = colors.textPrimary,
                                    fontSize = 11.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis
                                )
                            }
                        }
                        VoiceChatRoomTimerText(vcElapsedSecondsFlow = vcElapsedSecondsFlow)
                    }
                }

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "${uiState.activeHostIp}:${uiState.activePort} • ${uiState.peers.size} online",
                        color = colors.textSecondary,
                        fontSize = 11.sp,
                        fontFamily = JetBrainsMonoFontFamily,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f)
                    )

                    Spacer(modifier = Modifier.width(8.dp))

                    if (isHost) {
                        Row(
                            horizontalArrangement = Arrangement.spacedBy(6.dp),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Icon(
                                imageVector = if (uiState.activeRoomVisible) Icons.Outlined.Public else Icons.Outlined.VisibilityOff,
                                contentDescription = null,
                                tint = if (uiState.activeRoomVisible) colors.accent else colors.textMuted,
                                modifier = Modifier.size(15.dp)
                            )
                            Text(
                                text = stringResource(R.string.vc_visible_short),
                                color = colors.textSecondary,
                                fontSize = 11.5.sp,
                                fontWeight = FontWeight.SemiBold,
                                maxLines = 1
                            )
                            Switch(
                                checked = uiState.activeRoomVisible,
                                onCheckedChange = onActiveRoomVisibleChange,
                                colors = SwitchDefaults.colors(
                                    checkedThumbColor = colors.onAccent,
                                    checkedTrackColor = colors.accent
                                ),
                                modifier = Modifier.testTag("vc_active_visibility_switch")
                            )
                        }
                    } else {
                        RoomAttributeBadge(
                            icon = if (uiState.activeRoomVisible) Icons.Outlined.Public else Icons.Outlined.VisibilityOff,
                            label = if (uiState.activeRoomVisible) "Visible" else "Hidden",
                            tint = if (uiState.activeRoomVisible) colors.accent else colors.textSecondary
                        )
                    }
                }
            }
        }

        // =====================================================================
        // SECTION 2 (MIDDLE): Mic Mute + Speaker Mute + Close / Exit Button
        // =====================================================================
        val controlsCard: @Composable (Modifier) -> Unit = { cardMod ->
            OutlinedCard(
                modifier = cardMod.testTag("vc_controls_card"),
                shape = RoundedCornerShape(14.dp),
                colors = CardDefaults.outlinedCardColors(containerColor = colors.cardSurface),
                border = BorderStroke(1.dp, colors.border)
            ) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(12.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    Text(
                        text = stringResource(R.string.vc_audio_controls_title),
                        color = colors.textSecondary,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.Bold,
                        letterSpacing = 0.7.sp
                    )

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        FilledTonalButton(
                            onClick = onToggleMute,
                            shape = RoundedCornerShape(10.dp),
                            colors = ButtonDefaults.filledTonalButtonColors(
                                containerColor = if (effectiveMicMuted) colors.statusWarning.copy(alpha = 0.18f) else colors.accentSoftBg,
                                contentColor = if (effectiveMicMuted) colors.statusWarning else colors.accent
                            ),
                            modifier = Modifier
                                .weight(1f)
                                .heightIn(min = 48.dp)
                                .testTag("vc_mute_button")
                        ) {
                            Icon(
                                imageVector = if (effectiveMicMuted) Icons.Filled.MicOff else Icons.Filled.Mic,
                                contentDescription = null,
                                modifier = Modifier.size(18.dp)
                            )
                            Spacer(modifier = Modifier.width(6.dp))
                            Text(
                                text = stringResource(
                                    if (uiState.isMuted) R.string.vc_unmute_mic_btn else R.string.vc_mute_mic_btn
                                ),
                                fontSize = 12.5.sp,
                                fontWeight = FontWeight.Bold,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis
                            )
                        }

                        FilledTonalButton(
                            onClick = onToggleDeafen,
                            shape = RoundedCornerShape(10.dp),
                            colors = ButtonDefaults.filledTonalButtonColors(
                                containerColor = if (uiState.isDeafened) colors.statusError.copy(alpha = 0.16f) else colors.nestedSurface,
                                contentColor = if (uiState.isDeafened) colors.statusError else colors.textPrimary
                            ),
                            modifier = Modifier
                                .weight(1f)
                                .heightIn(min = 48.dp)
                                .testTag("vc_deafen_button")
                        ) {
                            Icon(
                                imageVector = if (uiState.isDeafened) Icons.AutoMirrored.Filled.VolumeOff else Icons.AutoMirrored.Filled.VolumeUp,
                                contentDescription = null,
                                modifier = Modifier.size(18.dp)
                            )
                            Spacer(modifier = Modifier.width(6.dp))
                            Text(
                                text = stringResource(
                                    if (uiState.isDeafened) R.string.vc_unmute_spk_btn else R.string.vc_mute_spk_btn
                                ),
                                fontSize = 12.5.sp,
                                fontWeight = FontWeight.Bold,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis
                            )
                        }
                    }

                    OutlinedButton(
                        onClick = onLeaveRoomClick,
                        shape = RoundedCornerShape(10.dp),
                        border = BorderStroke(1.dp, colors.statusError.copy(alpha = 0.6f)),
                        colors = ButtonDefaults.outlinedButtonColors(contentColor = colors.statusError),
                        modifier = Modifier
                            .fillMaxWidth()
                            .heightIn(min = 48.dp)
                            .testTag("vc_leave_room_button")
                    ) {
                        Icon(
                            imageVector = Icons.AutoMirrored.Filled.ExitToApp,
                            contentDescription = null,
                            modifier = Modifier.size(18.dp)
                        )
                        Spacer(modifier = Modifier.width(8.dp))
                        Text(
                            text = if (isHost) {
                                stringResource(R.string.vc_close_room_btn)
                            } else {
                                stringResource(R.string.vc_exit_room_btn)
                            },
                            fontWeight = FontWeight.Bold,
                            maxLines = 1
                        )
                    }
                }
            }
        }

        // =====================================================================
        // SECTION 3 (BOTTOM): Connected Devices with Mute, Volume Slider & Kick
        // =====================================================================
        val participantsCard: @Composable (Modifier) -> Unit = { cardMod ->
            OutlinedCard(
                modifier = cardMod.testTag("vc_participants_card"),
                shape = RoundedCornerShape(14.dp),
                colors = CardDefaults.outlinedCardColors(containerColor = colors.cardSurface),
                border = BorderStroke(1.dp, colors.border)
            ) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(12.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Text(
                            text = "CONNECTED DEVICES (${uiState.peers.size})",
                            color = colors.textSecondary,
                            fontSize = 11.sp,
                            fontWeight = FontWeight.Bold,
                            letterSpacing = 0.7.sp
                        )
                        if (uiState.activeSpeakerName.isNotBlank()) {
                            Surface(
                                shape = RoundedCornerShape(7.dp),
                                color = colors.statusConnected.copy(alpha = 0.14f)
                            ) {
                                Text(
                                    text = "Active: ${uiState.activeSpeakerName}",
                                    color = colors.statusConnected,
                                    fontSize = 10.5.sp,
                                    fontWeight = FontWeight.Bold,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                    modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp)
                                )
                            }
                        }
                    }

                    uiState.peers.forEach { peer ->
                        key(peer.peerId) {
                            PeerParticipantRow(
                                peer = peer,
                                canKick = isHost && !peer.isSelf,
                                onTogglePeerMute = { onTogglePeerMute(peer.peerId) },
                                onVolumeChange = { vol -> onPeerVolumeChange(peer.peerId, vol) },
                                onKickClick = { onKickPeer(peer.peerId) }
                            )
                        }
                    }
                }
            }
        }

        if (isHorizontal) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .testTag("vc_room_horizontal_split"),
                horizontalArrangement = Arrangement.spacedBy(12.dp),
                verticalAlignment = Alignment.Top
            ) {
                controlsCard(Modifier.weight(0.9f))
                participantsCard(Modifier.weight(1.25f))
            }
        } else {
            controlsCard(Modifier.fillMaxWidth())
            participantsCard(Modifier.fillMaxWidth())
        }

        Spacer(modifier = Modifier.height(6.dp))
    }
}

@Composable
private fun PeerParticipantRow(
    peer: VoiceChatPeer,
    canKick: Boolean,
    onTogglePeerMute: () -> Unit,
    onVolumeChange: (Float) -> Unit,
    onKickClick: () -> Unit
) {
    val colors = PhoneMicTheme.colors
    val effectivelyMuted = peer.muted || peer.locallyMuted
    val indicatorColor = when {
        effectivelyMuted -> colors.statusWarning
        peer.activeSpeaker -> colors.statusConnected
        peer.talking -> colors.accent
        else -> colors.textMuted
    }
    val sliderValue = if (peer.locallyMuted) 0f else peer.localVolume.coerceIn(0f, 1f)
    val volumePercent = (sliderValue * 100f).roundToInt()

    Surface(
        shape = RoundedCornerShape(10.dp),
        color = colors.nestedSurface,
        border = BorderStroke(
            width = 1.dp,
            color = if (peer.activeSpeaker && !effectivelyMuted) colors.statusConnected.copy(alpha = 0.55f) else colors.border
        ),
        modifier = Modifier
            .fillMaxWidth()
            .testTag("vc_peer_${peer.peerId}")
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 10.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Surface(
                    shape = CircleShape,
                    color = indicatorColor.copy(alpha = 0.15f),
                    modifier = Modifier.size(34.dp)
                ) {
                    Box(contentAlignment = Alignment.Center) {
                        Icon(
                            imageVector = when {
                                effectivelyMuted -> Icons.Filled.MicOff
                                peer.activeSpeaker || peer.talking -> Icons.Filled.GraphicEq
                                else -> Icons.Outlined.Person
                            },
                            contentDescription = null,
                            tint = indicatorColor,
                            modifier = Modifier.size(17.dp)
                        )
                    }
                }

                Column(
                    modifier = Modifier.weight(1f),
                    verticalArrangement = Arrangement.spacedBy(2.dp)
                ) {
                    val resolvedPlatform = if (peer.platform == VoiceChatPlatform.UNKNOWN && peer.deviceModel.isNotBlank()) {
                        VoiceChatPlatform.fromWire(null, peer.deviceModel)
                    } else {
                        peer.platform
                    }
                    Row(
                        horizontalArrangement = Arrangement.spacedBy(5.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Text(
                            text = peer.nickname,
                            color = colors.textPrimary,
                            fontSize = 13.5.sp,
                            fontWeight = FontWeight.Bold,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.weight(1f, fill = false)
                        )
                        PlatformIconBadge(
                            platform = resolvedPlatform,
                            testTag = "vc_peer_platform_${peer.peerId}"
                        )
                        if (peer.isSelf) {
                            SmallTagBadge(label = "YOU", color = colors.accent)
                        }
                        if (peer.isHost) {
                            SmallTagBadge(label = "HOST", color = colors.secondaryAccent)
                        }
                    }
                    Text(
                        text = buildString {
                            append(peer.deviceModel.ifBlank { "Device" })
                            if (peer.ip.isNotBlank()) {
                                append(" • ${peer.ip}")
                            }
                        },
                        color = colors.textSecondary,
                        fontSize = 11.sp,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis
                    )
                }

                if (peer.isSelf) {
                    SmallTagBadge(
                        label = when {
                            peer.muted -> "MUTED"
                            peer.activeSpeaker -> "ACTIVE"
                            peer.talking -> "LIVE"
                            else -> "IDLE"
                        },
                        color = indicatorColor
                    )
                } else {
                    Row(
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        FilledTonalIconButton(
                            onClick = onTogglePeerMute,
                            colors = IconButtonDefaults.filledTonalIconButtonColors(
                                containerColor = if (peer.locallyMuted) {
                                    colors.statusWarning.copy(alpha = 0.18f)
                                } else {
                                    colors.cardSurface
                                },
                                contentColor = if (peer.locallyMuted) colors.statusWarning else colors.textPrimary
                            ),
                            modifier = Modifier
                                .size(48.dp)
                                .testTag("vc_peer_mute_${peer.peerId}")
                        ) {
                            Icon(
                                imageVector = if (peer.locallyMuted) {
                                    Icons.AutoMirrored.Filled.VolumeOff
                                } else {
                                    Icons.AutoMirrored.Filled.VolumeUp
                                },
                                contentDescription = stringResource(
                                    if (peer.locallyMuted) R.string.vc_peer_unmute_cd else R.string.vc_peer_mute_cd,
                                    peer.nickname
                                ),
                                modifier = Modifier.size(18.dp)
                            )
                        }

                        if (canKick) {
                            FilledTonalIconButton(
                                onClick = onKickClick,
                                colors = IconButtonDefaults.filledTonalIconButtonColors(
                                    containerColor = colors.statusError.copy(alpha = 0.14f),
                                    contentColor = colors.statusError
                                ),
                                modifier = Modifier
                                    .size(48.dp)
                                    .testTag("vc_peer_kick_${peer.peerId}")
                            ) {
                                Icon(
                                    imageVector = Icons.Filled.PersonRemove,
                                    contentDescription = stringResource(R.string.vc_kick_peer_cd, peer.nickname),
                                    modifier = Modifier.size(18.dp)
                                )
                            }
                        }
                    }
                }
            }

            if (!peer.isSelf) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = stringResource(R.string.vc_peer_vol_label),
                        color = colors.textMuted,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.SemiBold
                    )
                    Slider(
                        value = sliderValue,
                        onValueChange = onVolumeChange,
                        valueRange = 0f..1f,
                        colors = SliderDefaults.colors(
                            thumbColor = if (peer.locallyMuted) colors.statusWarning else colors.accent,
                            activeTrackColor = if (peer.locallyMuted) colors.statusWarning else colors.accent,
                            inactiveTrackColor = colors.border
                        ),
                        modifier = Modifier
                            .weight(1f)
                            .testTag("vc_peer_volume_${peer.peerId}")
                    )
                    Text(
                        text = "$volumePercent%",
                        color = if (peer.locallyMuted) colors.statusWarning else colors.textSecondary,
                        fontSize = 11.sp,
                        fontFamily = JetBrainsMonoFontFamily,
                        fontWeight = FontWeight.Medium
                    )
                }
            }
        }
    }
}

@Composable
private fun RoomAttributeBadge(
    icon: ImageVector,
    label: String,
    tint: Color
) {
    Surface(
        shape = RoundedCornerShape(8.dp),
        color = tint.copy(alpha = 0.12f),
        border = BorderStroke(1.dp, tint.copy(alpha = 0.35f))
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 8.dp, vertical = 4.dp),
            horizontalArrangement = Arrangement.spacedBy(5.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Icon(
                imageVector = icon,
                contentDescription = null,
                tint = tint,
                modifier = Modifier.size(13.dp)
            )
            Text(
                text = label,
                color = tint,
                fontSize = 11.sp,
                fontWeight = FontWeight.SemiBold
            )
        }
    }
}

@Composable
private fun PlatformIconBadge(
    platform: VoiceChatPlatform,
    testTag: String,
    modifier: Modifier = Modifier
) {
    val colors = PhoneMicTheme.colors
    val (icon, tint) = when (platform) {
        VoiceChatPlatform.ANDROID -> Icons.Filled.Android to colors.statusConnected
        VoiceChatPlatform.LINUX -> Icons.Filled.Computer to colors.statusWarning
        VoiceChatPlatform.WINDOWS -> Icons.Filled.Window to colors.accent
        VoiceChatPlatform.TERMUX -> Icons.Filled.Terminal to colors.secondaryAccent
        VoiceChatPlatform.UNKNOWN -> Icons.Outlined.Devices to colors.textMuted
    }
    Surface(
        shape = RoundedCornerShape(6.dp),
        color = tint.copy(alpha = 0.14f),
        border = BorderStroke(1.dp, tint.copy(alpha = 0.3f)),
        modifier = modifier.testTag(testTag)
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 5.dp, vertical = 2.dp),
            horizontalArrangement = Arrangement.spacedBy(3.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Icon(
                imageVector = icon,
                contentDescription = stringResource(R.string.vc_platform_device_cd, platform.displayLabel),
                tint = tint,
                modifier = Modifier.size(12.dp)
            )
            Text(
                text = platform.displayLabel,
                color = tint,
                fontSize = 9.5.sp,
                fontWeight = FontWeight.Bold,
                maxLines = 1
            )
        }
    }
}

@Composable
private fun SmallTagBadge(
    label: String,
    color: Color
) {
    Surface(
        shape = RoundedCornerShape(6.dp),
        color = color.copy(alpha = 0.14f)
    ) {
        Text(
            text = label,
            color = color,
            fontSize = 9.5.sp,
            fontFamily = JetBrainsMonoFontFamily,
            fontWeight = FontWeight.Bold,
            modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp)
        )
    }
}

@Composable
private fun ErrorNoticeStrip(
    message: String,
    modifier: Modifier = Modifier
) {
    val colors = PhoneMicTheme.colors
    Surface(
        shape = RoundedCornerShape(8.dp),
        color = colors.statusError.copy(alpha = 0.12f),
        border = BorderStroke(1.dp, colors.statusError.copy(alpha = 0.45f)),
        modifier = modifier.fillMaxWidth()
    ) {
        Text(
            text = message,
            color = colors.statusError,
            fontSize = 12.sp,
            fontWeight = FontWeight.Medium,
            lineHeight = 16.sp,
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp)
        )
    }
}

@Composable
private fun VoiceChatRoomTimerText(
    vcElapsedSecondsFlow: StateFlow<Long>
) {
    val colors = PhoneMicTheme.colors
    val elapsedSeconds by vcElapsedSecondsFlow.collectAsStateWithLifecycle()
    Text(
        text = formatDurationMmSs(elapsedSeconds),
        color = colors.accent,
        fontSize = 13.sp,
        fontFamily = JetBrainsMonoFontFamily,
        fontWeight = FontWeight.Bold,
        modifier = Modifier.testTag("vc_room_timer")
    )
}

private fun formatDurationMmSs(totalSeconds: Long): String {
    val m = totalSeconds / 60
    val s = totalSeconds % 60
    return String.format(Locale.US, "%02d:%02d", m, s)
}
