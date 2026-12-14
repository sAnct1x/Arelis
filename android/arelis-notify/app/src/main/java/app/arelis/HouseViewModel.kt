package app.arelis

import android.app.Application
import android.content.Context
import android.util.Base64
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.Call
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.UUID
import java.util.concurrent.atomic.AtomicBoolean

sealed interface HouseEffect {
    data class Toast(val message: String) : HouseEffect
    data class PauseVoice(val stop: Boolean) : HouseEffect
    data object ResumeVoice : HouseEffect
    data class VoiceLanguage(val bcp47: String) : HouseEffect
    data class SpeakTts(val text: String) : HouseEffect
    data class PlayWav(val bytes: ByteArray) : HouseEffect
    data object StopTts : HouseEffect
    data class InstallApk(val file: File) : HouseEffect
    data class ShareImage(val title: String, val bytes: ByteArray) : HouseEffect
}

class HouseViewModel(application: Application) : AndroidViewModel(application) {
    internal val app: Context = application.applicationContext
    internal val prefs = Prefs(app)
    internal val talkQueue = TalkQueue(app)
    internal val pocket = PocketThread(app)
    internal val gemma = GemmaEngine()

    internal val _state = MutableStateFlow(HouseUiState())
    val uiState: StateFlow<HouseUiState> = _state.asStateFlow()

    internal val _effects = MutableSharedFlow<HouseEffect>(extraBufferCapacity = 24)
    val effects: SharedFlow<HouseEffect> = _effects.asSharedFlow()

    internal val gemmaBusy = AtomicBoolean(false)
    internal val companionBusy = AtomicBoolean(false)
    internal val seenNotices = mutableSetOf<String>()
    internal val wakeSignal = Channel<Unit>(Channel.CONFLATED)

    internal var sseCall: Call? = null
    internal var streamJob: Job? = null
    internal var turnJob: Job? = null
    internal var dismissedConfirmId = ""
    internal var dictateAnchor = ""
    internal var personaCache = ""
    internal var lastHouse = false
    internal var wantFreshSeat = false
    internal var lastCompanionCheckMs = 0L
    internal var lastMemorySyncMs = 0L
    internal var ttsBusy = false

    init {
        val restored = if (!maybeOpenFreshDay()) pocket.lines() else emptyList()
        val initialBubbles = restored.mapIndexed { i, line ->
            ChatBubble(id = "p$i", role = line.role, text = line.text)
        }
        val facts = prefs.cachedFacts
        val gemmaOnDisk = GemmaStore.ready(app)
        _state.update {
            it.copy(
                screen = if (prefs.paired) "talk" else "pair",
                paired = prefs.paired,
                mode = if (prefs.paired) HouseMode.Connecting else HouseMode.Pairing,
                bubbles = initialBubbles,
                gemmaReady = gemmaOnDisk,
                gemmaSizeText = formatBytes(GemmaStore.sizeBytes(app)),
                gemmaInstall = GemmaInstall(
                    ready = gemmaOnDisk,
                    later = prefs.gemmaLater,
                    waitWifi = prefs.gemmaWaitWifi,
                    onWifi = onWifi(app),
                ),
                talkLanguage = prefs.talkLanguage,
                themeChoice = prefs.theme,
                remoteUrl = prefs.remoteUrl,
                cachedFactCount = facts.size,
                grants = grantState(app),
            )
        }
        if (prefs.paired) ensureStreamRunning()
    }

    fun onForeground() {
        maybeOpenFreshDay()
        refreshGrantsAndPairing()
        applyGemma(GemmaEvent.WifiAppeared)
        lastCompanionCheckMs = 0L
        wakeStream()
    }

    fun onNetworkChanged() {
        applyGemma(GemmaEvent.WifiAppeared)
        wakeStream()
    }

    fun onTtsBusyChanged(busy: Boolean) {
        ttsBusy = busy
        val s = _state.value
        if (!busy && s.voiceMode == "conversation" && s.allow == null && !s.busy) {
            emitEffect(HouseEffect.ResumeVoice)
        }
    }

    fun emitEffect(effect: HouseEffect) {
        _effects.tryEmit(effect)
    }

    fun client(): ArelisClient? =
        if (prefs.readyToTalk) ArelisClient.fromPrefs(prefs) else null

