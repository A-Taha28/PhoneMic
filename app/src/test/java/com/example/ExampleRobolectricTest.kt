package com.example

import android.app.Application
import android.content.Context
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextReplacement
import androidx.test.core.app.ApplicationProvider
import com.example.audio.AudioFormatOption
import com.example.audio.VisualizerStyle
import com.example.ui.screens.PhoneMicScreen
import com.example.ui.theme.AppPaletteStyle
import com.example.ui.theme.PhoneMicTheme
import android.Manifest
import com.example.ui.voicechat.PeerJitterBuffer
import com.example.ui.voicechat.VoiceChatAudioBackend
import com.example.ui.voicechat.VoiceChatAudioCapture
import com.example.ui.voicechat.VoiceChatAudioCodec
import com.example.ui.voicechat.VoiceChatAudioEngine
import com.example.ui.voicechat.VoiceChatAudioMixer
import com.example.ui.voicechat.VoiceChatAudioPlayback
import com.example.ui.voicechat.VoiceChatDiscoveredRoom
import com.example.ui.voicechat.VoiceChatLanCoordinator
import com.example.ui.voicechat.VoiceChatLobbyMode
import com.example.ui.voicechat.VoiceChatPeer
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows
import org.robolectric.annotation.Config
import java.net.DatagramSocket
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicInteger
import kotlin.math.abs

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [36])
class ExampleRobolectricTest {

  @get:Rule
  val composeTestRule = createComposeRule()

  @Test
  fun `read string from context`() {
    val context = ApplicationProvider.getApplicationContext<Context>()
    val appName = context.getString(R.string.app_name)
    assertEquals("PhoneMic", appName)
  }

  @Test
  fun `bundled cli receiver matches app version`() {
    val context = ApplicationProvider.getApplicationContext<Context>()
    val script = context.assets.open("phonemic_cli.py").bufferedReader().use { it.readText() }
    assertTrue("Expected bundled phonemic_cli.py to declare VERSION = \"1.4.4\"", script.contains("VERSION = \"1.4.4\""))
    assertTrue("Expected bundled phonemic_cli.py to support PM04", script.contains("PM04"))
  }

  @Test
  fun `viewModel persists general audio appearance and custom theme color preferences`() {
    val app = ApplicationProvider.getApplicationContext<Application>()
    app.getSharedPreferences("PhoneMicSettings", Context.MODE_PRIVATE).edit().clear().commit()

    val vm1 = PhoneMicViewModel(app)
    assertEquals(MainTab.HOME, vm1.uiState.value.activeTab)

    vm1.setAutoStartStreaming(true)
    vm1.setPushToTalkEnabled(true)
    vm1.setAutoReconnectEnabled(true)
    vm1.setSampleRate(44100)
    vm1.setAudioFormat(AudioFormatOption.PCM_FLOAT)
    vm1.setChannels(2)
    vm1.setVisualizerEnabled(false)
    vm1.setVisualizerStyle(VisualizerStyle.SPECTRUM_BARS)
    vm1.setDarkMode(false)
    vm1.setOledBlackEnabled(true)
    vm1.setPaletteStyle(AppPaletteStyle.VIBRANT)
    vm1.setCustomThemeColor(0xFFEC4899L)
    vm1.setHorizontalNavMode(HorizontalNavMode.SIDE_RAIL)

    val vm2 = PhoneMicViewModel(app)
    val state = vm2.uiState.value
    assertEquals(MainTab.HOME, state.activeTab)
    assertTrue(state.autoStartStreaming)
    assertTrue(state.pushToTalkEnabled)
    assertTrue(state.autoReconnectEnabled)
    assertEquals(44100, state.sampleRateHz)
    assertEquals(AudioFormatOption.PCM_FLOAT, state.audioFormat)
    assertEquals(2, state.channels)
    assertFalse(state.visualizerEnabled)
    assertEquals(VisualizerStyle.SPECTRUM_BARS, state.visualizerStyle)
    assertFalse(state.isDarkMode)
    assertTrue(state.oledBlackEnabled)
    assertEquals(AppPaletteStyle.CUSTOM, state.paletteStyle)
    assertEquals(0xFFEC4899L, state.customThemeColorArgb)
    assertEquals(HorizontalNavMode.SIDE_RAIL, state.horizontalNavMode)
  }

  @Test
  @Config(qualifiers = "w411dp-h840dp")
  fun `home screen fits without scrolling and supports theme and ptt toggles`() {
    val app = ApplicationProvider.getApplicationContext<Application>()
    app.getSharedPreferences("PhoneMicSettings", Context.MODE_PRIVATE).edit().clear().commit()
    val vm = PhoneMicViewModel(app)

    composeTestRule.setContent {
      val uiState by vm.uiState.collectAsState()
      PhoneMicTheme(
        isDarkMode = uiState.isDarkMode,
        oledBlackEnabled = uiState.oledBlackEnabled,
        paletteStyle = uiState.paletteStyle,
        customThemeColorArgb = uiState.customThemeColorArgb
      ) {
        PhoneMicScreen(viewModel = vm)
      }
    }
    composeTestRule.waitForIdle()

    composeTestRule.onNodeWithTag("home_screen").assertIsDisplayed()
    composeTestRule.onNodeWithTag("bottom_nav_bar").assertIsDisplayed()

    // Navbar order: [VoiceChat] [Home] [Settings]
    val voiceChatTabBounds = composeTestRule.onNodeWithTag("nav_tab_voice_chat").fetchSemanticsNode().boundsInRoot
    val homeTabBounds = composeTestRule.onNodeWithTag("nav_tab_home").fetchSemanticsNode().boundsInRoot
    val settingsTabBounds = composeTestRule.onNodeWithTag("open_settings_button").fetchSemanticsNode().boundsInRoot
    assertTrue("Expected VoiceChat left of Home in navbar", voiceChatTabBounds.right <= homeTabBounds.left + 2f)
    assertTrue("Expected Home left of Settings in navbar", homeTabBounds.right <= settingsTabBounds.left + 2f)

    // Top bar order: [Status icon] [connection stat] [dark/light mode icon]
    composeTestRule.onNodeWithTag("nav_tab_status").assertIsDisplayed()
    composeTestRule.onNodeWithTag("home_connection_status").assertIsDisplayed()
    composeTestRule.onNodeWithTag("home_connection_timer").assertIsDisplayed()
    composeTestRule.onNodeWithTag("theme_toggle_button").assertIsDisplayed()
    val statusBtnBounds = composeTestRule.onNodeWithTag("nav_tab_status").fetchSemanticsNode().boundsInRoot
    val connStatBounds = composeTestRule.onNodeWithTag("home_connection_status").fetchSemanticsNode().boundsInRoot
    val themeBtnBounds = composeTestRule.onNodeWithTag("theme_toggle_button").fetchSemanticsNode().boundsInRoot
    assertTrue("Expected Status icon left of connection status", statusBtnBounds.right <= connStatBounds.left + 2f)
    assertTrue("Expected connection status left of dark/light toggle", connStatBounds.right <= themeBtnBounds.left + 2f)

    composeTestRule.onNodeWithTag("home_section_controls").assertIsDisplayed()
    composeTestRule.onNodeWithTag("conn_mode_wifi").assertIsDisplayed()
    composeTestRule.onNodeWithTag("conn_mode_usb").assertIsDisplayed()
    composeTestRule.onNodeWithTag("conn_mode_qr").assertIsDisplayed()
    composeTestRule.onNodeWithTag("ip_address_input").assertIsDisplayed()
    composeTestRule.onNodeWithTag("port_input").assertIsDisplayed()
    composeTestRule.onNodeWithTag("scan_pc_button").assertIsDisplayed()
    composeTestRule.onNodeWithTag("home_transport_udp").assertIsDisplayed()
    composeTestRule.onNodeWithTag("home_transport_tcp").assertIsDisplayed()
    composeTestRule.onNodeWithTag("home_ptt_toggle").assertIsDisplayed()
    composeTestRule.onNodeWithTag("start_streaming_button").assertIsDisplayed()
    composeTestRule.onNodeWithTag("pause_resume_button").assertIsDisplayed()
    composeTestRule.onNodeWithTag("audio_visualizer_card").assertIsDisplayed()

    // Section 2 (~2/3 workspace) and Section 3 (~1/3 workspace) must remain balanced without clipping
    val controlsHeightPx = composeTestRule.onNodeWithTag("home_section_controls").fetchSemanticsNode().size.height
    val visualizerHeightPx = composeTestRule.onNodeWithTag("audio_visualizer_card").fetchSemanticsNode().size.height
    assertTrue(
      "Expected Section 2 ($controlsHeightPx px) to stay well above Section 3 ($visualizerHeightPx px)",
      controlsHeightPx >= (visualizerHeightPx * 1.75f).toInt()
    )
    assertTrue(
      "Expected Section 3 visualizer ($visualizerHeightPx px) not to be overly compacted",
      visualizerHeightPx >= 150
    )

    assertEquals(PhoneMicService.TRANSPORT_UDP, vm.uiState.value.transportMode)
    composeTestRule.onNodeWithTag("home_transport_tcp").performClick()
    composeTestRule.waitForIdle()
    assertEquals(PhoneMicService.TRANSPORT_TCP, vm.uiState.value.transportMode)

    assertTrue(vm.uiState.value.isDarkMode)
    composeTestRule.onNodeWithTag("theme_toggle_button").performClick()
    composeTestRule.waitForIdle()
    assertFalse(vm.uiState.value.isDarkMode)

    composeTestRule.onNodeWithTag("home_ptt_toggle").performClick()
    composeTestRule.waitForIdle()
    assertTrue(vm.uiState.value.pushToTalkEnabled)
  }

