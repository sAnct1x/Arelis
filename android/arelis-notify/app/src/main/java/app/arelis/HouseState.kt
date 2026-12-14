package app.arelis

data class HouseUiState(
    val screen: String = "pair", // pair | talk | hose | files | settings | chats | memory
    val pairFromSettings: Boolean = false,
    val headline: String = "waiting to pair.",
    val grants: GrantState = GrantState(
        restrictedHint = true,
        sms = false,
        people = false,
        notifications = false,
        battery = false,
        camera = false,
    ),
    val paste: String = "",
    val busy: Boolean = false,
    val pairing: Boolean = false,
    val paired: Boolean = false,
    val mode: HouseMode = HouseMode.Pairing,
    val route: HouseRoute = HouseRoute.NONE,
    val warmup: Boolean = false,
    val draft: String = "",
    val bubbles: List<ChatBubble> = emptyList(),
    val allow: AllowCard? = null,
    val allowBusy: Boolean = false,
    val previewJpeg: ByteArray? = null,
    val pendingFileName: String = "",
    val pendingFileBytes: ByteArray? = null,
    val glanceImage: ByteArray? = null,
    val glanceTitle: String = "",
    val gemmaInstall: GemmaInstall = GemmaInstall(),
    val gemmaProgress: String = "",
    val gemmaReady: Boolean = false,
    val gemmaSizeText: String = "",
    val companionUpdate: CompanionUpdate = CompanionUpdate(),
    val companionProgress: String = "",
    val error: String = "",
    val voiceMode: String = "off",
    val listening: Boolean = false,
    val talkLanguage: String = TalkLanguage.DEFAULT,
    val themeChoice: String = DeskThemes.FOLLOW,
    val remoteUrl: String = "",
    val remoteTestNote: String = "",
    val fileScope: String = "workspace",
    val filePath: String = "",
    val fileParent: String? = null,
    val fileLabel: String = "files",
    val fileItems: List<FileRow> = emptyList(),
    val fileError: String = "",
    val roomName: String = "",
    val roomId: String = "",
    val chatQuery: String = "",
    val chatItems: List<ChatRow> = emptyList(),
    val chatError: String = "",
    val chatBusy: Boolean = false,
    val memoryItems: List<FactRow> = emptyList(),
    val memoryDraft: String = "",
    val memoryError: String = "",
    val memoryBusy: Boolean = false,
    val cachedFactCount: Int = 0,
) {
    fun toTalkUi(): TalkUi = TalkUi(
        mode = mode,
        route = route,
        warmup = warmup,
        busy = busy,
        draft = draft,
        bubbles = bubbles,
        allow = allow,
        allowBusy = allowBusy,
        previewJpeg = previewJpeg,
        attachName = pendingFileName,
        glanceImage = glanceImage,
        glanceTitle = glanceTitle,
        gemma = gemmaInstall.copy(ready = gemmaReady).toUi(gemmaProgress),
        companion = companionUpdate.toUi(
            companionProgress,
            BuildConfig.VERSION_CODE,
            BuildConfig.VERSION_NAME,
        ),
        error = error,
        voiceMode = voiceMode,
        listening = listening,
        roomName = roomName,
        languageTag = TalkLanguage.bcp47(talkLanguage),
    )

    fun compatNote(): String {
        val house = companionUpdate.houseName
        val phone = BuildConfig.VERSION_NAME
        return when {
            companionUpdate.houseCode > BuildConfig.VERSION_CODE ->
                "This phone is $phone. The house has $house. Install from Talk."
            companionUpdate.staleNoApk && companionUpdate.expectedName.isNotBlank() ->
                "This Arelis wants companion ${companionUpdate.expectedName}. Build the APK on the PC."
            else -> ""
        }
    }
}