    fun refreshGrantsAndPairing() {
        val grants = grantState(app)
        val isPaired = prefs.paired
        val headline = when {
            isPaired -> "linked. talk."
            prefs.readyToTalk -> "This phone already has the house. Scan only for a different PC."
            else -> "Open Settings → Notify on the PC and scan the QR. Once."
        }
        _state.update { s ->
            val nextScreen = if (isPaired && s.screen == "pair" && !s.pairFromSettings) "talk" else s.screen
            s.copy(
                grants = grants,
                paired = isPaired,
                headline = headline,
                screen = nextScreen,
            )
        }
        if (isPaired) ensureStreamRunning() else stopStream()
    }

    fun ensureStreamRunning() {
        if (streamJob?.isActive == true || !prefs.paired) return
        streamJob = viewModelScope.launch(Dispatchers.IO) {
            var backoffMs = 1_500L
            while (prefs.paired) {
                try {
                    flushSync()
                    maybeRefreshCompanion()
                    adoptFocus()
                    val c = client() ?: break
                    val connected = AtomicBoolean(false)
                    try {
                        c.streamEvents(
                            prefs.focusChat,
                            onCall = { sseCall = it },
                            onEvent = { ev, data ->
                                if (!connected.getAndSet(true)) backoffMs = 1_500L
                                handleSseEvent(ev, data, c.lastRoute)
                            },
                        )
                    } finally {
                        sseCall = null
                    }
                    maybeRefreshMemorySilently()
                    if (connected.get()) backoffMs = 1_500L
                } catch (_: CancellationException) {
                    break
                } catch (_: Exception) {
                    val found = runCatching { HouseReach.findHouse(app, prefs) }.getOrNull()
                    if (found != null && found != prefs.baseUrl) {
                        HouseReach.adopt(prefs, found)
                        backoffMs = 500L
                        continue
                    }
                    val polled = runCatching {
                        val c = client() ?: return@runCatching false
                        val st = focusedStatus(c)
                        applyHouseSnapshot(st, c.lastRoute)
                        true
                    }.getOrDefault(false)
                    if (polled) {
                        backoffMs = 4_000L
                    } else {
                        markHouseOffline()
                        backoffMs = (backoffMs * 2).coerceAtMost(15_000L)
                    }
                }
                withTimeoutOrNull(backoffMs) { wakeSignal.receive() }
            }
        }
    }

    fun stopStream() {
        sseCall?.cancel()
        sseCall = null
        streamJob?.cancel()
        streamJob = null
    }

    fun wakeStream() {
        sseCall?.cancel()
        wakeSignal.trySend(Unit)
    }

    private fun handleSseEvent(event: String, data: JSONObject, route: HouseRoute) {
        when (event) {
            "snapshot" -> {
                if (data.optBoolean("missing_chat")) {
                    val prior = prefs.focusChat
                    prefs.focusChat = ""
                    adoptFocus()
                    if (prefs.focusChat.isNotBlank() && prefs.focusChat != prior) {
                        wakeStream()
                        return
                    }
                }
                applyHouseSnapshot(data, route)
                maybeRefreshMemorySilently()
            }
            "confirm" -> {
                val id = data.optString("id")
                if (!_state.value.allowBusy && id != dismissedConfirmId && id.isNotBlank()) {
                    val card = AllowCard(
                        id = id,
                        headline = data.optString("headline").ifBlank { "allow" },
                        summary = data.optString("summary"),
                    )
                    _state.update { it.copy(allow = card, mode = HouseMode.AtTheHouse, route = route) }
                }
            }
            "confirm_reply" -> {
                val id = data.optString("id")
                _state.update { s ->
                    if (id.isBlank() || s.allow?.id == id) s.copy(allow = null) else s
                }
            }
            "notice" -> {
                val arr = JSONArray().put(data)
                pingNotices(arr)
            }
            "refresh", "done" -> {
                runCatching {
                    val c = client() ?: return
                    val st = focusedStatus(c)
                    applyHouseSnapshot(st, c.lastRoute)
                }
            }
        }
    }

