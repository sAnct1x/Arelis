package app.arelis

import android.content.Context
import java.util.UUID

class Prefs(context: Context) {
    private val sp = context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    var baseUrl: String
        get() = sp.getString(KEY_URL, "")?.trim().orEmpty()
        set(value) = sp.edit().putString(KEY_URL, value.trim().trimEnd('/')).apply()

    var token: String
        get() = sp.getString(KEY_TOKEN, "")?.trim().orEmpty()
        set(value) = sp.edit().putString(KEY_TOKEN, value.trim()).apply()

    var instanceId: String
        get() = sp.getString(KEY_INSTANCE, "")?.trim().orEmpty()
        set(value) = sp.edit().putString(KEY_INSTANCE, value.trim()).apply()

    var deviceKey: String
        get() {
            val existing = sp.getString(KEY_DEVICE, "")?.trim().orEmpty()
            if (existing.isNotEmpty()) return existing
            val minted = UUID.randomUUID().toString().replace("-", "")
            sp.edit().putString(KEY_DEVICE, minted).apply()
            return minted
        }
        set(value) = sp.edit().putString(KEY_DEVICE, value.trim()).apply()

    var listenPort: Int
        get() = sp.getInt(KEY_PORT, 8080)
        set(value) = sp.edit().putInt(KEY_PORT, value).apply()

    var listenUrl: String
        get() = sp.getString(KEY_LISTEN, "")?.trim().orEmpty()
        set(value) = sp.edit().putString(KEY_LISTEN, value.trim().trimEnd('/')).apply()

    var relayUrl: String
        get() = sp.getString(KEY_RELAY, "")?.trim().orEmpty()
        set(value) = sp.edit().putString(KEY_RELAY, value.trim().trimEnd('/')).apply()

    var lanUrls: List<String>
        get() = (sp.getString(KEY_URLS, "") ?: "")
            .split('\n')
            .map { it.trim().trimEnd('/') }
            .filter { it.isNotEmpty() }
        set(value) = sp.edit().putString(
            KEY_URLS,
            value.map { it.trim().trimEnd('/') }.filter { it.isNotEmpty() }.distinct().joinToString("\n"),
        ).apply()

    var ingestPort: Int
        get() = sp.getInt(KEY_INGEST_PORT, 0)
        set(value) = sp.edit().putInt(KEY_INGEST_PORT, value).apply()

    var paired: Boolean
        get() = sp.getBoolean(KEY_PAIRED, false)
        set(value) = sp.edit().putBoolean(KEY_PAIRED, value).apply()

    var enabled: Boolean
        get() = sp.getBoolean(KEY_ENABLED, true)
        set(value) = sp.edit().putBoolean(KEY_ENABLED, value).apply()

    val readyToTalk: Boolean
        get() = readyToTalk(baseUrl, token)

    /** User tapped Later on the offline-brain card. Still installable from Talk. */
    var gemmaLater: Boolean
        get() = sp.getBoolean(KEY_GEMMA_LATER, false)
        set(value) = sp.edit().putBoolean(KEY_GEMMA_LATER, value).apply()

    /** User chose Wait for Wi-Fi. Start the download when Wi-Fi shows up. */
    var gemmaWaitWifi: Boolean
        get() = sp.getBoolean(KEY_GEMMA_WAIT, false)
        set(value) = sp.edit().putBoolean(KEY_GEMMA_WAIT, value).apply()

    /** Conversation this phone is sitting in. Not the PC's open seat. */
    var focusChat: String
        get() = sp.getString(KEY_FOCUS, "")?.trim().orEmpty()
        set(value) = sp.edit().putString(KEY_FOCUS, value.trim()).apply()

    /** Local calendar day this phone last sat in a talk seat (`YYYY-MM-DD`). */
    var lastTalkDay: String
        get() = sp.getString(KEY_TALK_DAY, "")?.trim().orEmpty()
        set(value) = sp.edit().putString(KEY_TALK_DAY, value.trim()).apply()

    /** Short code: en, zh, fr, ja, ko, es. English is the default. */
    var talkLanguage: String
        get() = TalkLanguage.normalize(sp.getString(KEY_LANG, TalkLanguage.DEFAULT).orEmpty())
        set(value) = sp.edit().putString(KEY_LANG, TalkLanguage.normalize(value)).apply()

    /** system, sodium, filament, or night. Empty means follow the phone. */
    var theme: String
        get() = DeskThemes.normalize(sp.getString(KEY_THEME, DeskThemes.FOLLOW))
        set(value) = sp.edit().putString(KEY_THEME, DeskThemes.normalize(value)).apply()

    /** House versionCode the user dismissed with Later. */
    var companionLaterCode: Int
        get() = sp.getInt(KEY_APP_LATER, 0)
        set(value) = sp.edit().putInt(KEY_APP_LATER, value).apply()

    /** Tailscale / WireGuard / VPN URL for the house outside LAN Wi-Fi. */
    var remoteUrl: String
        get() = sp.getString(KEY_REMOTE_URL, "")?.trim()?.trimEnd('/').orEmpty()
        set(value) = sp.edit().putString(KEY_REMOTE_URL, ArelisClient.normalizeBaseUrl(value)).apply()

    /** Mirrored active memory facts for offline Gemma turns (max 24). */
    var cachedFacts: List<String>
        get() = (sp.getString(KEY_CACHED_FACTS, "") ?: "")
            .split('\n')
            .map { it.trim() }
            .filter { it.isNotEmpty() }
            .take(24)
        set(value) = sp.edit().putString(
            KEY_CACHED_FACTS,
            value.map { it.replace('\n', ' ').trim() }.filter { it.isNotEmpty() }.distinct().take(24).joinToString("\n"),
        ).apply()

    companion object {
        private const val PREFS = "arelis"
        private const val KEY_URL = "base_url"
        private const val KEY_TOKEN = "token"
        private const val KEY_INSTANCE = "instance"
        private const val KEY_DEVICE = "device_key"
        private const val KEY_PORT = "listen_port"
        private const val KEY_LISTEN = "listen_url"
        private const val KEY_RELAY = "relay_url"
        private const val KEY_URLS = "lan_urls"
        private const val KEY_INGEST_PORT = "ingest_port"
        private const val KEY_PAIRED = "paired"
        private const val KEY_ENABLED = "enabled"
        private const val KEY_GEMMA_LATER = "gemma_later"
        private const val KEY_GEMMA_WAIT = "gemma_wait_wifi"
        private const val KEY_FOCUS = "focus_chat"
        private const val KEY_TALK_DAY = "last_talk_day"
        private const val KEY_LANG = "talk_language"
        private const val KEY_THEME = "theme"
        private const val KEY_APP_LATER = "companion_later_code"
        private const val KEY_REMOTE_URL = "remote_url"
        private const val KEY_CACHED_FACTS = "cached_facts"
    }
}