  @Test
  @Config(qualifiers = "w411dp-h840dp")
  fun `status tab renders live stream audio and device sections`() {
    val app = ApplicationProvider.getApplicationContext<Application>()
    app.getSharedPreferences("PhoneMicSettings", Context.MODE_PRIVATE).edit().clear().commit()
    val vm = PhoneMicViewModel(app)

    composeTestRule.setContent {
      val uiState by vm.uiState.collectAsState()
      PhoneMicTheme(
        isDarkMode = uiState.isDarkMode,
        oledBlackEnabled = uiState.oledBlackEnabled,
        paletteStyle = uiState.paletteStyle,
        customThemeColorArgb = uiState.customThemeColorArgb
      ) {
        PhoneMicScreen(viewModel = vm)
      }
    }
    composeTestRule.waitForIdle()

    composeTestRule.onNodeWithTag("nav_tab_status").performClick()
    composeTestRule.waitForIdle()

    composeTestRule.onNodeWithTag("status_screen").assertIsDisplayed()
    composeTestRule.onNodeWithTag("status_section_live_stream").performScrollTo().assertIsDisplayed()
    composeTestRule.onNodeWithText("PACKET LOSS").performScrollTo().assertIsDisplayed()
    composeTestRule.onNodeWithText("STREAM RATE").performScrollTo().assertIsDisplayed()
    composeTestRule.onNodeWithText("TRANSFERRED").performScrollTo().assertIsDisplayed()
    composeTestRule.onNodeWithText("BITRATE").performScrollTo().assertIsDisplayed()

    composeTestRule.onNodeWithTag("status_section_audio").performScrollTo().assertIsDisplayed()
    composeTestRule.onNodeWithTag("status_section_device").performScrollTo().assertIsDisplayed()

    // Back button returns to Home, and Voice Chat tab opens VoiceChatScreen
    composeTestRule.onNodeWithTag("status_back_button").performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("home_screen").assertIsDisplayed()

    composeTestRule.onNodeWithTag("nav_tab_voice_chat").performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("voice_chat_screen").assertIsDisplayed()
  }

  @Test
  @Config(qualifiers = "w411dp-h840dp")
  fun `settings dropdowns and theme color picker update audio and appearance state`() {
    val app = ApplicationProvider.getApplicationContext<Application>()
    app.getSharedPreferences("PhoneMicSettings", Context.MODE_PRIVATE).edit().clear().commit()
    val vm = PhoneMicViewModel(app)

    composeTestRule.setContent {
      val uiState by vm.uiState.collectAsState()
      PhoneMicTheme(
        isDarkMode = uiState.isDarkMode,
        oledBlackEnabled = uiState.oledBlackEnabled,
        paletteStyle = uiState.paletteStyle,
        customThemeColorArgb = uiState.customThemeColorArgb
      ) {
        PhoneMicScreen(viewModel = vm)
      }
    }
    composeTestRule.waitForIdle()

    composeTestRule.onNodeWithTag("open_settings_button").performClick()
    composeTestRule.waitForIdle()

    composeTestRule.onNodeWithTag("settings_screen").assertIsDisplayed()
    composeTestRule.onNodeWithTag("settings_section_general").assertExists()
    composeTestRule.onNodeWithTag("settings_section_audio").assertExists()
    composeTestRule.onNodeWithTag("settings_section_appearance").assertExists()
    composeTestRule.onNodeWithTag("settings_section_about").assertExists()

    // Toggle PTT switch
    composeTestRule.onNodeWithTag("setting_ptt_mode").performScrollTo().performClick()

    // Select Audio options via Dropdowns
    composeTestRule.onNodeWithTag("dropdown_sample_rate").performScrollTo().performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("sample_rate_32000").performClick()

    composeTestRule.onNodeWithTag("dropdown_audio_format").performScrollTo().performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("audio_format_PCM_8").performClick()

    composeTestRule.onNodeWithTag("dropdown_channels").performScrollTo().performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("channels_2").performClick()

    // Select Appearance options via Switches & Dropdowns
    composeTestRule.onNodeWithTag("setting_oled_colors").performScrollTo().performClick()

    composeTestRule.onNodeWithTag("dropdown_theme_color").assertDoesNotExist()

    composeTestRule.onNodeWithTag("dropdown_palette_style").performScrollTo().performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("palette_style_VIBRANT").performClick()
    composeTestRule.waitForIdle()
    assertEquals(AppPaletteStyle.VIBRANT, vm.uiState.value.paletteStyle)

    // Open Custom Palette Color Picker Dialog via Palette Style, select a swatch, and apply
    composeTestRule.onNodeWithTag("dropdown_palette_style").performScrollTo().performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("palette_style_CUSTOM").performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("custom_color_preview").assertIsDisplayed()
    composeTestRule.onNodeWithTag("color_swatch_#F43F5E").performClick()
    composeTestRule.onNodeWithTag("custom_color_apply_button").performClick()
    composeTestRule.waitForIdle()

    assertEquals(AppPaletteStyle.CUSTOM, vm.uiState.value.paletteStyle)
    assertEquals(0xFFF43F5EL, vm.uiState.value.customThemeColorArgb)

    // Enter exact custom hex code directly in Appearance card field
    composeTestRule.onNodeWithTag("custom_color_hex_input").performScrollTo().performTextReplacement("#FF5500")
    composeTestRule.waitForIdle()

    assertEquals(AppPaletteStyle.CUSTOM, vm.uiState.value.paletteStyle)
    assertEquals(0xFFFF5500L, vm.uiState.value.customThemeColorArgb)

    composeTestRule.onNodeWithTag("open_color_picker_button").assertExists()
    composeTestRule.onNodeWithTag("setting_bottom_bar_border").assertDoesNotExist()

    // Select Side Rail for Horizontal Navigation
    composeTestRule.onNodeWithTag("dropdown_horizontal_nav").performScrollTo().performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("horizontal_nav_SIDE_RAIL").performClick()
    composeTestRule.waitForIdle()
    assertEquals(HorizontalNavMode.SIDE_RAIL, vm.uiState.value.horizontalNavMode)

    composeTestRule.onNodeWithTag("dropdown_visualizer_style").performScrollTo().performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("visualizer_style_CIRCULAR_PULSE").performClick()
    composeTestRule.waitForIdle()

    assertEquals(32000, vm.uiState.value.sampleRateHz)
    assertEquals(AudioFormatOption.PCM_8BIT, vm.uiState.value.audioFormat)
    assertEquals(2, vm.uiState.value.channels)
    assertEquals(VisualizerStyle.CIRCULAR_PULSE, vm.uiState.value.visualizerStyle)
    assertEquals(AppPaletteStyle.CUSTOM, vm.uiState.value.paletteStyle)
    assertTrue(vm.uiState.value.oledBlackEnabled)
    assertTrue(vm.uiState.value.pushToTalkEnabled)

    // Scroll to About section to confirm version readout is present
    composeTestRule.onNodeWithText("v1.4.4 (Build 8)").performScrollTo().assertIsDisplayed()

    // Navigate back to Home and verify updated visualizer canvas renders
    composeTestRule.onNodeWithTag("settings_back_button").performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("visualizer_canvas_CIRCULAR_PULSE").assertExists()
  }