    internal fun applyHouseSnapshot(status: JSONObject, route: HouseRoute) {
        val transcript = status.optJSONArray("transcript")
        val confirm = status.optJSONObject("pending_confirm")
        val notices = status.optJSONArray("notices")
        val session = status.optBoolean("session", false)
        val warm = status.optBoolean("warmup", false)
        val place = status.optJSONObject("place")
        val room = place?.optJSONObject("room")?.optString("name").orEmpty()
        val rId = place?.optJSONObject("room")?.optString("id").orEmpty()
        val chatId = status.optJSONObject("chat")?.optString("id").orEmpty()
        if (chatId.isNotBlank()) prefs.focusChat = chatId
        val autoRemote = status.optString("remote_url").trim()
        if (autoRemote.isNotEmpty() && (prefs.remoteUrl.isBlank() || isTailscaleHost(hostOf(prefs.remoteUrl).orEmpty()))) {
            if (prefs.remoteUrl != autoRemote) {
                prefs.remoteUrl = autoRemote
            }
        }

        val wasPhone = _state.value.mode == HouseMode.OnThePhone
        _state.update { s ->
            val nextErr = when {
                !session -> "Open Arelis on the PC."
                s.error == "Open Arelis on the PC." || (wasPhone && isPhoneBrainError(s.error)) -> ""
                else -> s.error
            }
            val nextAllow = if (!s.allowBusy) {
                confirm?.let {
                    AllowCard(
                        id = it.optString("id"),
                        headline = it.optString("headline").ifBlank { "allow" },
                        summary = it.optString("summary"),
                    )
                }?.takeIf { it.id != dismissedConfirmId }
            } else {
                s.allow
            }
            var nextBubbles = s.bubbles
            if (transcript != null && !s.busy && !wantFreshSeat) {
                val parsed = parseBubbles(transcript)
                if (parsed.isNotEmpty() || talkQueue.isEmpty()) {
                    nextBubbles = parsed
                    pocket.replace(chatId, talkLines(parsed))
                } else if (chatId.isNotBlank()) {
                    pocket.keepSession(chatId)
                }
            }
            s.copy(
                mode = HouseMode.AtTheHouse,
                route = route,
                remoteUrl = prefs.remoteUrl,
                warmup = warm,
                roomName = room,
                roomId = rId,
                error = nextErr,
                allow = nextAllow,
                bubbles = nextBubbles,
            )
        }
        applyGemma(GemmaEvent.WifiAppeared)
        pingNotices(notices)
        if (wasPhone) {
            gemma.unload()
            _state.update { it.copy(gemmaProgress = "") }
        }
        lastHouse = true
    }

    private fun markHouseOffline() {
        val current = _state.value
        if (!prefs.paired) return
        if (current.mode == HouseMode.OnThePhone && !lastHouse) return
        _state.update { s ->
            var nextBubbles = s.bubbles
            if (nextBubbles.isNotEmpty()) {
                pocket.replace(prefs.focusChat, talkLines(nextBubbles))
            } else if (pocket.lines().isNotEmpty()) {
                nextBubbles = pocket.lines().mapIndexed { i, line ->
                    ChatBubble(id = "p$i", role = line.role, text = line.text)
                }
            }
            s.copy(
                mode = HouseMode.OnThePhone,
                route = HouseRoute.NONE,
                allow = null,
                bubbles = nextBubbles,
            )
        }
        if (!GemmaStore.ready(app)) applyGemma(GemmaEvent.Show)
        primeGemma()
        if (lastHouse) {
            ArelisPings.show(
                app,
                42,
                "on the phone",
                "The PC is gone. Gemma can talk and look at a photo until the house is back.",
            )
        }
        lastHouse = false
    }

    fun sendText() {
        val s = _state.value
        val text = s.draft.trim()
        val photo = s.previewJpeg
        val fileBytes = s.pendingFileBytes
        val fileName = s.pendingFileName
        if (text.isEmpty() && photo == null && fileBytes == null) return
        dictateAnchor = ""
        val jpeg = photo?.let { Base64.encodeToString(it, Base64.NO_WRAP) }
        val fileB64 = fileBytes?.let { Base64.encodeToString(it, Base64.NO_WRAP) }
        _state.update {
            it.copy(draft = "", previewJpeg = null, pendingFileBytes = null, pendingFileName = "")
        }
        if (s.voiceMode == "conversation") emitEffect(HouseEffect.PauseVoice(stop = false))
        val speak = s.voiceMode == "conversation"
        dispatchTurn(text, jpeg, null, photo, fileB64, fileName, fileBytes, s.talkLanguage, speak)
    }

    fun cancelTurn() {
        if (!_state.value.busy) return
        gemma.cancel()
        emitEffect(HouseEffect.StopTts)
        val inPhoneMode = _state.value.mode == HouseMode.OnThePhone
        if (!inPhoneMode) {
            viewModelScope.launch(Dispatchers.IO) {
                runCatching { client()?.cancelTurn() }
            }
        }
        turnJob?.cancel()
        _state.update { s ->
            s.copy(
                busy = false,
                bubbles = s.bubbles.map { b ->
                    if (b.streaming) {
                        b.copy(
                            text = b.text.ifBlank { "(stopped)" },
                            streaming = false,
                            status = "",
                        )
                    } else {
                        b
                    }
                },
            )
        }
    }

