package app.arelis

import android.net.Uri
import android.provider.OpenableColumns
import androidx.lifecycle.viewModelScope
import androidx.work.ExistingWorkPolicy
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.UUID

internal fun HouseViewModel.formatBytes(bytes: Long): String {
    if (bytes <= 0L) return ""
    val gb = bytes / 1_000_000_000.0
    if (gb >= 1.0) return String.format("%.1f GB", gb)
    val mb = bytes / 1_000_000L
    return "${mb.coerceAtLeast(1)} MB"
}

internal fun HouseViewModel.pingNotices(notices: JSONArray?) {
    if (notices == null) return
    for (i in 0 until notices.length()) {
        val n = notices.optJSONObject(i) ?: continue
        val id = n.optString("id")
        val kind = n.optString("kind")
        if (!shouldPingNotice(kind)) continue
        if (id.isBlank() || !seenNotices.add(id)) continue
        ArelisPings.show(
            app,
            id.hashCode(),
            n.optString("title").ifBlank { "arelis" },
            n.optString("body"),
        )
        viewModelScope.launch(Dispatchers.IO) {
            runCatching { client()?.ackNotice(id) }
        }
    }
}

internal fun HouseViewModel.parseBubbles(transcript: JSONArray): List<ChatBubble> {
    val next = mutableListOf<ChatBubble>()
    for (i in 0 until transcript.length()) {
        val row = transcript.optJSONObject(i) ?: continue
        val glances = mutableListOf<GlanceCard>()
        val g = row.optJSONArray("glances")
        if (g != null) {
            for (j in 0 until g.length()) {
                val card = g.optJSONObject(j) ?: continue
                glances += GlanceCard(
                    id = card.optString("id"),
                    title = card.optString("title"),
                    kind = card.optString("kind"),
                )
            }
        }
        next += ChatBubble(
            id = "t$i",
            role = row.optString("role"),
            text = row.optString("text"),
            glances = glances,
        )
    }
    return next
}

internal fun HouseViewModel.talkLines(items: List<ChatBubble>): List<TalkLine> =
    items.mapNotNull { row ->
        val role = row.role
        val text = row.text.trim()
        if (role in setOf("user", "assistant") && text.isNotEmpty() && !row.streaming) {
            TalkLine(role, text)
        } else {
            null
        }
    }

internal fun HouseViewModel.flushSync() {
    val rows = talkQueue.take()
    if (rows.isEmpty()) return
    try {
        val payload = rows.map { JSONObject().put("role", it.role).put("text", it.text) }
        client()?.sync(payload, pocket.sessionId()) ?: throw IllegalStateException("not paired")
    } catch (_: Exception) {
        talkQueue.restore(rows)
    }
}

internal fun HouseViewModel.focusedStatus(c: ArelisClient): JSONObject {
    val first = c.status(prefs.focusChat)
    if (!first.optBoolean("missing_chat")) return first
    prefs.focusChat = ""
    adoptFocus()
    return c.status(prefs.focusChat)
}

internal fun HouseViewModel.adoptFocus() {
    val c = client() ?: return
    if (wantFreshSeat) {
        val minted = runCatching { c.switchChat("new") }.getOrNull() ?: return
        val id = minted.optJSONObject("chat")?.optString("id").orEmpty()
        if (id.isBlank()) return
        prefs.focusChat = id
        markTalkDay()
        wantFreshSeat = false
        return
    }
    if (prefs.focusChat.isNotBlank()) return
    val listed = runCatching { c.listChats() }.getOrNull()
    val chats = mutableListOf<ChatHint>()
    val arr = listed?.optJSONArray("chats")
    if (arr != null) {
        for (i in 0 until arr.length()) {
            val row = arr.optJSONObject(i) ?: continue
            val id = row.optString("id")
            if (id.isBlank()) continue
            chats += ChatHint(id, row.optString("room_id"))
        }
    }
    val keep = pickFocusChat(prefs.focusChat, chats)
    if (keep.isNotBlank()) {
        prefs.focusChat = keep
        return
    }
    prefs.focusChat = ""
    val minted = runCatching { c.switchChat("new") }.getOrNull() ?: return
    val id = minted.optJSONObject("chat")?.optString("id").orEmpty()
    if (id.isNotBlank()) prefs.focusChat = id
}

