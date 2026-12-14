package app.arelis

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/** Pairing and texts are once. Chat stays the home screen. */
@Composable
fun SettingsScreen(
    paired: Boolean,
    language: String,
    theme: String,
    phoneName: String,
    phoneCode: Int,
    houseName: String,
    arelisVersion: String,
    compatNote: String,
    remoteUrl: String = "",
    remoteTestNote: String = "",
    gemmaReady: Boolean = false,
    gemmaSizeText: String = "",
    cachedFactCount: Int = 0,
    onBack: () -> Unit,
    onPair: () -> Unit,
    onTexts: () -> Unit,
    onMemory: () -> Unit = {},
    onLanguage: (String) -> Unit,
    onTheme: (String) -> Unit,
    onRemoteUrlChange: (String) -> Unit = {},
    onTestRemote: () -> Unit = {},
    onCheckUpdate: () -> Unit = {},
    onRemoveGemma: () -> Unit = {},
    onInstallGemma: () -> Unit = {},
) {
    EmberScreen {
        ScreenTop(title = "settings", onBack = onBack, backLabel = "← talk")
        Spacer(Modifier.height(Ember.gap))
        Column(Modifier.weight(1f).verticalScroll(rememberScrollState())) {
            Text(
                "Chat is home. Pairing and texts are one-time setup.",
                color = Campfire.dim,
                fontSize = 14.sp,
            )
            Spacer(Modifier.height(Ember.gap))
            GlassCard(onClick = onPair, modifier = Modifier.fillMaxWidth()) {
                Text(
                    "pairing",
                    color = Campfire.accent,
                    fontSize = 11.sp,
                    letterSpacing = 1.8.sp,
                    fontWeight = FontWeight.SemiBold,
                )
                Spacer(Modifier.height(6.dp))
                Text(
                    if (paired) "linked to this house" else "not linked yet",
                    color = Campfire.text,
                    fontWeight = FontWeight.Medium,
                    fontSize = 17.sp,
                )
                Spacer(Modifier.height(4.dp))
                Text(
                    if (paired) {
                        "The phone finds this PC on the LAN after Wi-Fi or DHCP moves. Scan only for a different PC."
                    } else {
                        "Scan the QR on the PC. Same Wi-Fi. Once."
                    },
                    color = Campfire.dim,
                    fontSize = 13.sp,
                    lineHeight = 18.sp,
                )
            }
            Spacer(Modifier.height(Ember.gap))
            GlassCard(modifier = Modifier.fillMaxWidth()) {
                Text(
                    "remote house (tailscale / vpn)",
                    color = Campfire.accent,
                    fontSize = 11.sp,
                    letterSpacing = 1.8.sp,
                    fontWeight = FontWeight.SemiBold,
                )
                Spacer(Modifier.height(6.dp))
                Text(
                    "Optional fallback when you leave home Wi-Fi so you keep Qwen4, files, and tools over 5G.",
                    color = Campfire.dim,
                    fontSize = 13.sp,
                    lineHeight = 18.sp,
                )
                Spacer(Modifier.height(10.dp))
                BasicTextField(
                    value = remoteUrl,
                    onValueChange = onRemoteUrlChange,
                    singleLine = true,
                    textStyle = TextStyle(color = Campfire.text, fontSize = 14.sp),
                    cursorBrush = SolidColor(Campfire.accent),
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(EmberShapeTight)
                        .background(Campfire.well)
                        .border(1.dp, Campfire.rim, EmberShapeTight)
                        .padding(horizontal = 12.dp, vertical = 10.dp),
                    decorationBox = { inner ->
                        if (remoteUrl.isEmpty()) {
                            Text("http://100.x.y.z:8765", color = Campfire.coal, fontSize = 14.sp)
                        }
                        inner()
                    },
                )
                Spacer(Modifier.height(8.dp))
                Row(
                    Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    GhostLink("test remote", onTestRemote)
                    if (remoteUrl.isNotBlank()) {
                        GhostLink("clear", { onRemoteUrlChange("") })
                    }
                }
                if (remoteTestNote.isNotBlank()) {
                    Spacer(Modifier.height(4.dp))
                    Text(remoteTestNote, color = Campfire.hint, fontSize = 12.sp)
                }
            }
            Spacer(Modifier.height(Ember.gap))
            GlassCard(onClick = onMemory, modifier = Modifier.fillMaxWidth()) {
                Text(
                    "memory",
                    color = Campfire.accent,
                    fontSize = 11.sp,
                    letterSpacing = 1.8.sp,
                    fontWeight = FontWeight.SemiBold,
                )
                Spacer(Modifier.height(6.dp))
                Text(
                    if (cachedFactCount > 0) "$cachedFactCount mirrored facts" else "view active facts",
                    color = Campfire.text,
                    fontWeight = FontWeight.Medium,
                    fontSize = 17.sp,
                )
                Spacer(Modifier.height(4.dp))
                Text(
                    "Inspect or edit durable facts, mirrored to Gemma when the house is away.",
                    color = Campfire.dim,
                    fontSize = 13.sp,
                    lineHeight = 18.sp,
                )
            }
            Spacer(Modifier.height(Ember.gap))
            GlassCard(modifier = Modifier.fillMaxWidth()) {
                Text(
                    "offline brain",
                    color = Campfire.accent,
                    fontSize = 11.sp,
                    letterSpacing = 1.8.sp,
                    fontWeight = FontWeight.SemiBold,
                )
                Spacer(Modifier.height(6.dp))
                Text(
                    if (gemmaReady) "Gemma 4 E2B installed${if (gemmaSizeText.isNotBlank()) " ($gemmaSizeText)" else ""}" else "Not installed",
                    color = Campfire.text,
                    fontWeight = FontWeight.Medium,
                    fontSize = 17.sp,
                )
                Spacer(Modifier.height(4.dp))
                Text(
                    "Typed LiteRT-LM fallback when both LAN and remote house are unreachable.",
                    color = Campfire.dim,
                    fontSize = 13.sp,
                    lineHeight = 18.sp,
                )
                Spacer(Modifier.height(8.dp))
                if (gemmaReady) {
                    GhostLink("remove offline model", onRemoveGemma)
                } else {
                    GhostLink("install offline model (~2.6 GB)", onInstallGemma)
                }
            }
            Spacer(Modifier.height(Ember.gap))
            GlassCard(modifier = Modifier.fillMaxWidth()) {
                Text(
                    "language",
                    color = Campfire.accent,
                    fontSize = 11.sp,
                    letterSpacing = 1.8.sp,
                    fontWeight = FontWeight.SemiBold,
                )
                Spacer(Modifier.height(6.dp))
                Text(
                    TalkLanguage.of(language).label,
                    color = Campfire.text,
                    fontWeight = FontWeight.Medium,
                    fontSize = 17.sp,
                )
                Spacer(Modifier.height(4.dp))
                Text(
                    "Replies, the keyboard, and dictate follow this. Voice in other languages comes later.",
                    color = Campfire.dim,
                    fontSize = 13.sp,
                    lineHeight = 18.sp,
                )
                Spacer(Modifier.height(10.dp))
                TalkLanguage.all.forEach { lang ->
                    val selected = lang.code == TalkLanguage.normalize(language)
                    Row(
                        Modifier
                            .fillMaxWidth()
                            .clip(EmberShapeTight)
                            .clickable { onLanguage(lang.code) }
                            .padding(vertical = 10.dp, horizontal = 4.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            lang.label,
                            color = Campfire.text,
                            fontSize = 16.sp,
                            modifier = Modifier.weight(1f),
                        )
                        if (selected) {
                            Text("selected", color = Campfire.accent, fontSize = 12.sp)
                        }
                    }
                }
            }
            Spacer(Modifier.height(Ember.gap))
            GlassCard(modifier = Modifier.fillMaxWidth()) {
                Text(
                    "theme",
                    color = Campfire.accent,
                    fontSize = 11.sp,
                    letterSpacing = 1.8.sp,
                    fontWeight = FontWeight.SemiBold,
                )
                Spacer(Modifier.height(6.dp))
                Text(
                    DeskThemes.label(theme),
                    color = Campfire.text,
                    fontWeight = FontWeight.Medium,
                    fontSize = 17.sp,
                )
                Spacer(Modifier.height(4.dp))
                Text(
                    "Follow system, or keep one look.",
                    color = Campfire.dim,
                    fontSize = 13.sp,
                    lineHeight = 18.sp,
                )
                Spacer(Modifier.height(10.dp))
                DeskThemes.menu.forEach { choice ->
                    val selected = DeskThemes.normalize(theme) == choice.id
                    Row(
                        Modifier
                            .fillMaxWidth()
                            .clip(EmberShapeTight)
                            .clickable { onTheme(choice.id) }
                            .padding(vertical = 10.dp, horizontal = 4.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            choice.label,
                            color = Campfire.text,
                            fontSize = 16.sp,
                            modifier = Modifier.weight(1f),
                        )
                        if (selected) {
                            Text("selected", color = Campfire.accent, fontSize = 12.sp)
                        }
                    }
                }
            }
            Spacer(Modifier.height(Ember.gap))
            GlassCard(modifier = Modifier.fillMaxWidth()) {
                Text(
                    "versions",
                    color = Campfire.accent,
                    fontSize = 11.sp,
                    letterSpacing = 1.8.sp,
                    fontWeight = FontWeight.SemiBold,
                )
                Spacer(Modifier.height(6.dp))
                Text(
                    "this phone $phoneName ($phoneCode)",
                    color = Campfire.text,
                    fontWeight = FontWeight.Medium,
                    fontSize = 17.sp,
                )
                Spacer(Modifier.height(4.dp))
                Text(
                    buildString {
                        if (arelisVersion.isNotBlank()) {
                            append("Arelis $arelisVersion on the PC")
                        } else {
                            append("Arelis version unknown until the house answers")
                        }
                        if (houseName.isNotBlank()) {
                            append(". Companion APK there: $houseName")
                        }
                    },
                    color = Campfire.dim,
                    fontSize = 13.sp,
                    lineHeight = 18.sp,
                )
                if (compatNote.isNotBlank()) {
                    Spacer(Modifier.height(8.dp))
                    Text(
                        compatNote,
                        color = Campfire.text,
                        fontSize = 13.sp,
                        lineHeight = 18.sp,
                    )
                }
                Spacer(Modifier.height(8.dp))
                GhostLink("check for update", onCheckUpdate)
            }
            Spacer(Modifier.height(Ember.gap))
            GlassCard(onClick = onTexts, modifier = Modifier.fillMaxWidth()) {
                Text(
                    "texts",
                    color = Campfire.accent,
                    fontSize = 11.sp,
                    letterSpacing = 1.8.sp,
                    fontWeight = FontWeight.SemiBold,
                )
                Spacer(Modifier.height(6.dp))
                Text("optional radio", color = Campfire.text, fontWeight = FontWeight.Medium, fontSize = 17.sp)
                Spacer(Modifier.height(4.dp))
                Text(
                    "Google Messages stays your messenger. Skip this if you only talk to her.",
                    color = Campfire.dim,
                    fontSize = 13.sp,
                    lineHeight = 18.sp,
                )
            }
            Spacer(Modifier.height(Ember.gap))
            GlassCard(modifier = Modifier.fillMaxWidth()) {
                Text(
                    "remote house (tailscale / vpn)",
                    color = Campfire.accent,
                    fontSize = 11.sp,
                    letterSpacing = 1.8.sp,
                    fontWeight = FontWeight.SemiBold,
                )
                Spacer(Modifier.height(6.dp))
                Text(
                    "Optional fallback when you leave home Wi-Fi so you keep Qwen4, files, and tools over 5G.",
                    color = Campfire.dim,
                    fontSize = 13.sp,
                    lineHeight = 18.sp,
                )
                Spacer(Modifier.height(10.dp))
                BasicTextField(
                    value = remoteUrl,
                    onValueChange = onRemoteUrlChange,
                    singleLine = true,
                    textStyle = TextStyle(color = Campfire.text, fontSize = 14.sp),
                    cursorBrush = SolidColor(Campfire.accent),
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(EmberShapeTight)
                        .background(Campfire.well)
                        .border(1.dp, Campfire.rim, EmberShapeTight)
                        .padding(horizontal = 12.dp, vertical = 10.dp),
                    decorationBox = { inner ->
                        if (remoteUrl.isEmpty()) {
                            Text("http://100.x.y.z:8765", color = Campfire.coal, fontSize = 14.sp)
                        }
                        inner()
                    },
                )
                Spacer(Modifier.height(8.dp))
                Row(
                    Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    GhostLink("test remote", onTestRemote)
                    if (remoteUrl.isNotBlank()) {
                        GhostLink("clear", { onRemoteUrlChange("") })
                    }
                }
                if (remoteTestNote.isNotBlank()) {
                    Spacer(Modifier.height(4.dp))
                    Text(remoteTestNote, color = Campfire.hint, fontSize = 12.sp)
                }
            }
            Spacer(Modifier.height(Ember.gap))
            GlassCard(onClick = onMemory, modifier = Modifier.fillMaxWidth()) {
                Text(
                    "memory",
                    color = Campfire.accent,
                    fontSize = 11.sp,
                    letterSpacing = 1.8.sp,
                    fontWeight = FontWeight.SemiBold,
                )
                Spacer(Modifier.height(6.dp))
                Text(
                    if (cachedFactCount > 0) "$cachedFactCount mirrored facts" else "view active facts",
                    color = Campfire.text,
                    fontWeight = FontWeight.Medium,
                    fontSize = 17.sp,
                )
                Spacer(Modifier.height(4.dp))
                Text(
                    "Inspect or edit durable facts, mirrored to Gemma when the house is away.",
                    color = Campfire.dim,
                    fontSize = 13.sp,
                    lineHeight = 18.sp,
                )
            }
            Spacer(Modifier.height(Ember.gap))
            GlassCard(modifier = Modifier.fillMaxWidth()) {
                Text(
                    "offline brain",
                    color = Campfire.accent,
                    fontSize = 11.sp,
                    letterSpacing = 1.8.sp,
                    fontWeight = FontWeight.SemiBold,
                )
                Spacer(Modifier.height(6.dp))
                Text(
                    if (gemmaReady) "Gemma 4 E2B installed${if (gemmaSizeText.isNotBlank()) " ($gemmaSizeText)" else ""}" else "Not installed",
                    color = Campfire.text,
                    fontWeight = FontWeight.Medium,
                    fontSize = 17.sp,
                )
                Spacer(Modifier.height(4.dp))
                Text(
                    "Typed LiteRT-LM fallback when both LAN and remote house are unreachable.",
                    color = Campfire.dim,
                    fontSize = 13.sp,
                    lineHeight = 18.sp,
                )
                Spacer(Modifier.height(8.dp))
                if (gemmaReady) {
                    GhostLink("remove offline model", onRemoveGemma)
                } else {
                    GhostLink("install offline model (~2.6 GB)", onInstallGemma)
                }
            }
        }
    }
}