    private fun dispatchTurn(
        text: String,
        jpeg: String?,
        wav: String?,
        photoBytes: ByteArray?,
        fileB64: String?,
        fileName: String,
        fileBytes: ByteArray?,
        language: String,
        speak: Boolean,
    ) {
        val user = ChatBubble(
            id = UUID.randomUUID().toString(),
            role = "user",
            text = text.ifBlank { fileName.ifBlank { "Photo" } },
        )
        val streamId = UUID.randomUUID().toString()
        _state.update {
            it.copy(
                bubbles = it.bubbles + user + ChatBubble(id = streamId, role = "assistant", text = "", streaming = true),
                busy = true,
                error = "",
            )
        }
        turnJob = viewModelScope.launch(Dispatchers.IO) {
            try {
                if (_state.value.mode == HouseMode.OnThePhone) {
                    if (fileBytes != null && photoBytes == null) {
                        _state.update {
                            it.copy(pendingFileBytes = fileBytes, pendingFileName = fileName)
                        }
                        patchAssistant(streamId, pocketFileReply(), streaming = false)
                        return@launch
                    }
                    runGemmaTurn(text, streamId, speak, photoBytes)
                    return@launch
                }
                val acc = StringBuilder()
                var heardSpeech = false
                var pendingSpeak = ""
                suspend fun houseTurn() {
                    val c = client() ?: throw java.io.IOException("not paired")
                    c.turn(
                        text,
                        jpeg,
                        wav,
                        prefs.focusChat,
                        fileB64,
                        fileName,
                        language = language,
                        speak = speak,
                    ) { line ->
                        when (line.optString("type")) {
                            "delta" -> {
                                acc.append(line.optString("text"))
                                patchAssistant(streamId, acc.toString(), streaming = true, status = "")
                            }
                            "status" -> {
                                val msg = line.optString("text").trim()
                                if (msg.isNotEmpty()) {
                                    patchStatus(streamId, msg)
                                }
                            }
                            "retract" -> {
                                acc.setLength(0)
                                patchAssistant(streamId, "", streaming = true, status = "")
                            }
                            "done" -> {
                                val final = line.optString("text").ifBlank { acc.toString() }
                                patchAssistant(streamId, final, streaming = false, status = "")
                                if (speak) pendingSpeak = final
                            }
                            "speech" -> {
                                val raw = line.optString("audio_wav_b64")
                                val bytes = runCatching { Base64.decode(raw, Base64.DEFAULT) }.getOrNull()
                                if (bytes != null && bytes.isNotEmpty()) {
                                    heardSpeech = true
                                    emitEffect(HouseEffect.PlayWav(bytes))
                                }
                            }
                            "error" -> _state.update { it.copy(error = line.optString("message")) }
                            "confirm" -> {
                                val card = AllowCard(
                                    id = line.optString("id"),
                                    headline = line.optString("headline").ifBlank { "allow" },
                                    summary = line.optString("summary"),
                                )
                                _state.update { it.copy(allow = card) }
                            }
                            "glance" -> _state.update { s ->
                                val card = GlanceCard(
                                    id = line.optString("id"),
                                    title = line.optString("title"),
                                    kind = line.optString("kind"),
                                )
                                s.copy(
                                    bubbles = s.bubbles.map { b ->
                                        if (b.id == streamId) b.copy(glances = b.glances + card) else b
                                    },
                                )
                            }
                        }
                    }
                    _state.update { it.copy(route = c.lastRoute) }
                }
                try {
                    houseTurn()
                } catch (_: MissingChatException) {
                    prefs.focusChat = ""
                    adoptFocus()
                    heardSpeech = false
                    pendingSpeak = ""
                    houseTurn()
                }
                if (speak && !heardSpeech && pendingSpeak.isNotBlank()) {
                    emitEffect(HouseEffect.SpeakTts(pendingSpeak))
                }
            } catch (_: CancellationException) {
                patchAssistant(streamId, _state.value.bubbles.firstOrNull { it.id == streamId }?.text.orEmpty(), streaming = false)
            } catch (_: MissingChatException) {
                prefs.focusChat = ""
                adoptFocus()
                patchAssistant(streamId, "That chat is gone. I opened a new one, so say that again.", streaming = false)
            } catch (exc: Exception) {
                if (exc !is java.io.IOException) {
                    val msg = exc.message ?: "Turn failed."
                    _state.update { s ->
                        s.copy(
                            error = msg,
                            bubbles = s.bubbles.map { b ->
                                if (b.id == streamId) b.copy(text = b.text.ifBlank { msg }, streaming = false, status = "") else b
                            },
                        )
                    }
                    return@launch
                }
                _state.update { s ->
                    s.copy(
                        error = "",
                        mode = HouseMode.OnThePhone,
                        route = HouseRoute.NONE,
                        bubbles = s.bubbles.map { b ->
                            if (b.id == streamId) b.copy(streaming = false, status = "") else b
                        },
                    )
                }
                applyGemma(GemmaEvent.Show)
                if (fileBytes != null && photoBytes == null) {
                    _state.update { it.copy(pendingFileBytes = fileBytes, pendingFileName = fileName) }
                    patchAssistant(streamId, pocketFileReply(), streaming = false)
                    return@launch
                }
                try {
                    runGemmaTurn(text, streamId, speak, photoBytes)
                } catch (inner: Exception) {
                    patchAssistant(streamId, humanGemmaError(inner), streaming = false)
                }
            } finally {
                _state.update { it.copy(busy = false) }
                val s = _state.value
                if (s.voiceMode == "conversation" && s.allow == null && !ttsBusy) {
                    emitEffect(HouseEffect.ResumeVoice)
                }
            }
        }
    }

