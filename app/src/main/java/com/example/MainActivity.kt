package com.example

import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import com.example.ui.screens.PhoneMicScreen
import com.example.ui.theme.AppPaletteStyle
import com.example.ui.theme.PhoneMicTheme
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch

@Immutable
private data class ThemeConfig(
    val isDarkMode: Boolean,
    val oledBlackEnabled: Boolean,
    val paletteStyle: AppPaletteStyle,
    val customThemeColorArgb: Long
)

class MainActivity : ComponentActivity() {

    private val viewModel: PhoneMicViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()

        // Prevent screen from turning off immediately on launch
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)

        // Sync keepScreenAwake preference with Activity window flag
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                viewModel.uiState
                    .map { it.keepScreenAwake }
                    .distinctUntilChanged()
                    .collect { keepScreenAwake ->
                        if (keepScreenAwake) {
                            window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                        } else {
                            window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                        }
                    }
            }
        }

        setContent {
            val initialUi = viewModel.uiState.value
            val themeConfig by remember(viewModel) {
                viewModel.uiState
                    .map { state ->
                        ThemeConfig(
                            isDarkMode = state.isDarkMode,
                            oledBlackEnabled = state.oledBlackEnabled,
                            paletteStyle = state.paletteStyle,
                            customThemeColorArgb = state.customThemeColorArgb
                        )
                    }
                    .distinctUntilChanged()
            }.collectAsStateWithLifecycle(
                initialValue = ThemeConfig(
                    isDarkMode = initialUi.isDarkMode,
                    oledBlackEnabled = initialUi.oledBlackEnabled,
                    paletteStyle = initialUi.paletteStyle,
                    customThemeColorArgb = initialUi.customThemeColorArgb
                )
            )
            PhoneMicTheme(
                isDarkMode = themeConfig.isDarkMode,
                oledBlackEnabled = themeConfig.oledBlackEnabled,
                paletteStyle = themeConfig.paletteStyle,
                customThemeColorArgb = themeConfig.customThemeColorArgb
            ) {
                PhoneMicScreen(viewModel = viewModel)
            }
        }
    }

    override fun onStart() {
        super.onStart()
        viewModel.bindService(this)
    }

    override fun onResume() {
        super.onResume()
        viewModel.checkBatteryOptimization()
        viewModel.checkPermissions(this)
    }

    override fun onDestroy() {
        super.onDestroy()
        viewModel.unbindService(this)
    }
}