  @Test
  @Config(qualifiers = "w840dp-h411dp")
  fun `horizontal home splits section 2 and visualizer 50 50 and expands when hidden`() {
    val app = ApplicationProvider.getApplicationContext<Application>()
    app.getSharedPreferences("PhoneMicSettings", Context.MODE_PRIVATE).edit().clear().commit()
    val vm = PhoneMicViewModel(app)

    composeTestRule.setContent {
      val uiState by vm.uiState.collectAsState()
      PhoneMicTheme(
        isDarkMode = uiState.isDarkMode,
        oledBlackEnabled = uiState.oledBlackEnabled,
        paletteStyle = uiState.paletteStyle,
        customThemeColorArgb = uiState.customThemeColorArgb
      ) {
        PhoneMicScreen(viewModel = vm)
      }
    }
    composeTestRule.waitForIdle()

    // Bottom NavigationBar is the default in horizontal mode and stays compact vertically
    assertEquals(HorizontalNavMode.BOTTOM_BAR, vm.uiState.value.horizontalNavMode)
    composeTestRule.onNodeWithTag("bottom_nav_bar").assertIsDisplayed()
    composeTestRule.onNodeWithTag("nav_rail").assertDoesNotExist()
    val bottomNavBounds = composeTestRule.onNodeWithTag("bottom_nav_bar").fetchSemanticsNode().boundsInRoot
    assertTrue(
      "Expected compact horizontal bottom nav bar (height=${bottomNavBounds.height} px <= 56 px)",
      bottomNavBounds.height <= 56f
    )
    val homeTabBounds = composeTestRule.onNodeWithTag("nav_tab_home").fetchSemanticsNode().boundsInRoot
    val homePillBounds = composeTestRule.onNodeWithTag("nav_pill_home", useUnmergedTree = true).fetchSemanticsNode().boundsInRoot
    assertTrue("Expected nav tab height >= 48 px (got ${homeTabBounds.height})", homeTabBounds.height >= 48f)
    assertTrue(
      "Expected compact icon-only pill width (${homePillBounds.width} px <= 52 px), much narrower than tab (${homeTabBounds.width} px)",
      homePillBounds.width <= 52f && homePillBounds.width < homeTabBounds.width * 0.5f
    )

    // Full-width top bar above 50/50 split workspace
    composeTestRule.onNodeWithTag("home_top_bar").assertIsDisplayed()
    composeTestRule.onNodeWithTag("home_horizontal_split").assertIsDisplayed()
    composeTestRule.onNodeWithTag("home_section_controls").assertIsDisplayed()
    composeTestRule.onNodeWithTag("audio_visualizer_card").assertIsDisplayed()
    composeTestRule.onNodeWithTag("start_streaming_button").assertIsDisplayed()

    // Circular Pulse style renders cleanly in horizontal split
    vm.setVisualizerStyle(VisualizerStyle.CIRCULAR_PULSE)
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("visualizer_canvas_CIRCULAR_PULSE").assertIsDisplayed()

    val topBarBounds = composeTestRule.onNodeWithTag("home_top_bar").fetchSemanticsNode().boundsInRoot
    val controlsBounds = composeTestRule.onNodeWithTag("home_section_controls").fetchSemanticsNode().boundsInRoot
    val visualizerBounds = composeTestRule.onNodeWithTag("audio_visualizer_card").fetchSemanticsNode().boundsInRoot

    assertTrue("Expected Section 1 full-width top bar above split", topBarBounds.bottom <= controlsBounds.top + 2f)
    assertTrue("Expected Section 2 on the left of Visualizer", controlsBounds.right <= visualizerBounds.left + 2f)
    val widthDiff = kotlin.math.abs(controlsBounds.width - visualizerBounds.width)
    assertTrue("Expected 50/50 horizontal split (diff=$widthDiff px)", widthDiff <= 20f)

    // Hide visualizer via small header button; Section 2 expands and splits into two compact columns
    composeTestRule.onNodeWithTag("visualizer_hide_button").performClick()
    composeTestRule.waitForIdle()

    assertFalse(vm.uiState.value.visualizerEnabled)
    composeTestRule.onNodeWithTag("audio_visualizer_card").assertDoesNotExist()
    composeTestRule.onNodeWithTag("visualizer_show_button").assertIsDisplayed()
    composeTestRule.onNodeWithTag("home_controls_two_column").assertIsDisplayed()

    val expandedBounds = composeTestRule.onNodeWithTag("home_section_controls").fetchSemanticsNode().boundsInRoot
    assertTrue(
      "Expected Section 2 (${expandedBounds.width} px) to expand when visualizer hidden (${controlsBounds.width} px)",
      expandedBounds.width >= controlsBounds.width * 1.6f
    )

    val ipBounds = composeTestRule.onNodeWithTag("ip_address_input").fetchSemanticsNode().boundsInRoot
    val startBounds = composeTestRule.onNodeWithTag("start_streaming_button").fetchSemanticsNode().boundsInRoot
    assertTrue(
      "Expected IP field on left (${ipBounds.right}) of Start button (${startBounds.left}) in two-column mode",
      ipBounds.right <= startBounds.left + 2f
    )
    assertTrue(
      "Expected IP field width (${ipBounds.width} px) to stay compact inside two-column Section 2 (${expandedBounds.width} px)",
      ipBounds.width < expandedBounds.width * 0.6f
    )

    // Restore visualizer directly from Home top bar
    composeTestRule.onNodeWithTag("visualizer_show_button").performClick()
    composeTestRule.waitForIdle()

    assertTrue(vm.uiState.value.visualizerEnabled)
    composeTestRule.onNodeWithTag("audio_visualizer_card").assertIsDisplayed()
  }

  @Test
  @Config(qualifiers = "w840dp-h411dp")
  fun `horizontal status uses two columns and side rail setting switches navigation`() {
    val app = ApplicationProvider.getApplicationContext<Application>()
    app.getSharedPreferences("PhoneMicSettings", Context.MODE_PRIVATE).edit().clear().commit()
    val vm = PhoneMicViewModel(app)
    vm.setHorizontalNavMode(HorizontalNavMode.SIDE_RAIL)

    composeTestRule.setContent {
      val uiState by vm.uiState.collectAsState()
      PhoneMicTheme(
        isDarkMode = uiState.isDarkMode,
        oledBlackEnabled = uiState.oledBlackEnabled,
        paletteStyle = uiState.paletteStyle,
        customThemeColorArgb = uiState.customThemeColorArgb
      ) {
        PhoneMicScreen(viewModel = vm)
      }
    }
    composeTestRule.waitForIdle()

    // Side Rail active instead of Bottom Bar
    composeTestRule.onNodeWithTag("nav_rail").assertIsDisplayed()
    composeTestRule.onNodeWithTag("bottom_nav_bar").assertDoesNotExist()

    // Status tab shows 2 balanced side-by-side columns
    composeTestRule.onNodeWithTag("nav_tab_status").performClick()
    composeTestRule.waitForIdle()

    composeTestRule.onNodeWithTag("status_horizontal_columns").assertIsDisplayed()
    val liveBounds = composeTestRule.onNodeWithTag("status_section_live_stream").fetchSemanticsNode().boundsInRoot
    val audioBounds = composeTestRule.onNodeWithTag("status_section_audio").fetchSemanticsNode().boundsInRoot
    assertTrue("Expected Live Stream left of Audio in horizontal Status", liveBounds.right <= audioBounds.left + 2f)

    // Settings tab stays focused single column capped cleanly
    composeTestRule.onNodeWithTag("open_settings_button").performClick()
    composeTestRule.waitForIdle()

    composeTestRule.onNodeWithTag("settings_screen").assertIsDisplayed()
    val settingsBounds = composeTestRule.onNodeWithTag("settings_screen").fetchSemanticsNode().boundsInRoot
    val rootBounds = composeTestRule.onNodeWithTag("nav_rail").fetchSemanticsNode().boundsInRoot
    assertTrue("Expected Settings to remain to the right of Side Rail", settingsBounds.left >= rootBounds.right - 2f)
  }

  @Test
  fun `phoneMicService throttles muted packets with 800ms keepalive`() {
    assertEquals(800L, PhoneMicService.MUTE_KEEPALIVE_INTERVAL_MS)

    // First frame upon entering mute immediately sends one silence flush frame
    assertTrue(
      PhoneMicService.shouldSendMuteKeepalive(
        wasMuted = false,
        nowMs = 1_000L,
        lastKeepaliveMs = 0L
      )
    )

    // Subsequent frames within 800ms are suppressed (dropped/throttled locally)
    assertFalse(
      PhoneMicService.shouldSendMuteKeepalive(
        wasMuted = true,
        nowMs = 1_010L,
        lastKeepaliveMs = 1_000L
      )
    )
    assertFalse(
      PhoneMicService.shouldSendMuteKeepalive(
        wasMuted = true,
        nowMs = 1_799L,
        lastKeepaliveMs = 1_000L
      )
    )

    // Once 800ms elapses, a single silence keepalive packet is allowed
    assertTrue(
      PhoneMicService.shouldSendMuteKeepalive(
        wasMuted = true,
        nowMs = 1_800L,
        lastKeepaliveMs = 1_000L
      )
    )
  }

  @Test
  fun `viewModel updates isOverlayEnabled live when floating overlay updates preference`() {
    val app = ApplicationProvider.getApplicationContext<Application>()
    val prefs = app.getSharedPreferences(PhoneMicViewModel.PREFS_NAME, Context.MODE_PRIVATE)
    prefs.edit().clear().commit()

    val vm = PhoneMicViewModel(app)
    assertFalse(vm.uiState.value.isOverlayEnabled)

    // Turning overlay on and closing via FloatingMicOverlayService SharedPreferences updates UI state live
    prefs.edit().putBoolean(PhoneMicViewModel.PREF_OVERLAY, true).commit()
    org.robolectric.shadows.ShadowLooper.idleMainLooper()
    assertTrue(vm.uiState.value.isOverlayEnabled)

    prefs.edit().putBoolean(PhoneMicViewModel.PREF_OVERLAY, false).commit()
    org.robolectric.shadows.ShadowLooper.idleMainLooper()
    assertFalse(vm.uiState.value.isOverlayEnabled)
  }

  @Test
  fun `phoneMicService guards start without mic permission and pause preserves connection status`() {
    val controller = org.robolectric.Robolectric.buildService(PhoneMicService::class.java).create()
    val service = controller.get()

    // Starting on API 36 without RECORD_AUDIO must abort cleanly instead of throwing SecurityException
    val startIntent = android.content.Intent(
      ApplicationProvider.getApplicationContext(),
      PhoneMicService::class.java
    ).apply {
      action = PhoneMicService.ACTION_START
    }
    service.onStartCommand(startIntent, 0, 1)
    assertFalse(service.isRunning())
    assertEquals("Microphone permission required", service.getStateMessage())

    // Simulate active connected service and verify pause/resume preserves connected=true & Paused state
    val runningField = PhoneMicService::class.java.getDeclaredField("running").apply { isAccessible = true }
    val setStateMethod = PhoneMicService::class.java.getDeclaredMethod(
      "setState",
      Boolean::class.javaPrimitiveType,
      String::class.java
    ).apply { isAccessible = true }

    runningField.setBoolean(service, true)
    setStateMethod.invoke(service, true, "Connected · TCP")
    assertTrue(service.isConnected())

    service.pauseStreaming()
    assertTrue(service.isPaused())
    assertTrue(service.isConnected())
    assertEquals("Paused", service.getStateMessage())
    assertTrue(PhoneMicService.serviceSnapshot.value.connected)
    assertEquals("Paused", PhoneMicService.serviceSnapshot.value.message)

    service.resumeStreaming()
    assertFalse(service.isPaused())
    assertTrue(service.isConnected())
    assertEquals("Connected · TCP", service.getStateMessage())

    runningField.setBoolean(service, false)
    controller.destroy()
  }