private fun talkToday(): String = talkDayStamp(System.currentTimeMillis())

internal fun HouseViewModel.markTalkDay() {
    val today = talkToday()
    if (today.isNotBlank()) prefs.lastTalkDay = today
}

internal fun HouseViewModel.maybeOpenFreshDay(): Boolean {
    if (!prefs.paired || _state.value.busy) return false
    if (!shouldOpenFreshChat(prefs.lastTalkDay, talkToday())) return false
    markTalkDay()
    wantFreshSeat = true
    startPocketChat()
    return true
}

internal fun HouseViewModel.startPocketChat() {
    pocket.replace("", emptyList())
    prefs.focusChat = ""
    gemma.resetTalk()
    markTalkDay()
    _state.update {
        it.copy(
            chatBusy = false,
            chatError = "",
            roomName = "",
            roomId = "",
            bubbles = emptyList(),
            allow = null,
            draft = "",
            screen = "talk",
        )
    }
}

private fun HouseViewModel.pocketChatRows(): List<ChatRow> {
    val lines = pocket.lines().ifEmpty { talkLines(_state.value.bubbles) }
    if (lines.isEmpty()) return emptyList()
    return listOf(
        ChatRow(
            id = pocket.sessionId().ifBlank { "pocket" },
            title = pocketThreadTitle(lines),
            startedAt = "this phone",
            current = true,
        ),
    )
}

fun HouseViewModel.loadChats(query: String = _state.value.chatQuery) {
    _state.update { it.copy(screen = "chats", chatQuery = query, chatError = "") }
    if (_state.value.mode != HouseMode.AtTheHouse) {
        _state.update { it.copy(chatBusy = false, chatItems = pocketChatRows()) }
        return
    }
    viewModelScope.launch(Dispatchers.IO) {
        try {
            val body = client()?.listChats(query) ?: throw IllegalStateException("not paired")
            val current = prefs.focusChat.ifBlank { body.optJSONObject("current")?.optString("id").orEmpty() }
            val arr = body.optJSONArray("chats")
            val next = mutableListOf<ChatRow>()
            if (arr != null) {
                for (i in 0 until arr.length()) {
                    val row = arr.optJSONObject(i) ?: continue
                    val id = row.optString("id")
                    if (id.isBlank()) continue
                    next += ChatRow(
                        id = id,
                        title = row.optString("title").ifBlank { "(untitled)" },
                        startedAt = row.optString("started_at"),
                        current = id == current,
                        room = row.optString("room_id"),
                    )
                }
            }
            _state.update { it.copy(chatItems = next, chatError = "") }
        } catch (exc: Exception) {
            _state.update { it.copy(chatError = exc.message ?: "Could not list chats.") }
        }
    }
}

fun HouseViewModel.searchChats(query: String) = loadChats(query)

fun HouseViewModel.openChat(action: String, id: String = "") {
    if (_state.value.mode != HouseMode.AtTheHouse) {
        if (action == "new") {
            startPocketChat()
        } else {
            _state.update { it.copy(chatBusy = false, screen = "talk") }
        }
        return
    }
    if (_state.value.chatBusy) return
    _state.update { it.copy(chatBusy = true, chatError = "") }
    viewModelScope.launch(Dispatchers.IO) {
        try {
            val body = client()?.switchChat(action, id) ?: throw IllegalStateException("not paired")
            val transcript = body.optJSONArray("transcript")
            val chatId = body.optJSONObject("chat")?.optString("id").orEmpty()
            val place = body.optJSONObject("place")?.optJSONObject("room")
            _state.update { s ->
                val nextBubbles = if (transcript != null) parseBubbles(transcript) else s.bubbles
                if (action == "new" || (chatId.isNotBlank() && chatId != prefs.focusChat)) {
                    gemma.resetTalk()
                }
                if (chatId.isNotBlank()) prefs.focusChat = chatId
                pocket.replace(chatId, talkLines(nextBubbles))
                s.copy(
                    chatBusy = false,
                    bubbles = nextBubbles,
                    roomName = place?.optString("name").orEmpty(),
                    roomId = place?.optString("id").orEmpty(),
                    allow = null,
                    screen = "talk",
                )
            }
            wantFreshSeat = false
            markTalkDay()
            wakeStream()
        } catch (exc: Exception) {
            _state.update { it.copy(chatBusy = false, chatError = exc.message ?: "Could not open that chat.") }
        }
    }
}

