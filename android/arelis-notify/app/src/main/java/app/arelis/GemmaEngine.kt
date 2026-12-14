package app.arelis

import android.content.Context
import com.google.ai.edge.litertlm.Backend
import com.google.ai.edge.litertlm.Content
import com.google.ai.edge.litertlm.Contents
import com.google.ai.edge.litertlm.Conversation
import com.google.ai.edge.litertlm.ConversationConfig
import com.google.ai.edge.litertlm.Engine
import com.google.ai.edge.litertlm.EngineConfig
import com.google.ai.edge.litertlm.Message
import java.io.File

/**
 * On-phone brain when the PC is gone. No tools. Typed LiteRT-LM 0.13.1 + Gemma 4 E2B.
 */
class GemmaEngine {
    private val lock = Any()
    private var engine: Engine? = null
    private var conversation: Conversation? = null
    private var loadedSystem = ""
    private var sees = false

    fun loaded(): Boolean = synchronized(lock) { engine != null }

    fun unload() {
        synchronized(lock) { unloadUnsafe() }
    }

    /** Cancel in-flight on-device generation without tearing down loaded weights. */
    fun cancel() {
        synchronized(lock) {
            runCatching { conversation?.cancelProcess() }
        }
    }

    /** Drop the in-flight Gemma thread. The weights stay loaded. */
    fun resetTalk() {
        synchronized(lock) {
            runCatching { conversation?.close() }
            conversation = null
            loadedSystem = ""
        }
    }

    private fun unloadUnsafe() {
        runCatching { conversation?.close() }
        conversation = null
        runCatching { engine?.close() }
        engine = null
        loadedSystem = ""
        sees = false
    }

    fun ensure(context: Context, model: File, system: String) {
        synchronized(lock) {
            if (engine != null && conversation != null && loadedSystem == system) return
            try {
                if (engine == null) {
                    engine = runCatching { openEngine(context, model, withVision = true) }
                        .onSuccess { sees = true }
                        .recoverCatching {
                            sees = false
                            openEngine(context, model, withVision = false)
                        }
                        .getOrThrow()
                }
                if (conversation == null || loadedSystem != system) {
                    runCatching { conversation?.close() }
                    conversation = engine!!.createConversation(
                        ConversationConfig(
                            systemInstruction = Contents.of(system),
                        ),
                    )
                    loadedSystem = system
                }
            } catch (exc: Exception) {
                unloadUnsafe()
                throw IllegalStateException(humanGemmaError(exc), exc)
            }
        }
    }

    private fun openEngine(context: Context, model: File, withVision: Boolean): Engine {
        val visionBackend = if (withVision) {
            runCatching { Backend.GPU() }.getOrElse { Backend.CPU() }
        } else {
            null
        }
        val cfg = EngineConfig(
            modelPath = model.absolutePath,
            backend = Backend.CPU(),
            visionBackend = visionBackend,
            maxNumImages = if (withVision) 4 else null,
            cacheDir = context.cacheDir.absolutePath,
        )
        val eng = Engine(cfg)
        try {
            eng.initialize()
        } catch (exc: Exception) {
            runCatching { eng.close() }
            throw exc
        }
        return eng
    }

    suspend fun reply(userText: String, onDelta: (String) -> Unit): String =
        reply(userText, imageJpeg = null, onDelta = onDelta)

    suspend fun reply(
        userText: String,
        imageJpeg: ByteArray?,
        onDelta: (String) -> Unit,
    ): String {
        val (conv, canSee) = synchronized(lock) {
            conversation to sees
        }
        if (conv == null) throw IllegalStateException("Gemma is not loaded.")
        if (imageJpeg != null && imageJpeg.isNotEmpty() && !canSee) {
            throw IllegalStateException(
                "Gemma's vision encoder didn't start on this phone. Talk still works; photos wait until the house is back.",
            )
        }
        val prompt = userText.trim().ifBlank { "Look at this photo and describe what you see." }
        val acc = StringBuilder()
        val flow = if (imageJpeg != null && imageJpeg.isNotEmpty()) {
            conv.sendMessageAsync(
                Contents.of(
                    Content.ImageBytes(imageJpeg),
                    Content.Text(prompt),
                ),
            )
        } else {
            conv.sendMessageAsync(prompt)
        }
        flow.collect { message ->
            val piece = extractText(message)
            if (piece.isNotEmpty()) {
                acc.append(piece)
                onDelta(piece)
            }
        }
        return acc.toString()
    }

    private fun extractText(message: Message): String {
        val texts = message.contents.contents
            .filterIsInstance<Content.Text>()
            .joinToString("") { it.text }
        return texts.ifBlank { message.toString() }
    }

    companion object {
        fun present(): Boolean = true
    }
}