  @Test
  @Config(qualifiers = "w411dp-h840dp")
  fun `voice chat join and make room ui supports visibility toggle and active room controls`() {
    val app = ApplicationProvider.getApplicationContext<Application>()
    Shadows.shadowOf(app).grantPermissions(Manifest.permission.RECORD_AUDIO)
    app.getSharedPreferences(PhoneMicViewModel.PREFS_NAME, Context.MODE_PRIVATE).edit().clear().commit()
    val vm = PhoneMicViewModel(app)
    val freePort = DatagramSocket(0).use { it.localPort }
    vm.setVoiceChatPort(freePort.toString())

    composeTestRule.setContent {
      val uiState by vm.uiState.collectAsState()
      PhoneMicTheme(
        isDarkMode = uiState.isDarkMode,
        oledBlackEnabled = uiState.oledBlackEnabled,
        paletteStyle = uiState.paletteStyle,
        customThemeColorArgb = uiState.customThemeColorArgb
      ) {
        PhoneMicScreen(viewModel = vm)
      }
    }
    composeTestRule.waitForIdle()

    composeTestRule.onNodeWithTag("nav_tab_voice_chat").performClick()
    composeTestRule.waitForIdle()

    composeTestRule.onNodeWithTag("voice_chat_screen").assertIsDisplayed()
    composeTestRule.onNodeWithTag("vc_setup_card").assertIsDisplayed()
    composeTestRule.onNodeWithTag("vc_nearby_rooms_card").performScrollTo().assertIsDisplayed()
    composeTestRule.onNodeWithTag("vc_nearby_empty_state").performScrollTo().assertIsDisplayed()

    // Empty join room name displays validation error
    composeTestRule.onNodeWithTag("vc_join_submit_button").performScrollTo().performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("vc_lobby_error").performScrollTo().assertIsDisplayed()

    // Edit nickname via header chip dialog
    composeTestRule.onNodeWithTag("vc_nickname_chip").performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("vc_nickname_dialog").assertIsDisplayed()
    composeTestRule.onNodeWithTag("vc_nickname_input").performTextReplacement("AmirTest")
    composeTestRule.onNodeWithTag("vc_nickname_save_button").performClick()
    composeTestRule.waitForIdle()
    assertEquals("AmirTest", vm.voiceChatState.value.nickname)

    // Switch to Make Room, configure name + password + visibility, and create room
    composeTestRule.onNodeWithTag("vc_mode_make").performScrollTo().performClick()
    composeTestRule.waitForIdle()
    assertEquals(VoiceChatLobbyMode.MAKE, vm.voiceChatState.value.lobbyMode)

    composeTestRule.onNodeWithTag("vc_make_room_name_input").performScrollTo().performTextReplacement("squad-alpha")
    composeTestRule.onNodeWithTag("vc_make_password_input").performScrollTo().performTextReplacement("pass123")
    composeTestRule.onNodeWithTag("vc_visibility_switch").performScrollTo().performClick()
    composeTestRule.waitForIdle()
    assertFalse(vm.voiceChatState.value.makeRoomVisible)

    composeTestRule.onNodeWithTag("vc_create_room_button").performScrollTo().performClick()
    composeTestRule.waitForIdle()

    composeTestRule.onNodeWithTag("vc_active_room_screen").assertIsDisplayed()
    assertTrue(vm.voiceChatState.value.inRoom)
    assertEquals("squad-alpha", vm.voiceChatState.value.activeRoomName)
    assertFalse(vm.voiceChatState.value.activeRoomVisible)
    assertTrue(vm.voiceChatState.value.activeHasPassword)

    // Toggle live visibility back ON, toggle mute & deafen, then close room
    composeTestRule.onNodeWithTag("vc_active_visibility_switch").performScrollTo().performClick()
    composeTestRule.waitForIdle()
    assertTrue(vm.voiceChatState.value.activeRoomVisible)

    composeTestRule.onNodeWithTag("vc_mute_button").performScrollTo().performClick()
    composeTestRule.waitForIdle()
    assertTrue(vm.voiceChatState.value.isMuted)

    composeTestRule.onNodeWithTag("vc_deafen_button").performScrollTo().performClick()
    composeTestRule.waitForIdle()
    assertTrue(vm.voiceChatState.value.isDeafened)

    composeTestRule.onNodeWithTag("vc_leave_room_button").performScrollTo().performClick()
    composeTestRule.waitForIdle()
    assertFalse(vm.voiceChatState.value.inRoom)
    composeTestRule.onNodeWithTag("vc_setup_card").assertIsDisplayed()
  }

  @Test
  @Config(qualifiers = "w411dp-h840dp")
  fun `tapping locked discovered room prompts for password while open room skips prompt`() {
    val app = ApplicationProvider.getApplicationContext<Application>()
    Shadows.shadowOf(app).grantPermissions(Manifest.permission.RECORD_AUDIO)
    app.getSharedPreferences(PhoneMicViewModel.PREFS_NAME, Context.MODE_PRIVATE).edit().clear().commit()
    val vm = PhoneMicViewModel(app)

    vm.setDiscoveredRoomsForTest(
      listOf(
        VoiceChatDiscoveredRoom(
          roomId = "r_open",
          roomName = "open-lounge",
          hasPassword = false,
          nonce = "aa11",
          hostName = "Galaxy J5",
          hostDevice = "Samsung Galaxy J5",
          hostIp = "127.0.0.1",
          port = 5002,
          peerCount = 2,
          rttMs = 3
        ),
        VoiceChatDiscoveredRoom(
          roomId = "r_locked",
          roomName = "private-studio",
          hasPassword = true,
          nonce = "bb22",
          hostName = "POCO F6",
          hostDevice = "POCO F6 5G",
          hostIp = "127.0.0.1",
          port = 5002,
          peerCount = 3,
          rttMs = 5
        )
      )
    )

    composeTestRule.setContent {
      val uiState by vm.uiState.collectAsState()
      PhoneMicTheme(
        isDarkMode = uiState.isDarkMode,
        oledBlackEnabled = uiState.oledBlackEnabled,
        paletteStyle = uiState.paletteStyle,
        customThemeColorArgb = uiState.customThemeColorArgb
      ) {
        PhoneMicScreen(viewModel = vm)
      }
    }
    composeTestRule.waitForIdle()

    composeTestRule.onNodeWithTag("nav_tab_voice_chat").performClick()
    composeTestRule.waitForIdle()

    composeTestRule.onNodeWithTag("vc_room_item_r_open").performScrollTo().assertIsDisplayed()
    composeTestRule.onNodeWithTag("vc_room_item_r_locked").performScrollTo().assertIsDisplayed()

    // Tapping a password-protected visible room opens the password prompt dialog
    composeTestRule.onNodeWithTag("vc_room_item_r_locked").performClick()
    composeTestRule.waitForIdle()

    assertNotNull(vm.voiceChatState.value.pendingJoinRoom)
    composeTestRule.onNodeWithTag("vc_password_prompt_dialog").assertIsDisplayed()

    // Submitting blank password shows inline error inside dialog
    composeTestRule.onNodeWithTag("vc_prompt_join_confirm_button").performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("vc_prompt_password_error").assertIsDisplayed()

    composeTestRule.onNodeWithTag("vc_prompt_cancel_button").performClick()
    composeTestRule.waitForIdle()
    assertNull(vm.voiceChatState.value.pendingJoinRoom)
  }

  @Test
  fun `voiceChatLanCoordinator enforces hidden room visibility and password verification over loopback`() = runBlocking {
    val freePort = DatagramSocket(0).use { it.localPort }
    val hostCoord = VoiceChatLanCoordinator()
    val clientCoord = VoiceChatLanCoordinator()
    val noOpCallbacks = object : VoiceChatLanCoordinator.SessionCallbacks {
      override fun onPeersUpdated(peers: List<VoiceChatPeer>, activeSpeakerName: String) {}
      override fun onRoomClosed(reason: String) {}
      override fun onHostBindingNotice(boundPort: Int?, localIp: String) {}
    }

    try {
      // 1. Start hidden password-protected room
      hostCoord.startHosting(
        roomId = "room-test",
        roomName = "secret-squad",
        password = "pw42",
        isVisible = false,
        port = freePort,
        nickname = "HostPhone",
        deviceModel = "Samsung Galaxy A10s",
        callbacks = noOpCallbacks
      )
      delay(150L)

      // 2. Wildcard scan must NOT return a hidden room
      val hiddenScan = clientCoord.discoverRooms(
        port = freePort,
        explicitHost = "127.0.0.1",
        roomNameFilter = "",
        timeoutMs = 350L
      )
      assertTrue("Hidden room must not appear in wildcard nearby scan", hiddenScan.isEmpty())

      // 3. Wrong password is rejected even when targeting exact hidden room name
      val badJoin = clientCoord.joinRoom(
        targetRoom = null,
        roomName = "secret-squad",
        password = "wrong",
        explicitHost = "127.0.0.1",
        port = freePort,
        nickname = "ClientPhone",
        deviceModel = "Samsung Galaxy J5",
        callbacks = noOpCallbacks
      )
      assertTrue(badJoin is VoiceChatLanCoordinator.JoinOutcome.Failure)
      assertTrue((badJoin as VoiceChatLanCoordinator.JoinOutcome.Failure).wrongPassword)

      // 4. Making the room visible exposes it in nearby room scan
      hostCoord.updateHostSettings(isVisible = true, isMuted = false)
      val visibleScan = clientCoord.discoverRooms(
        port = freePort,
        explicitHost = "127.0.0.1",
        roomNameFilter = "",
        timeoutMs = 450L
      )
      assertEquals(1, visibleScan.size)
      assertEquals("secret-squad", visibleScan[0].roomName)
      assertTrue(visibleScan[0].hasPassword)

      // 5. Joining tapped room with right password succeeds and returns both devices in roster
      val okJoin = clientCoord.joinRoom(
        targetRoom = visibleScan[0],
        roomName = visibleScan[0].roomName,
        password = "pw42",
        explicitHost = "127.0.0.1",
        port = freePort,
        nickname = "ClientPhone",
        deviceModel = "Samsung Galaxy J5",
        callbacks = noOpCallbacks
      )
      assertTrue(okJoin is VoiceChatLanCoordinator.JoinOutcome.Success)
      val success = okJoin as VoiceChatLanCoordinator.JoinOutcome.Success
      assertEquals(2, success.peers.size)
      assertTrue(success.peers.any { it.nickname == "HostPhone" && it.isHost })
      assertTrue(success.peers.any { it.nickname == "ClientPhone" && it.isSelf })

      // 6. Host kicks connected client; roster drops back to 1 peer
      val kickedPeerId = success.selfPeerId
      val kickResult = hostCoord.kickPeer(kickedPeerId)
      assertNotNull(kickResult)
      assertEquals(1, kickResult!!.first.size)
    } finally {
      clientCoord.shutdown()
      hostCoord.shutdown()
    }
  }

