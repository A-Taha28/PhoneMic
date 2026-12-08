package com.example.ui.components

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.BatteryAlert
import androidx.compose.material.icons.filled.ElectricBolt
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedCard
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.example.DeviceProfile
import com.example.ui.theme.PhoneMicTheme

@Composable
fun BatteryOptimizationBanner(
    isIgnored: Boolean,
    onDismissOrGranted: () -> Unit,
    modifier: Modifier = Modifier
) {
    val context = LocalContext.current
    val colors = PhoneMicTheme.colors
    val isPocoOrXiaomi = DeviceProfile.isXiaomiOrPoco

    AnimatedVisibility(visible = !isIgnored, modifier = modifier) {
        OutlinedCard(
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(14.dp),
            colors = CardDefaults.outlinedCardColors(
                containerColor = colors.statusWarning.copy(alpha = 0.12f)
            ),
            border = BorderStroke(1.dp, colors.statusWarning.copy(alpha = 0.5f))
        ) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(12.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp)
            ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                Icon(
                    imageVector = if (isPocoOrXiaomi) Icons.Default.ElectricBolt else Icons.Default.BatteryAlert,
                    contentDescription = null,
                    tint = colors.statusWarning,
                    modifier = Modifier.size(24.dp)
                )

                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = if (DeviceProfile.isPocoX6Pro) {
                            "POCO X6 Pro 5G • HyperOS Background Guard"
                        } else if (isPocoOrXiaomi) {
                            "Xiaomi / POCO • HyperOS Background Guard"
                        } else if (DeviceProfile.isGalaxyJ5) {
                            "Samsung Galaxy J5 • Battery Guard"
                        } else if (DeviceProfile.isGalaxyA10s) {
                            "Samsung Galaxy A10s • Device Care Guard"
                        } else if (DeviceProfile.isSamsung) {
                            "Samsung • Device Care Background Guard"
                        } else {
                            "Background Streaming Protection"
                        },
                        color = colors.textPrimary,
                        fontSize = 12.sp,
                        fontWeight = FontWeight.Bold
                    )
                    Text(
                        text = if (isPocoOrXiaomi) {
                            "HyperOS restricts background apps when screen locks. Allow battery exemption, set Battery Saver to 'No restrictions', and enable 'Autostart'."
                        } else if (DeviceProfile.isSamsung) {
                            "Samsung Device Care can pause background audio when screen locks. Allow exemption so microphone streams continuously."
                        } else {
                            "Prevent Android Doze from cutting Wi-Fi audio when screen locks."
                        },
                        color = colors.textSecondary,
                        fontSize = 11.sp,
                        lineHeight = 14.5.sp
                    )
                }
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Button(
                    onClick = {
                        requestBatteryExemption(context)
                        onDismissOrGranted()
                    },
                    shape = RoundedCornerShape(8.dp),
                    modifier = Modifier.height(48.dp),
                    colors = ButtonDefaults.buttonColors(
                        containerColor = colors.statusWarning,
                        contentColor = if (colors.isDark) Color.Black else Color.White
                    ),
                    elevation = ButtonDefaults.buttonElevation(0.dp, 0.dp, 0.dp)
                ) {
                    Text("Allow Doze Exemption", fontSize = 11.sp, fontWeight = FontWeight.Bold)
                }

                if (isPocoOrXiaomi) {
                    OutlinedButton(
                        onClick = { DeviceProfile.openHyperOsSettings(context) },
                        shape = RoundedCornerShape(8.dp),
                        modifier = Modifier.height(48.dp),
                        colors = ButtonDefaults.outlinedButtonColors(contentColor = colors.accent),
                        border = BorderStroke(1.dp, colors.accent.copy(alpha = 0.6f))
                    ) {
                        Icon(imageVector = Icons.Default.Settings, contentDescription = null, modifier = Modifier.size(14.dp))
                        Spacer(modifier = Modifier.width(4.dp))
                        Text("HyperOS Info", fontSize = 11.sp, fontWeight = FontWeight.SemiBold)
                    }
                } else if (DeviceProfile.isSamsung) {
                    OutlinedButton(
                        onClick = { DeviceProfile.openSamsungBatterySettings(context) },
                        shape = RoundedCornerShape(8.dp),
                        modifier = Modifier.height(48.dp),
                        colors = ButtonDefaults.outlinedButtonColors(contentColor = colors.accent),
                        border = BorderStroke(1.dp, colors.accent.copy(alpha = 0.6f))
                    ) {
                        Icon(imageVector = Icons.Default.Settings, contentDescription = null, modifier = Modifier.size(14.dp))
                        Spacer(modifier = Modifier.width(4.dp))
                        Text("Device Care", fontSize = 11.sp, fontWeight = FontWeight.SemiBold)
                    }
                }
            }
        }
        }
    }
}

private fun requestBatteryExemption(context: Context) {
    try {
        val intent = Intent(
            Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
            Uri.parse("package:" + context.packageName)
        ).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        context.startActivity(intent)
    } catch (_: Exception) {
        try {
            val fallback = Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            context.startActivity(fallback)
        } catch (_: Exception) {}
    }
}