fun HouseViewModel.loadMemory() {
    val cached = prefs.cachedFacts.mapIndexed { idx, txt -> FactRow(-(idx + 1), txt, "cached") }
    _state.update {
        it.copy(
            screen = "memory",
            memoryError = "",
            memoryItems = if (_state.value.mode == HouseMode.OnThePhone) cached else it.memoryItems,
        )
    }
    if (_state.value.mode != HouseMode.AtTheHouse) return
    _state.update { it.copy(memoryBusy = true) }
    viewModelScope.launch(Dispatchers.IO) {
        try {
            val body = client()?.memory() ?: throw IllegalStateException("not paired")
            applyMemoryBody(body)
        } catch (exc: Exception) {
            _state.update { it.copy(memoryBusy = false, memoryError = exc.message ?: "Could not load memory.") }
        }
    }
}

internal fun HouseViewModel.maybeRefreshMemorySilently() {
    val now = System.currentTimeMillis()
    if (now - lastMemorySyncMs < 300_000L) return
    lastMemorySyncMs = now
    runCatching {
        val body = client()?.memory() ?: return
        applyMemoryBody(body)
    }
}

private fun HouseViewModel.applyMemoryBody(body: JSONObject) {
    val arr = body.optJSONArray("facts")
    val next = mutableListOf<FactRow>()
    if (arr != null) {
        for (i in 0 until arr.length()) {
            val row = arr.optJSONObject(i) ?: continue
            val txt = row.optString("text").trim()
            if (txt.isEmpty()) continue
            next += FactRow(
                id = row.optInt("id"),
                text = txt,
                source = row.optString("source"),
                createdAt = row.optString("created_at"),
            )
        }
    }
    val texts = next.map { it.text }.take(24)
    prefs.cachedFacts = texts
    _state.update {
        it.copy(
            memoryBusy = false,
            memoryError = "",
            memoryItems = next,
            cachedFactCount = texts.size,
        )
    }
}

fun HouseViewModel.setMemoryDraft(value: String) = _state.update { it.copy(memoryDraft = value) }

fun HouseViewModel.addFact() {
    val text = _state.value.memoryDraft.trim()
    if (text.isEmpty() || _state.value.memoryBusy) return
    _state.update { it.copy(memoryDraft = "", memoryBusy = true, memoryError = "") }
    viewModelScope.launch(Dispatchers.IO) {
        try {
            val body = client()?.mutateMemory("add", text = text) ?: throw IllegalStateException("not paired")
            applyMemoryBody(body)
        } catch (exc: Exception) {
            _state.update { it.copy(memoryBusy = false, memoryError = exc.message ?: "Could not save fact.") }
        }
    }
}

fun HouseViewModel.forgetFact(row: FactRow) {
    if (_state.value.memoryBusy) return
    _state.update { it.copy(memoryBusy = true, memoryError = "") }
    viewModelScope.launch(Dispatchers.IO) {
        try {
            val body = client()?.mutateMemory("forget", text = row.text, id = row.id)
                ?: throw IllegalStateException("not paired")
            applyMemoryBody(body)
        } catch (exc: Exception) {
            _state.update { it.copy(memoryBusy = false, memoryError = exc.message ?: "Could not forget fact.") }
        }
    }
}