  @Test
  @Config(qualifiers = "w411dp-h840dp")
  fun `active voice chat room supports per peer mute volume kick and home status sync`() {
    val app = ApplicationProvider.getApplicationContext<Application>()
    Shadows.shadowOf(app).grantPermissions(Manifest.permission.RECORD_AUDIO)
    app.getSharedPreferences(PhoneMicViewModel.PREFS_NAME, Context.MODE_PRIVATE).edit().clear().commit()
    val vm = PhoneMicViewModel(app)

    composeTestRule.setContent {
      val uiState by vm.uiState.collectAsState()
      PhoneMicTheme(
        isDarkMode = uiState.isDarkMode,
        oledBlackEnabled = uiState.oledBlackEnabled,
        paletteStyle = uiState.paletteStyle,
        customThemeColorArgb = uiState.customThemeColorArgb
      ) {
        PhoneMicScreen(viewModel = vm)
      }
    }
    composeTestRule.waitForIdle()

    // Create a host Voice Chat room and populate a remote connected peer
    composeTestRule.onNodeWithTag("nav_tab_voice_chat").performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("vc_mode_make").performScrollTo().performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("vc_make_room_name_input").performScrollTo().performTextReplacement("mix-room")
    composeTestRule.onNodeWithTag("vc_create_room_button").performScrollTo().performClick()
    composeTestRule.waitForIdle()

    vm.setVoiceChatPeersForTest(
      listOf(
        VoiceChatPeer(
          peerId = 1,
          nickname = "HostDev",
          deviceModel = "POCO F6",
          ip = "192.168.1.10",
          isHost = true,
          isSelf = true,
          talking = true,
          muted = false,
          activeSpeaker = true
        ),
        VoiceChatPeer(
          peerId = 42,
          nickname = "GalaxyA10s",
          deviceModel = "Samsung SM-A107F",
          ip = "192.168.1.25",
          isHost = false,
          isSelf = false,
          talking = true,
          muted = false,
          activeSpeaker = false
        )
      )
    )
    composeTestRule.waitForIdle()

    // 1. All 3 Room sections and remote peer controls (mute, volume slider, host kick) are rendered
    composeTestRule.onNodeWithTag("vc_header_bar").assertDoesNotExist()
    composeTestRule.onNodeWithTag("vc_copy_invite_button").assertDoesNotExist()
    composeTestRule.onNodeWithTag("vc_active_room_card").performScrollTo().assertIsDisplayed()
    composeTestRule.onNodeWithTag("vc_nickname_chip").performScrollTo().assertIsDisplayed()
    composeTestRule.onNodeWithTag("vc_controls_card").performScrollTo().assertIsDisplayed()
    composeTestRule.onNodeWithTag("vc_participants_card").performScrollTo().assertIsDisplayed()
    composeTestRule.onNodeWithTag("vc_peer_42").performScrollTo().assertIsDisplayed()
    composeTestRule.onNodeWithTag("vc_peer_volume_42").performScrollTo().assertIsDisplayed()

    // Toggle per-peer mute and lower peer volume
    composeTestRule.onNodeWithTag("vc_peer_mute_42").performScrollTo().performClick()
    composeTestRule.waitForIdle()
    assertTrue(vm.voiceChatState.value.peers.first { it.peerId == 42 }.locallyMuted)

    vm.setPeerLocalVolume(42, 0.45f)
    composeTestRule.waitForIdle()
    val updatedPeer = vm.voiceChatState.value.peers.first { it.peerId == 42 }
    assertFalse(updatedPeer.locallyMuted)
    assertEquals(0.45f, updatedPeer.localVolume, 0.01f)

    // 2. Switch to Home: mic controls switch to Voice Chat mic (Mute + PTT + Leave)
    composeTestRule.onNodeWithTag("nav_tab_home").performClick()
    composeTestRule.waitForIdle()

    composeTestRule.onNodeWithTag("home_vc_room_strip").assertIsDisplayed()
    composeTestRule.onNodeWithTag("pause_resume_button").performClick()
    composeTestRule.waitForIdle()
    assertTrue(vm.voiceChatState.value.isMuted)

    composeTestRule.onNodeWithTag("home_ptt_toggle").performClick()
    composeTestRule.waitForIdle()
    assertTrue(vm.voiceChatState.value.isPttEnabled)
    composeTestRule.onNodeWithTag("ptt_hold_button").assertIsDisplayed()

    // 3. Open Status from Home top bar: existing 3 Status cards show Voice Chat info & peer status
    composeTestRule.onNodeWithTag("nav_tab_status").performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("status_section_live_stream").performScrollTo().assertIsDisplayed()
    composeTestRule.onNodeWithTag("status_section_audio").performScrollTo().assertIsDisplayed()
    composeTestRule.onNodeWithTag("status_section_device").performScrollTo().assertIsDisplayed()
    composeTestRule.onNodeWithText("mix-room").performScrollTo().assertIsDisplayed()
    composeTestRule.onNodeWithText("GalaxyA10s").performScrollTo().assertIsDisplayed()
    composeTestRule.onNodeWithTag("status_back_button").performClick()
    composeTestRule.waitForIdle()

    // 4. Jump back to Room from Home strip and kick remote peer
    composeTestRule.onNodeWithTag("home_vc_open_room_button").performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("vc_peer_kick_42").performScrollTo().performClick()
    composeTestRule.waitForIdle()
    assertTrue(vm.voiceChatState.value.peers.none { it.peerId == 42 })
  }

  @Test
  fun `voiceChatAudioCodec packs and unpacks PMVA 24-byte frames compatibly with Termux`() {
    val tokenHex = VoiceChatLanCoordinator.deriveRoomTokenHex("r1", "studio", "pw")
    val tokenBytes = VoiceChatAudioCodec.hexToTokenBytes(tokenHex)
    assertEquals(8, tokenBytes.size)
    assertEquals(tokenHex, VoiceChatAudioCodec.tokenBytesToHex(tokenBytes))

    val pcm = ByteArray(VoiceChatAudioCodec.VC_FRAME_BYTES)
    for (i in 0 until VoiceChatAudioCodec.VC_FRAME_SAMPLES) {
      VoiceChatAudioCodec.writeSample16(pcm, i, if (i % 2 == 0) 4000 else -4000)
    }

    val pkt = VoiceChatAudioCodec.packAudioPacket(
      roomTokenBytes = tokenBytes,
      senderPeerId = 123456,
      seq = 42,
      pcm16 = pcm,
      sampleRate = 16000,
      channels = 1,
      flags = 0
    )
    assertEquals(VoiceChatAudioCodec.PMVA_HEADER_BYTES + VoiceChatAudioCodec.VC_FRAME_BYTES, pkt.size)
    assertTrue(VoiceChatAudioCodec.isAudioPacket(pkt, pkt.size))

    val decoded = VoiceChatAudioCodec.unpackAudioPacket(pkt, pkt.size)
    assertNotNull(decoded)
    assertEquals(tokenHex, decoded!!.roomTokenHex)
    assertEquals(123456, decoded.senderPeerId)
    assertEquals(42, decoded.seq)
    assertEquals(16000, decoded.sampleRate)
    assertEquals(1, decoded.channels)
    assertEquals(0, decoded.flags)
    assertArrayEquals(pcm, decoded.pcm16)

    // Verify 48k -> 16k downsample produces exact 320 bytes with clean average
    val src48k = ByteArray(480 * 2)
    for (i in 0 until 480) {
      VoiceChatAudioCodec.writeSample16(src48k, i, 6000)
    }
    val dst16k = ByteArray(VoiceChatAudioCodec.VC_FRAME_BYTES)
    val written = VoiceChatAudioCodec.downsample48kTo16k(src48k, src48k.size, dst16k)
    assertEquals(VoiceChatAudioCodec.VC_FRAME_BYTES, written)
    assertEquals(6000, VoiceChatAudioCodec.readSample16(dst16k, 0))
  }

