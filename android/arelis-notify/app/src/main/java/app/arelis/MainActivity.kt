package app.arelis

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.work.ExistingWorkPolicy
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import java.io.File

class MainActivity : ComponentActivity() {
    private val vm: HouseViewModel by viewModels()
    private lateinit var voice: VoiceListen
    private lateinit var talkTts: TalkTts
    private var wifiWatcher: WifiWatcher? = null
    private var captureFile: File? = null
    private var pendingVoice = "conversation"

    private val scanLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult(),
    ) { result ->
        val payload = result.data?.getStringExtra(ScanActivity.EXTRA_PAYLOAD).orEmpty()
        if (payload.isNotBlank()) vm.applyTicket(payload)
    }

    private val smsPermission = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { vm.refreshGrantsAndPairing() }

    private val peoplePermission = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions(),
    ) { vm.refreshGrantsAndPairing() }

    private val notifyPermission = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { vm.refreshGrantsAndPairing() }

    private val micPermission = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        if (granted) startVoice(pendingVoice) else {
            Toast.makeText(this, "Mic is needed to talk out loud.", Toast.LENGTH_LONG).show()
        }
    }

    private val takePicture = registerForActivityResult(
        ActivityResultContracts.TakePicture(),
    ) { saved ->
        val file = captureFile
        captureFile = null
        if (!saved) {
            file?.delete()
            return@registerForActivityResult
        }
        vm.onCapturedPhoto(file)
    }

    private val pickPhoto = registerForActivityResult(
        ActivityResultContracts.GetContent(),
    ) { uri -> if (uri != null) vm.adoptUri(uri, preferPhoto = true) }

    private val pickFile = registerForActivityResult(
        ActivityResultContracts.OpenDocument(),
    ) { uri -> if (uri != null) vm.adoptUri(uri, preferPhoto = false) }

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        voice = VoiceListen(this).also { wireVoice(it) }
        talkTts = TalkTts(this)
        talkTts.onDone = { vm.onTtsBusyChanged(false) }
        val lang = vm.uiState.value.talkLanguage
        voice.language = TalkLanguage.bcp47(lang)
        talkTts.language = lang
        ArelisPings.ensureChannel(this)
        if (Build.VERSION.SDK_INT >= 33) {
            notifyPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
        wifiWatcher = WifiWatcher(this) { vm.onNetworkChanged() }.also { it.start() }
        handlePairIntent(intent)
        if (vm.uiState.value.paired) {
            WorkManager.getInstance(this).enqueueUniqueWork(
                InboundWorker.UNIQUE,
                ExistingWorkPolicy.KEEP,
                OneTimeWorkRequestBuilder<InboundWorker>().build(),
            )
        }
        setContent {
            val state by vm.uiState.collectAsStateWithLifecycle()
            LaunchedEffect(Unit) {
                vm.effects.collect { effect -> handleEffect(effect) }
            }
            val systemDark = isSystemInDarkTheme()
            Campfire.apply(DeskThemes.palette(state.themeChoice, systemDark))
            ArelisTheme {
                val nested = state.screen != "talk" && !(state.screen == "pair" && !state.paired)
                BackHandler(enabled = nested) { vm.stepBack() }
                when (state.screen) {
                    "settings" -> SettingsScreen(
                        paired = state.paired,
                        language = state.talkLanguage,
                        theme = state.themeChoice,
                        phoneName = BuildConfig.VERSION_NAME,
                        phoneCode = BuildConfig.VERSION_CODE,
                        houseName = state.companionUpdate.houseName,
                        arelisVersion = state.companionUpdate.arelisVersion,
                        compatNote = state.compatNote(),
                        remoteUrl = state.remoteUrl,
                        remoteTestNote = state.remoteTestNote,
                        gemmaReady = state.gemmaReady,
                        gemmaSizeText = state.gemmaSizeText,
                        cachedFactCount = state.cachedFactCount,
                        onBack = { vm.stepBack() },
                        onPair = { vm.openPairFromSettings() },
                        onTexts = {
                            RadioService.start(this)
                            vm.setScreen("hose")
                        },
                        onMemory = { vm.loadMemory() },
                        onLanguage = { vm.applyTalkLanguage(it) },
                        onTheme = { vm.applyTheme(it) },
                        onRemoteUrlChange = { vm.setRemoteUrl(it) },
                        onTestRemote = { vm.testRemoteUrl() },
                        onCheckUpdate = { vm.checkCompanionUpdate() },
                        onRemoveGemma = { vm.removeGemma() },
                        onInstallGemma = {
                            vm.setScreen("talk")
                            vm.applyGemma(GemmaEvent.Show)
                        },
                    )
                    "chats" -> HistoryScreen(
                        items = state.chatItems,
                        error = state.chatError,
                        busy = state.chatBusy,
                        query = state.chatQuery,
                        onQueryChange = { vm.searchChats(it) },
                        onPhone = state.mode == HouseMode.OnThePhone,
                        onBack = { vm.stepBack() },
                        onNew = { vm.openChat("new") },
                        onOpen = { vm.openChat("open", it.id) },
                    )
                    "memory" -> MemoryScreen(
                        items = state.memoryItems,
                        draft = state.memoryDraft,
                        error = state.memoryError,
                        busy = state.memoryBusy,
                        onPhone = state.mode == HouseMode.OnThePhone,
                        onBack = { vm.stepBack() },
                        onDraftChange = { vm.setMemoryDraft(it) },
                        onAdd = { vm.addFact() },
                        onForget = { vm.forgetFact(it) },
                    )
                    "hose" -> HoseScreen(
                        grants = state.grants,
                        onBack = { vm.stepBack() },
                        onOpenRestricted = { openAppDetails(this) },
                        onGrantSms = { smsPermission.launch(Manifest.permission.SEND_SMS) },
                        onGrantPeople = {
                            peoplePermission.launch(
                                arrayOf(
                                    Manifest.permission.READ_CONTACTS,
                                    Manifest.permission.READ_SMS,
                                ),
                            )
                        },
                        onSharePeople = { vm.shareFrequentPeople() },
                        onOpenNotifications = { openNotificationAccess(this) },
                        onOpenBattery = { openBatterySettings(this) },
                    )
                    "files" -> FilesScreen(
                        scope = state.fileScope,
                        label = state.fileLabel,
                        cwd = state.filePath,
                        items = state.fileItems,
                        error = state.fileError,
                        roomName = state.roomName,
                        canUp = state.fileParent != null,
                        onBack = { vm.stepBack() },
                        onScope = { vm.loadFiles(it, "") },
                        onOpen = { vm.openFileRow(it) },
                        onUp = { vm.loadFiles(state.fileScope, state.fileParent ?: "") },
                    )
                    "talk" -> TalkScreen(
                        state = state.toTalkUi(),
                        onDraft = { vm.setDraft(it) },
                        onSend = { vm.sendText() },
                        onStop = { vm.cancelTurn() },
                        onSettings = { vm.setScreen("settings") },
                        onChats = { vm.loadChats() },
                        onNewChat = { vm.openChat("new") },
                        onMemory = { vm.loadMemory() },
                        onFiles = { vm.loadFiles("workspace", "") },
                        onAttach = { kind ->
                            when (kind) {
                                "take" -> startCapture()
                                "library" -> pickPhoto.launch("image/*")
                                "file" -> pickFile.launch(arrayOf("*/*"))
                            }
                        },
                        onClearAttach = { vm.clearAttach() },
                        onDismissGlance = { vm.dismissGlance() },
                        onShareGlance = { vm.shareGlance() },
                        onDictate = { askVoice("dictate") },
                        onTalk = { askVoice("conversation") },
                        onAllow = { vm.replyAllow(true) },
                        onDeny = { vm.replyAllow(false) },
                        onGlance = { vm.openGlance(it) },
                        onGemmaInstall = { vm.applyGemma(GemmaEvent.Install) },
                        onGemmaWaitWifi = { vm.applyGemma(GemmaEvent.WaitWifi) },
                        onGemmaLater = { vm.applyGemma(GemmaEvent.Later) },
                        onGemmaUseData = { vm.applyGemma(GemmaEvent.UseData) },
                        onGemmaShow = { vm.applyGemma(GemmaEvent.Show) },
                        onCompanionInstall = { vm.applyCompanion(CompanionEvent.Install) },
                        onCompanionLater = { vm.applyCompanion(CompanionEvent.Later) },
                        onCompanionShow = { vm.applyCompanion(CompanionEvent.Show) },
                    )
                    else -> PairScreen(
                        headline = state.headline,
                        paste = state.paste,
                        busy = state.pairing,
                        onBack = if (state.paired) ({ vm.stepBack() }) else null,
                        onScan = { scanLauncher.launch(Intent(this, ScanActivity::class.java)) },
                        onPasteChange = { vm.setPaste(it) },
                        onPasteApply = { if (state.paste.isNotBlank()) vm.applyTicket(state.paste) },
                    )
                }
            }
        }
    }

    private fun handleEffect(effect: HouseEffect) {
        when (effect) {
            is HouseEffect.Toast -> Toast.makeText(this, effect.message, Toast.LENGTH_LONG).show()
            is HouseEffect.PauseVoice -> if (effect.stop) voice.stop() else voice.pause()
            HouseEffect.ResumeVoice -> voice.resumeIfLatched()
            is HouseEffect.VoiceLanguage -> {
                voice.language = effect.bcp47
                talkTts.language = TalkLanguage.normalize(effect.bcp47)
            }
            is HouseEffect.SpeakTts -> {
                vm.onTtsBusyChanged(true)
                talkTts.speak(effect.text)
            }
            is HouseEffect.PlayWav -> {
                vm.onTtsBusyChanged(true)
                talkTts.playWav(effect.bytes)
            }
            HouseEffect.StopTts -> {
                talkTts.stop()
                vm.onTtsBusyChanged(false)
            }
            is HouseEffect.InstallApk -> {
                if (!CompanionInstall.canInstall(this)) {
                    CompanionInstall.askInstallPermission(this)
                    Toast.makeText(
                        this,
                        "Allow Arelis to install apps, then tap install again.",
                        Toast.LENGTH_LONG,
                    ).show()
                    return
                }
                CompanionInstall.prompt(this, effect.file)
            }
            is HouseEffect.ShareImage -> shareImageFile(effect.title, effect.bytes)
        }
    }

    private fun shareImageFile(title: String, bytes: ByteArray) {
        runCatching {
            val safe = title.replace(Regex("[^A-Za-z0-9._-]"), "_").ifBlank { "arelis-image.png" }
            val dir = File(cacheDir, "capture").apply { mkdirs() }
            val dest = File(dir, safe).apply { writeBytes(bytes) }
            val uri = FileProvider.getUriForFile(this, "$packageName.files", dest)
            val intent = Intent(Intent.ACTION_SEND).apply {
                type = if (safe.endsWith(".jpg", true) || safe.endsWith(".jpeg", true)) "image/jpeg" else "image/png"
                putExtra(Intent.EXTRA_STREAM, uri)
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            startActivity(Intent.createChooser(intent, "Share image"))
        }.onFailure {
            Toast.makeText(this, "Could not share image.", Toast.LENGTH_LONG).show()
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handlePairIntent(intent)
    }

    override fun onResume() {
        super.onResume()
        vm.onForeground()
    }

    override fun onDestroy() {
        wifiWatcher?.stop()
        if (::voice.isInitialized) voice.stop()
        if (::talkTts.isInitialized) talkTts.shutdown()
        super.onDestroy()
    }

    private fun askVoice(next: String) {
        pendingVoice = next
        val ok = ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED
        if (ok) startVoice(next) else micPermission.launch(Manifest.permission.RECORD_AUDIO)
    }

    private fun startVoice(next: String) {
        val toggled = toggleVoiceMode(vm.uiState.value.voiceMode, next)
        vm.onVoiceToggled(toggled)
        if (toggled == "off") return
        voice.language = TalkLanguage.bcp47(vm.uiState.value.talkLanguage)
        voice.start(toggled)
    }

    private fun wireVoice(listen: VoiceListen) {
        listen.onPartial = { vm.onVoicePartial(it) }
        listen.onFinal = { vm.onVoiceFinal(it) }
        listen.onState = { vm.onVoiceState(it) }
        listen.onError = { vm.onVoiceError(it) }
    }

    private fun startCapture() {
        val dir = File(cacheDir, "capture").apply { mkdirs() }
        val file = File(dir, "photo.jpg")
        if (file.exists()) file.delete()
        file.createNewFile()
        captureFile = file
        val uri = FileProvider.getUriForFile(this, "$packageName.files", file)
        takePicture.launch(uri)
    }

    private fun handlePairIntent(intent: Intent?) {
        val data = intent?.data ?: return
        if (data.scheme != "arelis" || data.host != "pair") return
        val ticket = data.getQueryParameter("ticket").orEmpty()
        if (ticket.isNotBlank()) vm.applyTicket(ticket)
    }
}