fun HouseViewModel.loadFiles(scope: String, path: String) {
    val chosenScope = if (scope == "room" && _state.value.roomName.isBlank()) "workspace" else scope
    if (_state.value.mode == HouseMode.OnThePhone) {
        _state.update {
            it.copy(
                fileError = "Files live on the PC. They come back when the house is up.",
                fileItems = emptyList(),
                screen = "files",
            )
        }
        return
    }
    _state.update { it.copy(fileScope = chosenScope, filePath = path, fileError = "", screen = "files") }
    viewModelScope.launch(Dispatchers.IO) {
        try {
            val body = client()?.listFiles(chosenScope, path, _state.value.roomId)
                ?: throw IllegalStateException("not paired")
            val rows = mutableListOf<FileRow>()
            val arr = body.optJSONArray("items")
            if (arr != null) {
                for (i in 0 until arr.length()) {
                    val row = arr.optJSONObject(i) ?: continue
                    rows += FileRow(
                        name = row.optString("name"),
                        dir = row.optBoolean("dir"),
                        path = row.optString("path"),
                        bytes = row.optLong("bytes"),
                    )
                }
            }
            val parent = if (body.isNull("parent")) null else body.optString("parent")
            val label = body.optString("label").ifBlank { chosenScope }
            _state.update {
                it.copy(
                    fileItems = rows,
                    fileParent = parent,
                    filePath = body.optString("cwd"),
                    fileLabel = label,
                )
            }
        } catch (exc: Exception) {
            _state.update { it.copy(fileError = exc.message ?: "Could not list files.") }
        }
    }
}

fun HouseViewModel.openFileRow(row: FileRow) {
    if (row.dir) {
        loadFiles(_state.value.fileScope, row.path)
        return
    }
    viewModelScope.launch(Dispatchers.IO) {
        try {
            val (bytes, mime) = client()?.openPath(row.path) ?: return@launch
            if (mime.startsWith("image/")) {
                _state.update { it.copy(screen = "talk", glanceImage = bytes, glanceTitle = row.name) }
            } else {
                val text = bytes.decodeToString().take(4000)
                _state.update { s ->
                    s.copy(
                        screen = "talk",
                        bubbles = s.bubbles + ChatBubble(
                            id = UUID.randomUUID().toString(),
                            role = "assistant",
                            text = "${row.name}\n\n$text",
                        ),
                    )
                }
            }
        } catch (exc: Exception) {
            _state.update { it.copy(fileError = exc.message ?: "Could not open that file.") }
        }
    }
}

fun HouseViewModel.openGlance(card: GlanceCard) {
    viewModelScope.launch(Dispatchers.IO) {
        try {
            val (bytes, _) = client()?.fileBytes(card.id) ?: return@launch
            _state.update { it.copy(glanceImage = bytes, glanceTitle = card.title) }
        } catch (exc: Exception) {
            _state.update { it.copy(error = exc.message ?: "Could not fetch that file.") }
        }
    }
}

fun HouseViewModel.shareGlance() {
    val bytes = _state.value.glanceImage ?: return
    val title = _state.value.glanceTitle.ifBlank { "arelis-image.png" }
    emitEffect(HouseEffect.ShareImage(title, bytes))
}

fun HouseViewModel.applyGemma(event: GemmaEvent) {
    val readyNow = GemmaStore.ready(app)
    val next = _state.value.gemmaInstall.copy(ready = readyNow, onWifi = onWifi(app)).reduce(event)
    prefs.gemmaLater = next.later
    prefs.gemmaWaitWifi = next.waitWifi
    _state.update {
        it.copy(
            gemmaInstall = next,
            gemmaReady = readyNow,
            gemmaSizeText = formatBytes(GemmaStore.sizeBytes(app)),
        )
    }
    if (next.downloading && !next.ready) downloadGemma()
}