  @Test
  fun `voiceChatAudioMixer enforces prebuffer fade-in, per-peer mute and volume, deafen, and headroom`() {
    val mixer = VoiceChatAudioMixer(prebufferFrames = 4, maxFrames = 16)
    val loudFrame = ByteArray(VoiceChatAudioCodec.VC_FRAME_BYTES)
    for (i in 0 until VoiceChatAudioCodec.VC_FRAME_SAMPLES) {
      VoiceChatAudioCodec.writeSample16(loudFrame, i, 22000)
    }

    // Push 2 frames (< prebuffer 4): must wait
    mixer.pushPeerAudio(10, loudFrame, nowMs = 100L)
    mixer.pushPeerAudio(10, loudFrame, nowMs = 110L)
    assertTrue(mixer.mix20msFrame(nowMs = 115L).pcm16.isEmpty())

    // Push 2 more frames (reaches 4): pops 20ms with smooth fade-in starting at 0
    mixer.pushPeerAudio(10, loudFrame, nowMs = 120L)
    mixer.pushPeerAudio(10, loudFrame, nowMs = 130L)
    val firstMix = mixer.mix20msFrame(nowMs = 135L)
    assertEquals(VoiceChatAudioCodec.VC_FRAME_BYTES * 2, firstMix.pcm16.size)
    assertEquals(0, VoiceChatAudioCodec.readSample16(firstMix.pcm16, 0))
    assertTrue(firstMix.db > -30f)

    // Two peers speaking loudly together (22000 + 22000 = 44000) must soft-limit cleanly to <= 32767
    repeat(4) { idx ->
      mixer.pushPeerAudio(10, loudFrame, nowMs = 200L + idx * 10L)
      mixer.pushPeerAudio(20, loudFrame, nowMs = 200L + idx * 10L)
    }
    val dualMix = mixer.mix20msFrame(nowMs = 240L)
    assertEquals(VoiceChatAudioCodec.VC_FRAME_BYTES * 2, dualMix.pcm16.size)
    val peakDual = VoiceChatAudioCodec.readSample16(dualMix.pcm16, 100)
    assertTrue("Expected headroom limited sample <= 32767, got $peakDual", peakDual in 30000..32767)

    // Mute peer 10 and set peer 20 volume to 50%
    mixer.setPeerControl(10, locallyMuted = true, localVolume = 1.0f)
    mixer.setPeerControl(20, locallyMuted = false, localVolume = 0.5f)
    repeat(4) { idx ->
      mixer.pushPeerAudio(10, loudFrame, nowMs = 300L + idx * 10L)
      mixer.pushPeerAudio(20, loudFrame, nowMs = 300L + idx * 10L)
    }
    val scaledMix = mixer.mix20msFrame(nowMs = 340L)
    val scaledSample = VoiceChatAudioCodec.readSample16(scaledMix.pcm16, 100)
    assertTrue("Expected ~11000 sample when peer 10 muted and peer 20 at 50%, got $scaledSample", scaledSample in 9500..12500)

    // Global deafen silences output while draining queues
    repeat(4) { idx ->
      mixer.pushPeerAudio(20, loudFrame, nowMs = 400L + idx * 10L)
    }
    val deafMix = mixer.mix20msFrame(nowMs = 440L, deafened = true)
    assertTrue(deafMix.pcm16.isEmpty())

    // PLC fade-out test on PeerJitterBuffer brief packet loss
    val jb = PeerJitterBuffer(prebufferFrames = 2, maxFrames = 10)
    jb.push(loudFrame, nowMs = 100L)
    jb.push(loudFrame, nowMs = 110L)
    assertNotNull(jb.pop(115L))
    assertNotNull(jb.pop(125L))
    val plc1 = jb.pop(135L)
    val plc2 = jb.pop(145L)
    val plc3 = jb.pop(155L)
    assertNotNull(plc1)
    assertNotNull(plc2)
    assertNull(plc3)
  }

  @Test
  fun `voiceChatLanCoordinator relays PMVA audio between peers updates active speaker and syncs nickname`() = runBlocking {
    val freePort = DatagramSocket(0).use { it.localPort }
    val hostCoord = VoiceChatLanCoordinator()
    val clientACoord = VoiceChatLanCoordinator()
    val clientBCoord = VoiceChatLanCoordinator()

    val hostRxFrom = CopyOnWriteArrayList<Int>()
    val clientARxFrom = CopyOnWriteArrayList<Int>()
    val clientBRxFrom = CopyOnWriteArrayList<Int>()
    val hostLatestPeers = CopyOnWriteArrayList<VoiceChatPeer>()
    var clientAClosedReason: String? = null

    val hostCallbacks = object : VoiceChatLanCoordinator.SessionCallbacks {
      override fun onPeersUpdated(peers: List<VoiceChatPeer>, activeSpeakerName: String) {
        hostLatestPeers.clear()
        hostLatestPeers.addAll(peers)
      }

      override fun onRoomClosed(reason: String) {}
      override fun onHostBindingNotice(boundPort: Int?, localIp: String) {}
      override fun onAudioPacketReceived(senderPeerId: Int, pcm16: ByteArray, levelDb: Float) {
        hostRxFrom.add(senderPeerId)
      }
    }

    val clientACallbacks = object : VoiceChatLanCoordinator.SessionCallbacks {
      override fun onPeersUpdated(peers: List<VoiceChatPeer>, activeSpeakerName: String) {}
      override fun onRoomClosed(reason: String) {
        clientAClosedReason = reason
      }
      override fun onHostBindingNotice(boundPort: Int?, localIp: String) {}
      override fun onAudioPacketReceived(senderPeerId: Int, pcm16: ByteArray, levelDb: Float) {
        clientARxFrom.add(senderPeerId)
      }
    }

    val clientBCallbacks = object : VoiceChatLanCoordinator.SessionCallbacks {
      override fun onPeersUpdated(peers: List<VoiceChatPeer>, activeSpeakerName: String) {}
      override fun onRoomClosed(reason: String) {}
      override fun onHostBindingNotice(boundPort: Int?, localIp: String) {}
      override fun onAudioPacketReceived(senderPeerId: Int, pcm16: ByteArray, levelDb: Float) {
        clientBRxFrom.add(senderPeerId)
      }
    }

    try {
      val hostStart = hostCoord.startHosting(
        roomId = "r-relay",
        roomName = "relay-room",
        password = "",
        isVisible = true,
        port = freePort,
        nickname = "HostDev",
        deviceModel = "POCO F6",
        callbacks = hostCallbacks
      )
      delay(120L)

      val joinA = clientACoord.joinRoom(
        targetRoom = null,
        roomName = "relay-room",
        password = "",
        explicitHost = "127.0.0.1",
        port = freePort,
        nickname = "PeerA",
        deviceModel = "Galaxy A10s",
        callbacks = clientACallbacks
      ) as VoiceChatLanCoordinator.JoinOutcome.Success

      val joinB = clientBCoord.joinRoom(
        targetRoom = null,
        roomName = "relay-room",
        password = "",
        explicitHost = "127.0.0.1",
        port = freePort,
        nickname = "PeerB",
        deviceModel = "Galaxy J5",
        callbacks = clientBCallbacks
      ) as VoiceChatLanCoordinator.JoinOutcome.Success

      // Send PMVA audio from PeerA -> Host must receive AND relay to PeerB, never echo back to PeerA
      val tokenBytes = VoiceChatAudioCodec.hexToTokenBytes(joinA.roomTokenHex)
      val voiceFrame = ByteArray(VoiceChatAudioCodec.VC_FRAME_BYTES)
      for (i in 0 until VoiceChatAudioCodec.VC_FRAME_SAMPLES) {
        VoiceChatAudioCodec.writeSample16(voiceFrame, i, 8000)
      }
      val pktA = VoiceChatAudioCodec.packAudioPacket(
        roomTokenBytes = tokenBytes,
        senderPeerId = joinA.selfPeerId,
        seq = 1,
        pcm16 = voiceFrame
      )
      clientACoord.sendAudioPacket(pktA, -12f)
      delay(180L)

      assertTrue("Host must receive audio from PeerA", hostRxFrom.contains(joinA.selfPeerId))
      assertTrue("PeerB must receive relayed audio from PeerA", clientBRxFrom.contains(joinA.selfPeerId))
      assertFalse("PeerA must not receive its own echoed audio", clientARxFrom.contains(joinA.selfPeerId))

      // Active speaker must reflect PeerA since PeerA transmitted audio
      assertTrue(hostLatestPeers.any { it.peerId == joinA.selfPeerId && it.activeSpeaker })

      // Live nickname update on Host & ClientA propagates
      hostCoord.updateSelfNickname("HostRenamed")
      clientACoord.updateSelfNickname("PeerARenamed")
      delay(220L)
      assertTrue(hostLatestPeers.any { it.isHost && it.nickname == "HostRenamed" })
      assertTrue(hostLatestPeers.any { it.peerId == joinA.selfPeerId && it.nickname == "PeerARenamed" })

      // Host kicks PeerA -> PeerA receives close reason
      hostCoord.kickPeer(joinA.selfPeerId)
      delay(180L)
      assertNotNull("Kicked client must receive close notification", clientAClosedReason)
      assertTrue(hostLatestPeers.none { it.peerId == joinA.selfPeerId })
      assertEquals(joinB.roomTokenHex, hostStart.roomTokenHex)
    } finally {
      clientBCoord.shutdown()
      clientACoord.shutdown()
      hostCoord.shutdown()
    }
  }