    private suspend fun runGemmaTurn(
        text: String,
        streamId: String,
        speak: Boolean,
        photoBytes: ByteArray?,
    ) {
        if (!GemmaStore.ready(app)) {
            applyGemma(GemmaEvent.Show)
            patchAssistant(streamId, "I am on the phone and the offline brain is not installed yet.", streaming = false)
            return
        }
        val sys = gemmaSystemPrompt(priorTalkLines(pocket.lines().ifEmpty { talkLines(_state.value.bubbles) }, text))
        try {
            patchStatus(streamId, "thinking on phone…")
            gemma.ensure(app, GemmaStore.file(app), sys)
            val acc = StringBuilder()
            val reply = gemma.reply(text, photoBytes) { piece ->
                acc.append(piece)
                patchAssistant(streamId, acc.toString(), streaming = true, status = "")
            }
            val final = reply.ifBlank { acc.toString() }
            if (final.isBlank()) {
                _state.update { it.copy(error = "") }
                patchAssistant(streamId, "The offline brain is here, but it didn't answer. Try again in a moment.", streaming = false)
                return
            }
            patchAssistant(streamId, final, streaming = false, status = "")
            if (speak) emitEffect(HouseEffect.SpeakTts(final))
            val said = text.trim().ifBlank { if (photoBytes != null) "Photo" else text }
            talkQueue.add("user", said)
            talkQueue.add("assistant", final)
            pocket.append("user", said)
            pocket.append("assistant", final)
        } catch (_: CancellationException) {
            throw CancellationException()
        } catch (exc: Exception) {
            _state.update { it.copy(error = "") }
            patchAssistant(streamId, humanGemmaError(exc), streaming = false)
        }
    }

    internal fun gemmaSystemPrompt(history: List<TalkLine>): String {
        if (personaCache.isBlank()) {
            personaCache = runCatching { client()?.persona().orEmpty() }.getOrDefault("")
            if (personaCache.isBlank()) {
                personaCache = "You are Arelis. You are on the phone. Gemma 4 E2B. Talk and photos. No tools. Not Gemini."
            }
        }
        return TalkLanguage.withReply(personaCache, _state.value.talkLanguage) +
            gemmaMemoryBlock(prefs.cachedFacts) +
            gemmaHistoryBlock(history)
    }

    internal fun primeGemma() {
        if (!GemmaStore.ready(app)) return
        viewModelScope.launch(Dispatchers.IO) {
            runCatching {
                val history = pocket.lines().ifEmpty { talkLines(_state.value.bubbles) }
                gemma.ensure(app, GemmaStore.file(app), gemmaSystemPrompt(history))
            }
        }
    }

    internal fun patchAssistant(id: String, text: String, streaming: Boolean, status: String = "") {
        _state.update { s ->
            s.copy(
                bubbles = s.bubbles.map {
                    if (it.id == id) it.copy(text = text, streaming = streaming, status = status) else it
                },
            )
        }
    }

    private fun patchStatus(id: String, status: String) {
        _state.update { s ->
            s.copy(
                bubbles = s.bubbles.map {
                    if (it.id == id && it.streaming) it.copy(status = status) else it
                },
            )
        }
    }