private fun HouseViewModel.downloadGemma() {
    if (GemmaStore.ready(app) || !gemmaBusy.compareAndSet(false, true)) return
    _state.update { it.copy(gemmaProgress = "Downloading the offline brain…") }
    viewModelScope.launch(Dispatchers.IO) {
        try {
            GemmaStore.download(app, { got, total ->
                val pct = if (total > 0) (got * 100 / total).toInt() else 0
                _state.update { it.copy(gemmaProgress = "Downloading the offline brain… $pct%") }
            }, client())
            _state.update { it.copy(gemmaProgress = "") }
            gemmaBusy.set(false)
            applyGemma(GemmaEvent.BecameReady)
        } catch (exc: Exception) {
            _state.update { s ->
                s.copy(
                    gemmaInstall = s.gemmaInstall.copy(downloading = false),
                    gemmaProgress = exc.message ?: "Download failed.",
                )
            }
            gemmaBusy.set(false)
        }
    }
}

fun HouseViewModel.removeGemma() {
    gemma.unload()
    GemmaStore.delete(app)
    _state.update {
        it.copy(
            gemmaReady = false,
            gemmaSizeText = "",
            gemmaInstall = GemmaInstall(ready = false, later = true, waitWifi = false, onWifi = onWifi(app)),
        )
    }
    prefs.gemmaLater = true
    prefs.gemmaWaitWifi = false
}

internal fun HouseViewModel.maybeRefreshCompanion(force: Boolean = false) {
    val now = System.currentTimeMillis()
    if (!force && now - lastCompanionCheckMs < 60_000L) return
    lastCompanionCheckMs = now
    val c = client() ?: return
    try {
        val manifest = CompanionManifest.parse(c.companionManifest())
        val next = manifest.offerFor(BuildConfig.VERSION_CODE, prefs.companionLaterCode)
        _state.update { s ->
            if (s.companionUpdate.downloading) s else s.copy(companionUpdate = next)
        }
    } catch (_: Exception) {
    }
}

fun HouseViewModel.checkCompanionUpdate() {
    viewModelScope.launch(Dispatchers.IO) {
        maybeRefreshCompanion(force = true)
        val c = _state.value.companionUpdate
        val note = when {
            c.houseCode > BuildConfig.VERSION_CODE -> "Update available: ${c.houseName}. Tap install in Talk."
            c.houseCode > 0 -> "Phone is up to date (${BuildConfig.VERSION_NAME})."
            else -> "Could not check companion manifest."
        }
        emitEffect(HouseEffect.Toast(note))
    }
}

fun HouseViewModel.applyCompanion(event: CompanionEvent) {
    val next = _state.value.companionUpdate.reduce(event)
    _state.update { it.copy(companionUpdate = next) }
    when (event) {
        CompanionEvent.Later -> prefs.companionLaterCode = next.houseCode.takeIf { it > 0 } ?: prefs.companionLaterCode
        CompanionEvent.Show -> prefs.companionLaterCode = 0
        CompanionEvent.Install -> downloadCompanion()
        else -> Unit
    }
}

private fun HouseViewModel.downloadCompanion() {
    if (!companionBusy.compareAndSet(false, true)) return
    _state.update { it.copy(companionProgress = "Downloading the phone app…") }
    viewModelScope.launch(Dispatchers.IO) {
        try {
            val c = client() ?: throw IllegalStateException("The house is not reachable.")
            val dest = File(app.cacheDir, "updates").apply { mkdirs() }.let { File(it, "arelis.apk") }
            c.downloadCompanionApk(dest) { got, total ->
                val pct = if (total > 0) (got * 100 / total).toInt() else 0
                _state.update { it.copy(companionProgress = "Downloading the phone app… $pct%") }
            }
            val expected = _state.value.companionUpdate.sha256
            if (expected.isNotBlank() && CompanionInstall.sha256(dest) != expected) {
                dest.delete()
                throw IllegalStateException("The APK did not match the house digest.")
            }
            companionBusy.set(false)
            _state.update {
                it.copy(
                    companionProgress = "",
                    companionUpdate = it.companionUpdate.reduce(CompanionEvent.Installed),
                )
            }
            emitEffect(HouseEffect.InstallApk(dest))
        } catch (exc: Exception) {
            companionBusy.set(false)
            val msg = exc.message ?: "Download failed."
            _state.update {
                it.copy(
                    companionUpdate = it.companionUpdate.reduce(CompanionEvent.Failed),
                    companionProgress = msg,
                    error = msg,
                )
            }
        }
    }
}