  @Test
  fun `voiceChatAudioEngine captures processes mutes recovers zero HAL frames and plays audio`() {
    val openCount = AtomicInteger(0)
    val playedBytes = AtomicInteger(0)
    val outboundPackets = CopyOnWriteArrayList<ByteArray>()

    val fakeBackend = object : VoiceChatAudioBackend {
      override fun openPlayback(sampleRate: Int): VoiceChatAudioPlayback {
        return object : VoiceChatAudioPlayback {
          override fun writePcm16(data: ByteArray, lengthBytes: Int): Int {
            playedBytes.addAndGet(lengthBytes)
            return lengthBytes
          }
          override fun flush() {}
          override fun close() {}
        }
      }

      override fun openCapture(preferredMicId: Int, preferVoiceComm: Boolean): VoiceChatAudioCapture {
        val attempt = openCount.incrementAndGet()
        return object : VoiceChatAudioCapture {
          override val sampleRate: Int = VoiceChatAudioCodec.VC_SAMPLE_RATE
          override val sourceUsed: Int = attempt
          override fun readPcm16(dst: ByteArray, dstSamples: Int): Int {
            Thread.sleep(5L)
            if (attempt == 1) {
              // Simulate Xiaomi/Samsung first-launch digital zero silence
              dst.fill(0)
            } else {
              for (i in 0 until dstSamples) {
                VoiceChatAudioCodec.writeSample16(dst, i, 3500)
              }
            }
            return dstSamples * 2
          }
          override fun close() {}
        }
      }
    }

    val engine = VoiceChatAudioEngine(fakeBackend)
    val tokenHex = VoiceChatLanCoordinator.deriveRoomTokenHex("r", "eng", "")
    engine.start(
      roomTokenHex = tokenHex,
      selfPeerId = 1,
      preferredMicId = -1,
      micGain = 1.5f,
      micMuted = false,
      deafened = false,
      visualizerEnabled = true,
      callbacks = object : VoiceChatAudioEngine.Callbacks {
        override fun onOutboundAudioPacket(packetBytes: ByteArray, rmsDb: Float) {
          outboundPackets.add(packetBytes)
        }
        override fun onLocalMicTelemetry(peakDb: Float, rmsDb: Float, snapshot: com.example.audio.VisualizerSnapshot?) {}
        override fun onEngineWarning(message: String) {}
      }
    )

    try {
      // Wait long enough for 120 all-zero frames (~600ms) -> auto-reopen attempt 2 -> real non-zero packets emitted
      val deadline = System.currentTimeMillis() + 3000L
      var lastNonZeroPacket: ByteArray? = null
      while (System.currentTimeMillis() < deadline) {
        if (openCount.get() >= 2) {
          lastNonZeroPacket = outboundPackets.lastOrNull { pkt ->
            val dec = VoiceChatAudioCodec.unpackAudioPacket(pkt)
            dec != null && abs(VoiceChatAudioCodec.readSample16(dec.pcm16, 10)) > 0
          }
          if (lastNonZeroPacket != null) break
        }
        Thread.sleep(30L)
      }
      assertTrue("Expected HAL zero-silence auto-recovery reopen", openCount.get() >= 2)
      assertNotNull("Expected non-zero PMVA outbound packets after recovery", lastNonZeroPacket)

      val lastDecoded = VoiceChatAudioCodec.unpackAudioPacket(lastNonZeroPacket!!)!!
      val amplifiedSample = abs(VoiceChatAudioCodec.readSample16(lastDecoded.pcm16, 10))
      assertTrue("Expected 1.5x gained sample (~5250), got $amplifiedSample", amplifiedSample in 4500..6000)

      // Push incoming peer audio and verify playback track receives mixed PCM
      val incomingFrame = ByteArray(VoiceChatAudioCodec.VC_FRAME_BYTES)
      for (i in 0 until VoiceChatAudioCodec.VC_FRAME_SAMPLES) {
        VoiceChatAudioCodec.writeSample16(incomingFrame, i, 5000)
      }
      repeat(10) {
        engine.pushIncomingAudio(99, incomingFrame)
      }
      val playDeadline = System.currentTimeMillis() + 800L
      while (System.currentTimeMillis() < playDeadline && playedBytes.get() <= 0) {
        Thread.sleep(25L)
      }
      assertTrue("Expected playback track to write mixed peer PCM", playedBytes.get() > 0)

      // Muting stops outbound packet transmission
      engine.setMicMuted(true)
      Thread.sleep(40L)
      val countAfterMute = outboundPackets.size
      Thread.sleep(150L)
      assertEquals(countAfterMute, outboundPackets.size)
    } finally {
      engine.stop()
      assertFalse(engine.isRunning())
    }
  }

  @Test
  @Config(qualifiers = "w411dp-h840dp")
  fun `voice chat create room requests mic permission when RECORD_AUDIO is not granted`() {
    val app = ApplicationProvider.getApplicationContext<Application>()
    app.getSharedPreferences(PhoneMicViewModel.PREFS_NAME, Context.MODE_PRIVATE).edit().clear().commit()
    val vm = PhoneMicViewModel(app)

    composeTestRule.setContent {
      val uiState by vm.uiState.collectAsState()
      PhoneMicTheme(
        isDarkMode = uiState.isDarkMode,
        oledBlackEnabled = uiState.oledBlackEnabled,
        paletteStyle = uiState.paletteStyle,
        customThemeColorArgb = uiState.customThemeColorArgb
      ) {
        PhoneMicScreen(viewModel = vm)
      }
    }
    composeTestRule.waitForIdle()

    composeTestRule.onNodeWithTag("nav_tab_voice_chat").performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("vc_mode_make").performScrollTo().performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("vc_create_room_button").performScrollTo().performClick()
    composeTestRule.waitForIdle()

    // Without RECORD_AUDIO permission, room creation must NOT bypass permission gate
    assertFalse(vm.voiceChatState.value.inRoom)
  }

  @Test
  fun `voiceChatLanCoordinator restarts rapidly on same host port without BindException`() = runBlocking {
    val port = DatagramSocket(0).use { it.localPort }
    val coord = VoiceChatLanCoordinator()
    val boundPorts = CopyOnWriteArrayList<Int?>()
    val callbacks = object : VoiceChatLanCoordinator.SessionCallbacks {
      override fun onPeersUpdated(peers: List<com.example.ui.voicechat.VoiceChatPeer>, activeSpeakerName: String) {}
      override fun onRoomClosed(reason: String) {}
      override fun onHostBindingNotice(boundPort: Int?, localIp: String) {
        boundPorts.add(boundPort)
      }
    }

    try {
      repeat(3) { idx ->
        coord.startHosting(
          roomId = "r-$idx",
          roomName = "room-$idx",
          password = "",
          isVisible = true,
          port = port,
          nickname = "Host$idx",
          deviceModel = "POCO F6",
          callbacks = callbacks
        )
        delay(80L)
        coord.stop()
      }
      coord.startHosting(
        roomId = "r-final",
        roomName = "room-final",
        password = "",
        isVisible = true,
        port = port,
        nickname = "HostFinal",
        deviceModel = "POCO F6",
        callbacks = callbacks
      )
      delay(120L)
      assertTrue("Expected final restart on same port $port to bind cleanly", boundPorts.lastOrNull() == port)
    } finally {
      coord.shutdown()
    }
  }

  @Test
  fun `resampleTo16kInto resamples 44100 Hz cleanly into caller buffer`() {
    val src44k = ByteArray(441 * 2) // 10ms at 44.1kHz
    for (i in 0 until 441) {
      VoiceChatAudioCodec.writeSample16(src44k, i, 4200)
    }
    val dst16k = ByteArray(VoiceChatAudioCodec.VC_FRAME_BYTES)
    val written = VoiceChatAudioCodec.resampleTo16kInto(src44k, src44k.size, 44100, dst16k)
    assertEquals(VoiceChatAudioCodec.VC_FRAME_BYTES, written)
    assertEquals(4200, VoiceChatAudioCodec.readSample16(dst16k, 0))
    assertEquals(4200, VoiceChatAudioCodec.readSample16(dst16k, 159))
  }

  @Test
  fun `voiceChatAudioEngine stops promptly even when capture or playback blocks and throttles telemetry`() {
    val telemetryCount = AtomicInteger(0)
    val fakeBackend = object : VoiceChatAudioBackend {
      override fun openPlayback(sampleRate: Int): VoiceChatAudioPlayback {
        return object : VoiceChatAudioPlayback {
          override fun writePcm16(data: ByteArray, lengthBytes: Int): Int {
            try {
              Thread.sleep(2000L)
            } catch (_: InterruptedException) {
            }
            return -1
          }
          override fun flush() {}
          override fun close() {}
        }
      }

      override fun openCapture(preferredMicId: Int, preferVoiceComm: Boolean): VoiceChatAudioCapture {
        return object : VoiceChatAudioCapture {
          override val sampleRate: Int = VoiceChatAudioCodec.VC_SAMPLE_RATE
          override val sourceUsed: Int = 1
          override fun readPcm16(dst: ByteArray, dstSamples: Int): Int {
            for (i in 0 until dstSamples) {
              VoiceChatAudioCodec.writeSample16(dst, i, 2500)
            }
            Thread.sleep(5L)
            return dstSamples * 2
          }
          override fun close() {}
        }
      }
    }

    val engine = VoiceChatAudioEngine(fakeBackend)
    val tokenHex = VoiceChatLanCoordinator.deriveRoomTokenHex("r", "eng2", "")
    engine.start(
      roomTokenHex = tokenHex,
      selfPeerId = 2,
      preferredMicId = -1,
      micGain = 1.0f,
      micMuted = false,
      deafened = false,
      visualizerEnabled = true,
      callbacks = object : VoiceChatAudioEngine.Callbacks {
        override fun onOutboundAudioPacket(packetBytes: ByteArray, rmsDb: Float) {}
        override fun onLocalMicTelemetry(peakDb: Float, rmsDb: Float, snapshot: com.example.audio.VisualizerSnapshot?) {
          telemetryCount.incrementAndGet()
        }
        override fun onEngineWarning(message: String) {}
      }
    )

    Thread.sleep(220L)
    val startStopMs = System.currentTimeMillis()
    engine.stop()
    val stopDurationMs = System.currentTimeMillis() - startStopMs
    assertFalse(engine.isRunning())
    assertTrue("Expected fast engine stop (< 450 ms), took $stopDurationMs ms", stopDurationMs < 450L)
    // 220ms at 65ms interval (~3-4 ticks) + 1 final reset tick in stop() -> well below 44 unthrottled ticks
    assertTrue("Expected throttled telemetry <= 10 calls, got ${telemetryCount.get()}", telemetryCount.get() <= 10)
  }