    fun setDraft(value: String) = _state.update { it.copy(draft = value) }
    fun setPaste(value: String) = _state.update { it.copy(paste = value) }
    fun setScreen(screen: String) = _state.update { it.copy(screen = screen) }
    fun openPairFromSettings() = _state.update { it.copy(pairFromSettings = true, screen = "pair") }
    fun clearAttach() = _state.update { it.copy(previewJpeg = null, pendingFileBytes = null, pendingFileName = "") }
    fun dismissGlance() = _state.update { it.copy(glanceImage = null, glanceTitle = "") }

    fun stepBack() {
        _state.update { s ->
            val next = when (s.screen) {
                "files", "chats", "memory" -> "talk"
                "hose", "pair" -> if (s.paired) "settings" else "talk"
                else -> "talk"
            }
            s.copy(screen = next, pairFromSettings = if (next != "pair") false else s.pairFromSettings)
        }
    }

    fun applyTalkLanguage(code: String) {
        val next = TalkLanguage.normalize(code)
        prefs.talkLanguage = next
        _state.update { it.copy(talkLanguage = next) }
        emitEffect(HouseEffect.VoiceLanguage(TalkLanguage.bcp47(next)))
        gemma.unload()
        if (_state.value.mode == HouseMode.OnThePhone) primeGemma()
    }

    fun applyTheme(id: String) {
        val saved = DeskThemes.normalize(id)
        prefs.theme = saved
        _state.update { it.copy(themeChoice = saved) }
    }

    fun setRemoteUrl(raw: String) {
        prefs.remoteUrl = raw
        _state.update { it.copy(remoteUrl = prefs.remoteUrl, remoteTestNote = "") }
        wakeStream()
    }

    fun testRemoteUrl() {
        val target = prefs.remoteUrl
        if (target.isBlank()) {
            _state.update { it.copy(remoteTestNote = "Enter a remote URL first.") }
            return
        }
        _state.update { it.copy(remoteTestNote = "checking $target…") }
        viewModelScope.launch(Dispatchers.IO) {
            try {
                ArelisClient(target, prefs.token).ping()
                _state.update { it.copy(remoteTestNote = "Reachable over remote route.") }
                wakeStream()
            } catch (exc: Exception) {
                _state.update { it.copy(remoteTestNote = exc.message ?: "Remote host did not answer.") }
            }
        }
    }

    fun onVoiceToggled(mode: String) {
        val prev = _state.value.voiceMode
        if (mode == "off") {
            _state.update { it.copy(voiceMode = "off", listening = false) }
            emitEffect(HouseEffect.PauseVoice(stop = true))
            return
        }
        if (prev != mode) dictateAnchor = _state.value.draft
        _state.update { it.copy(voiceMode = mode) }
    }

    fun onVoicePartial(text: String) {
        val s = _state.value
        _state.update { it.copy(draft = VoiceDraft(s.voiceMode, dictateAnchor, s.draft).partial(text).draft) }
    }

    fun onVoiceFinal(text: String) {
        val s = _state.value
        val (step, send) = VoiceDraft(s.voiceMode, dictateAnchor, s.draft).finalHeard(text)
        dictateAnchor = step.anchor
        _state.update { it.copy(draft = step.draft) }
        if (send) {
            emitEffect(HouseEffect.PauseVoice(stop = false))
            sendText()
        }
    }

    fun onVoiceState(listening: Boolean) = _state.update { it.copy(listening = listening) }
    fun onVoiceError(message: String) = _state.update { it.copy(error = message) }

    fun replyAllow(ok: Boolean) {
        val card = _state.value.allow ?: return
        if (_state.value.allowBusy) return
        if (card.id.isBlank()) {
            _state.update { it.copy(error = "That Allow card has no id. Try again from the PC.") }
            return
        }
        _state.update { it.copy(allowBusy = true, error = "") }
        viewModelScope.launch(Dispatchers.IO) {
            try {
                client()?.confirm(card.id, ok) ?: throw IllegalStateException("Not paired.")
                dismissedConfirmId = card.id
                _state.update { it.copy(allowBusy = false, allow = null) }
            } catch (exc: Exception) {
                _state.update {
                    it.copy(allowBusy = false, error = exc.message ?: "Allow did not reach the PC.")
                }
            }
        }
    }

    override fun onCleared() {
        stopStream()
        gemma.unload()
        super.onCleared()
    }
}