fun HouseViewModel.adoptUri(uri: Uri, preferPhoto: Boolean) {
    viewModelScope.launch(Dispatchers.IO) {
        try {
            var name = uri.lastPathSegment ?: if (preferPhoto) "photo.jpg" else "upload.bin"
            app.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { cursor ->
                if (cursor.moveToFirst()) {
                    val idx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                    if (idx >= 0) name = cursor.getString(idx) ?: name
                }
            }
            val mime = app.contentResolver.getType(uri).orEmpty()
            val dir = File(app.cacheDir, "capture").apply { mkdirs() }
            val dest = File(dir, "pick-${System.currentTimeMillis()}-${name.replace(Regex("[^A-Za-z0-9._-]"), "_")}")
            app.contentResolver.openInputStream(uri)?.use { input ->
                dest.outputStream().use { output -> input.copyTo(output) }
            } ?: throw IllegalStateException("Could not read that file.")
            if (dest.length() > CapturePhoto.MAX_FILE_BYTES) {
                dest.delete()
                _state.update { it.copy(error = "That file is larger than 8 MB.") }
                return@launch
            }
            if (preferPhoto || isImageAttach(name, mime)) {
                val jpeg = CapturePhoto.jpegFromFile(dest)
                dest.delete()
                _state.update {
                    it.copy(previewJpeg = jpeg, pendingFileBytes = null, pendingFileName = "", error = "")
                }
            } else {
                val bytes = dest.readBytes()
                dest.delete()
                _state.update {
                    it.copy(pendingFileBytes = bytes, pendingFileName = name, previewJpeg = null, error = "")
                }
            }
        } catch (exc: Exception) {
            _state.update { it.copy(error = exc.message ?: "Could not attach that.") }
        }
    }
}

fun HouseViewModel.onCapturedPhoto(file: File?) {
    if (file == null || !file.isFile) {
        file?.delete()
        return
    }
    try {
        val jpeg = CapturePhoto.jpegFromFile(file)
        _state.update { it.copy(previewJpeg = jpeg, pendingFileBytes = null, pendingFileName = "") }
    } catch (_: Exception) {
        emitEffect(HouseEffect.Toast("Could not keep that photo."))
    } finally {
        file.delete()
    }
}

fun HouseViewModel.shareFrequentPeople() {
    if (!prefs.paired) {
        emitEffect(HouseEffect.Toast("Pair this phone first."))
        return
    }
    viewModelScope.launch(Dispatchers.IO) {
        try {
            val people = loadFrequentPeople(app)
            if (people.isEmpty()) {
                emitEffect(HouseEffect.Toast("No frequent threads yet. Grant people you text, then try again."))
                return@launch
            }
            val body = client()?.postFrequentPeople(peopleToJson(people))
                ?: throw IllegalStateException("not paired")
            val json = JSONObject(body.ifBlank { "{}" })
            val added = json.optJSONArray("added")?.length() ?: 0
            val updated = json.optJSONArray("updated")?.length() ?: 0
            emitEffect(HouseEffect.Toast("Shared ${people.size}. Added $added, updated $updated."))
        } catch (exc: Exception) {
            emitEffect(HouseEffect.Toast(exc.message ?: "Could not share people."))
        }
    }
}