  @Test
  fun `parsePhoneMicQrPayload parses uri ip port transport and rejects invalid inputs`() {
    val uriCfg = com.example.ui.components.parsePhoneMicQrPayload("phonemic://192.168.1.50:5005?t=tcp")
    assertNotNull(uriCfg)
    assertEquals("192.168.1.50", uriCfg!!.ip)
    assertEquals(5005, uriCfg.port)
    assertEquals("TCP", uriCfg.transport)

    val hostPortCfg = com.example.ui.components.parsePhoneMicQrPayload("192.168.42.129:5001")
    assertNotNull(hostPortCfg)
    assertEquals("192.168.42.129", hostPortCfg!!.ip)
    assertEquals(5001, hostPortCfg.port)
    assertEquals("UDP", hostPortCfg.transport)

    val bareIpCfg = com.example.ui.components.parsePhoneMicQrPayload("10.0.0.8")
    assertNotNull(bareIpCfg)
    assertEquals("10.0.0.8", bareIpCfg!!.ip)
    assertEquals(5001, bareIpCfg.port)

    assertNull(com.example.ui.components.parsePhoneMicQrPayload("phonemic://999.1.1.1:5001"))
    assertNull(com.example.ui.components.parsePhoneMicQrPayload("192.168.1.50:99999"))
    assertNull(com.example.ui.components.parsePhoneMicQrPayload("not-a-qr"))
  }

  @Test
  @Config(qualifiers = "w840dp-h411dp")
  fun `landscape active voice chat room renders compact header above side-by-side controls and devices`() {
    val app = ApplicationProvider.getApplicationContext<Application>()
    Shadows.shadowOf(app).grantPermissions(Manifest.permission.RECORD_AUDIO)
    app.getSharedPreferences(PhoneMicViewModel.PREFS_NAME, Context.MODE_PRIVATE).edit().clear().commit()
    val vm = PhoneMicViewModel(app)

    composeTestRule.setContent {
      val uiState by vm.uiState.collectAsState()
      PhoneMicTheme(
        isDarkMode = uiState.isDarkMode,
        oledBlackEnabled = uiState.oledBlackEnabled,
        paletteStyle = uiState.paletteStyle,
        customThemeColorArgb = uiState.customThemeColorArgb
      ) {
        PhoneMicScreen(viewModel = vm)
      }
    }
    composeTestRule.waitForIdle()

    composeTestRule.onNodeWithTag("nav_tab_voice_chat").performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("vc_mode_make").performScrollTo().performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("vc_create_room_button").performScrollTo().performClick()
    composeTestRule.waitForIdle()

    composeTestRule.onNodeWithTag("vc_active_room_card").assertIsDisplayed()
    composeTestRule.onNodeWithTag("vc_room_horizontal_split").assertIsDisplayed()
    val headerBounds = composeTestRule.onNodeWithTag("vc_active_room_card").fetchSemanticsNode().boundsInRoot
    val controlsBounds = composeTestRule.onNodeWithTag("vc_controls_card").fetchSemanticsNode().boundsInRoot
    val participantsBounds = composeTestRule.onNodeWithTag("vc_participants_card").fetchSemanticsNode().boundsInRoot
    assertTrue("Expected compact header above controls", headerBounds.bottom <= controlsBounds.top + 2f)
    assertTrue("Expected controls left of participants in landscape", controlsBounds.right <= participantsBounds.left + 2f)
  }

  @Test
  @Config(qualifiers = "w411dp-h840dp")
  fun `voice chat displays Android Linux Windows and Termux platform badges and syncs platform wire field`(): Unit = runBlocking {
    assertEquals(com.example.ui.voicechat.VoiceChatPlatform.ANDROID, com.example.ui.voicechat.VoiceChatPlatform.fromWire("android", "PC"))
    assertEquals(com.example.ui.voicechat.VoiceChatPlatform.LINUX, com.example.ui.voicechat.VoiceChatPlatform.fromWire("linux", "Ubuntu"))
    assertEquals(com.example.ui.voicechat.VoiceChatPlatform.WINDOWS, com.example.ui.voicechat.VoiceChatPlatform.fromWire("windows", "ThinkPad"))
    assertEquals(com.example.ui.voicechat.VoiceChatPlatform.TERMUX, com.example.ui.voicechat.VoiceChatPlatform.fromWire("termux", "SM-A107F"))
    assertEquals(com.example.ui.voicechat.VoiceChatPlatform.LINUX, com.example.ui.voicechat.VoiceChatPlatform.fromWire(null, "Arch Linux Box"))

    // Verify wire protocol exchanges hostPlatform and peer platform over loopback
    val freePort = DatagramSocket(0).use { it.localPort }
    val hostCoord = VoiceChatLanCoordinator()
    val cliCoord = VoiceChatLanCoordinator()
    val cb = object : VoiceChatLanCoordinator.SessionCallbacks {
      override fun onPeersUpdated(peers: List<VoiceChatPeer>, activeSpeakerName: String) {}
      override fun onRoomClosed(reason: String) {}
      override fun onHostBindingNotice(boundPort: Int?, localIp: String) {}
    }
    try {
      hostCoord.startHosting("r-plat", "plat-room", "", true, freePort, "Host", "Pixel 8", cb)
      delay(120L)
      val rooms = cliCoord.discoverRooms(port = freePort, explicitHost = "127.0.0.1", roomNameFilter = "", timeoutMs = 400L)
      assertEquals(1, rooms.size)
      assertEquals(com.example.ui.voicechat.VoiceChatPlatform.ANDROID, rooms[0].hostPlatform)
      val joined = cliCoord.joinRoom(rooms[0], "plat-room", "", "127.0.0.1", freePort, "Joiner", "Pixel 7", cb) as VoiceChatLanCoordinator.JoinOutcome.Success
      assertTrue(joined.peers.all { it.platform == com.example.ui.voicechat.VoiceChatPlatform.ANDROID })
    } finally {
      cliCoord.shutdown()
      hostCoord.shutdown()
    }

    // Verify VoiceChatScreen renders Android, Linux, Windows, and Termux badges on both discovered rooms and peers
    val app = ApplicationProvider.getApplicationContext<Application>()
    Shadows.shadowOf(app).grantPermissions(Manifest.permission.RECORD_AUDIO)
    app.getSharedPreferences(PhoneMicViewModel.PREFS_NAME, Context.MODE_PRIVATE).edit().clear().commit()
    val vm = PhoneMicViewModel(app)
    vm.setDiscoveredRoomsForTest(
      listOf(
        VoiceChatDiscoveredRoom("rm_win", "win-studio", false, "n1", "WinHost", "ThinkPad", "127.0.0.1", 5002, 2, 4, com.example.ui.voicechat.VoiceChatPlatform.WINDOWS),
        VoiceChatDiscoveredRoom("rm_tmx", "termux-lab", false, "n2", "TmxHost", "Galaxy A10s", "127.0.0.1", 5003, 1, 6, com.example.ui.voicechat.VoiceChatPlatform.TERMUX)
      )
    )

    composeTestRule.setContent {
      val uiState by vm.uiState.collectAsState()
      PhoneMicTheme(
        isDarkMode = uiState.isDarkMode,
        oledBlackEnabled = uiState.oledBlackEnabled,
        paletteStyle = uiState.paletteStyle,
        customThemeColorArgb = uiState.customThemeColorArgb
      ) {
        PhoneMicScreen(viewModel = vm)
      }
    }
    composeTestRule.waitForIdle()

    composeTestRule.onNodeWithTag("nav_tab_voice_chat").performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("vc_room_item_rm_win").performScrollTo().assertIsDisplayed()
    composeTestRule.onNodeWithTag("vc_room_host_platform_rm_win", useUnmergedTree = true).assertIsDisplayed()
    composeTestRule.onNodeWithTag("vc_room_item_rm_tmx").performScrollTo().assertIsDisplayed()
    composeTestRule.onNodeWithTag("vc_room_host_platform_rm_tmx", useUnmergedTree = true).assertIsDisplayed()

    composeTestRule.onNodeWithTag("vc_mode_make").performScrollTo().performClick()
    composeTestRule.waitForIdle()
    composeTestRule.onNodeWithTag("vc_create_room_button").performScrollTo().performClick()
    composeTestRule.waitForIdle()

    vm.setVoiceChatPeersForTest(
      listOf(
        VoiceChatPeer(1, "DroidHost", "Pixel 8", "192.168.1.10", isHost = true, isSelf = true, platform = com.example.ui.voicechat.VoiceChatPlatform.ANDROID),
        VoiceChatPeer(2, "LinuxPeer", "Ubuntu PC", "192.168.1.11", platform = com.example.ui.voicechat.VoiceChatPlatform.LINUX),
        VoiceChatPeer(3, "WinPeer", "Windows 11", "192.168.1.12", platform = com.example.ui.voicechat.VoiceChatPlatform.WINDOWS),
        VoiceChatPeer(4, "TermuxPeer", "SM-A107F", "192.168.1.13", platform = com.example.ui.voicechat.VoiceChatPlatform.TERMUX)
      )
    )
    composeTestRule.waitForIdle()

    composeTestRule.onNodeWithTag("vc_peer_platform_1").performScrollTo().assertIsDisplayed()
    composeTestRule.onNodeWithTag("vc_peer_platform_2").performScrollTo().assertIsDisplayed()
    composeTestRule.onNodeWithTag("vc_peer_platform_3").performScrollTo().assertIsDisplayed()
    composeTestRule.onNodeWithTag("vc_peer_platform_4").performScrollTo().assertIsDisplayed()
  }
}