fun HouseViewModel.applyTicket(raw: String) {
    if (_state.value.pairing) return
    val ticket = try {
        parsePairTicket(raw)
    } catch (exc: Exception) {
        emitEffect(HouseEffect.Toast(exc.message ?: "Could not read pairing."))
        return
    }
    _state.update { it.copy(pairing = true, headline = "pairing…") }
    prefs.token = ticket.token
    prefs.instanceId = ticket.instance
    prefs.baseUrl = ticket.lanUrls.first()
    prefs.lanUrls = ticket.lanUrls
    prefs.ingestPort = ticket.lanUrls.firstNotNullOfOrNull(::portOf) ?: 8765
    prefs.relayUrl = ticket.relayUrl
    if (prefs.remoteUrl.isBlank()) {
        val ts = ticket.urls.firstOrNull { isTailscaleHost(hostOf(it).orEmpty()) }
        if (!ts.isNullOrBlank()) prefs.remoteUrl = ts
    }
    prefs.deviceKey
    prefs.listenUrl = ""
    viewModelScope.launch(Dispatchers.IO) {
        val errorText = runCatching { pairNow(ticket) }.exceptionOrNull()
        _state.update { s ->
            if (errorText != null) {
                val msg = errorText.message ?: "Pairing failed."
                emitEffect(HouseEffect.Toast(msg))
                s.copy(pairing = false, headline = msg)
            } else {
                emitEffect(HouseEffect.Toast("paired. the offline brain is next."))
                s.copy(
                    pairing = false,
                    paired = true,
                    paste = "",
                    pairFromSettings = false,
                    screen = "talk",
                    mode = HouseMode.Connecting,
                )
            }
        }
        if (errorText == null) {
            refreshGrantsAndPairing()
            applyGemma(GemmaEvent.Show)
            lastCompanionCheckMs = 0L
            maybeRefreshCompanion(force = true)
            wakeStream()
        }
    }
}

private fun HouseViewModel.pairNow(ticket: PairTicket) {
    val targets = ticket.lanUrls.ifEmpty { ticket.urls }
    if (needsWifiToPair(targets, onWifi(app))) {
        throw IllegalStateException(
            "Phone is on mobile data, not Wi-Fi. Connect to the same Wi-Fi as your PC and scan again.",
        )
    }
    val listen = waitForListenUrl(800) ?: listenUrlFor(app, prefs.listenPort) ?: ""
    if (listen.isNotBlank()) prefs.listenUrl = listen
    var last: Exception? = null
    for (url in targets) {
        prefs.baseUrl = url
        try {
            tryPair(url, ticket, listen)
            last = null
            HouseReach.adopt(prefs, url)
            break
        } catch (exc: Exception) {
            last = exc
        }
    }
    if (last != null) throw last
    prefs.paired = true
    if (listen.isNotBlank()) {
        RadioService.start(app)
        WorkManager.getInstance(app).enqueueUniqueWork(
            InboundWorker.UNIQUE,
            ExistingWorkPolicy.KEEP,
            OneTimeWorkRequestBuilder<InboundWorker>().build(),
        )
    }
}

private fun HouseViewModel.tryPair(url: String, ticket: PairTicket, listen: String) {
    val client = ArelisClient(url, ticket.token)
    try {
        client.pair(
            instance = ticket.instance,
            pair = ticket.pair,
            listenUrl = listen,
            deviceKey = prefs.deviceKey,
            talk = true,
        )
    } catch (exc: IllegalStateException) {
        val expired = exc.message?.contains("expired", ignoreCase = true) == true
        if (!expired) throw exc
        client.pair(
            instance = ticket.instance,
            pair = "",
            listenUrl = listen,
            deviceKey = prefs.deviceKey,
            talk = true,
        )
    }
}

private fun HouseViewModel.waitForListenUrl(timeoutMs: Long): String? {
    val deadline = System.currentTimeMillis() + timeoutMs
    while (System.currentTimeMillis() < deadline) {
        val url = prefs.listenUrl
        if (url.isNotBlank()) return url
        Thread.sleep(50)
    }
    return listenUrlFor(app, prefs.listenPort)
}
