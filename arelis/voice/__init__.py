from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from arelis.core.bus import EventBus
from arelis.core.events import Event, EventType
from arelis.core.turn_telemetry import log_span, turn_telemetry_enabled
from arelis.paths import outputs_dir
from arelis.voice.speech_text import (
    heard_sentence_count,
    next_speakable_units,
    prepare_spoken_text,
    split_sentences,
)
from arelis.voice.stt import SpeechToText
from arelis.voice.tts import TextToSpeech
from arelis.voice.wake import match_wake

log = logging.getLogger(__name__)

# Synthesized clips accumulate one per sentence, so the directory is pruned
# rather than left to grow for the life of the install.
_KEEP_CLIPS = 24


def stt_enabled(config: dict[str, Any]) -> bool:
    """True when speech input should be offered at all.

    voice.enabled is the master switch and each direction has its own toggle
    under it, so the mic can work with playback off and the other way round.
    Both sub-toggles default to true: turning voice on and getting neither
    direction would be the more surprising default.
    """
    if os.environ.get("ARELIS_TEST_NO_STT", "").strip() in ("1", "true", "yes"):
        # Test runs: room audio transcribed by Whisper skewed the streaming timings.
        return False
    voice = config.get("voice", {})
    return bool(voice.get("enabled")) and bool(voice.get("stt", {}).get("enabled", True))


def tts_enabled(config: dict[str, Any]) -> bool:
    voice = config.get("voice", {})
    return bool(voice.get("enabled")) and bool(voice.get("tts", {}).get("enabled", True))


class VoiceService:
    """Wires STT and TTS to the event bus.

    Both directions are event driven and neither touches an audio device. The
    device side lives on the Qt thread in arelis.ui.audio, hands a recorded WAV
    to ingest_audio, and plays whatever VOICE_AUDIO_READY points at. That split
    is deliberate: Qt owns audio, the bus owns coordination.

    Spoken replies stream from ASSISTANT_DELTA: each completed sentence is
    synthesized as soon as it is stable, so audio can start while the answer is
    still growing. VOICE_SPEAK remains the terminal hand-off (flush +
    VOICE_SPEECH_DONE) and the path for non-stream producers such as SMS cues.
    """

    def __init__(self, bus: EventBus, config: dict[str, Any]) -> None:
        self.bus = bus
        self.config = config
        self.enabled = bool(config.get("voice", {}).get("enabled"))
        self.stt_enabled = stt_enabled(config)
        self.tts_enabled = tts_enabled(config)
        self.stt = SpeechToText(config)
        self.tts = TextToSpeech(config)
        tts_cfg = config.get("voice", {}).get("tts", {})
        # 0 means no limit. Length is handled by letting the user interrupt,
        # not by cutting the answer; this stays as a runaway guard only.
        self.max_spoken_chars = int(tts_cfg.get("max_chars", 0) or 0)
        self.keep_recordings = bool(config.get("voice", {}).get("keep_recordings", False))
        # Spoken replies are for conversation mode only. Typed chat and
        # dictation stay text-only; the window flips this when the two-arcs
        # toggle (or the wake word) enters conversation.
        self.speak_enabled = False
        self._speak_seq = 0
        self._speak_cancelled = 0
        self._speak_lock = asyncio.Lock()
        # Wake start and conversation-mode both call preload(). Without a lock
        # both see "not loaded" and the rail prints Loading/Ready twice.
        self._preload_lock = asyncio.Lock()
        # False until preload finishes. The glass must not say "say hey arelis"
        # while Whisper is still downloading — that is the first-run lie.
        self.ear_ready = not self.stt_enabled
        # The bus dispatches handlers concurrently, so delta/retract/speak must
        # not race on the stream buffer even though Piper itself is serialized
        # under _speak_lock.
        self._stream_lock = asyncio.Lock()
        self._out_dir = outputs_dir() / "voice"
        # Live answer buffer for streaming TTS. Cleared on retract / speak done.
        self._stream_raw = ""
        self._spoken_count = 0
        self._stream_utterance = 0
        self._stream_clips = 0
        self._stream_open = False
        # Sentences that already reached VOICE_AUDIO_READY. Retract forgets
        # the live buffer so a replacement is not glued on, but these stay
        # so a restated prefix is not synthesized again.
        self._heard_sentences: list[str] = []
        self._pending: list[tuple[str, bool]] = []
        self._drain_task: asyncio.Task[None] | None = None
        self._live_bridge = None
        self._stt_progress = None
        self._stt_progress_shown = False
        self._stt_cancelled = False
        if self.tts_enabled:
            bus.subscribe(EventType.ASSISTANT_DELTA, self.on_delta)
            bus.subscribe(EventType.ASSISTANT_RETRACT, self.on_retract)
            # A tool round no longer retracts the bubble. This is the speech
            # half of that old retract: drop the draft so it is not read and
            # then read again as the answer.
            bus.subscribe(EventType.TOOL_START, self.on_tool_start)
            bus.subscribe(EventType.VOICE_SPEAK, self.on_speak)
            bus.subscribe(EventType.ERROR, self.on_turn_error)
            bus.subscribe(EventType.TURN_CANCEL, self.on_turn_cancel)

    # ---------------------------------------------------------------- output

    def _speak_language(self) -> str:
        from arelis.talk_language import active_reply_language

        return active_reply_language(self.config)

    def cancel_speech(self) -> None:
        """Abandon the reply being synthesized, at the next sentence boundary.

        Cutting playback alone is not enough. The player drops the clips it
        already holds, but this loop keeps rendering the rest of the answer, and
        every one of those sentences delays the terminal event conversation mode
        is waiting on before it reopens the microphone. On a ten sentence answer
        that is the difference between resuming now and resuming in ten seconds.

        Safe to call from the Qt thread: it stores an int the coroutine reads
        between sentences, so there is nothing to await and no lock to take.
        """
        self._speak_cancelled = self._speak_seq
        self._pending.clear()
        # Same Stop path also aborts a first-use STT download in the worker.
        self._stt_cancelled = True

    async def on_delta(self, event: Event) -> None:
        """Queue completed sentences from a live answer for synthesis.

        Returns after only a short critical section. Piper runs on a background
        drain task so a slow sentence does not stall later deltas (or the chat
        paint that shares the bus dispatch).
        """
        if not self.tts_enabled or not self.speak_enabled:
            return
        if self.config.get("_phone_turn"):
            return
        chunk = event.payload.get("text") or ""
        if not chunk:
            return
        async with self._stream_lock:
            self._stream_raw += chunk
            self._queue_from_buffer(finalize=False)
            self._ensure_drain()

    async def on_tool_start(self, event: Event) -> None:
        """Cancel TTS of this turn's streamed draft when its tool starts.

        The bubble stays. ``on_retract`` is the cancel a retract used to
        run for that speech: clear the buffer, drop queued sentences, and
        mark the utterance cancelled. Playback clips already in the player
        are dropped on the Qt side, same as a retract.

        Main only did this when the turn had streamed. A tool start from
        another turn (SMS ingest, a slash command) does not carry
        ``draft_speech``. A phone turn does not feed the desktop speaker,
        same as ``on_delta`` and ``on_speak``.
        """
        if not event.payload.get("draft_speech"):
            return
        if self.config.get("_phone_turn"):
            return
        await self.on_retract(event)

    async def on_retract(self, event: Event) -> None:
        """Drop buffered and queued speech for text the chat just withdrew.

        The clear has to happen before this handler awaits. A retract and the
        next delta are both already on the bus, and the drain wait is an await,
        so the next chunk would otherwise append to the withdrawn text.
        """
        async with self._stream_lock:
            if not self.tts_enabled or not self.speak_enabled:
                self._reset_stream(keep_cancel=False)
                return
            was_open = self._stream_open
            utterance = self._stream_utterance
            clips = self._stream_clips
            # Clear before yielding. The bus already has the next delta queued,
            # and that handler appends to this buffer while we wait on the drain.
            # Withdrawing only the chat line left "done" here, and the reply
            # that replaced it was synthesized as "doneBoston...".
            self._drop_withdrawn_speech()
            stale = self._drain_task
        if stale is not None and not stale.done():
            # Let the in-flight sentence see the cancel flag and drop itself.
            # Do not cancel the task: the real reply queues onto this same
            # drain while it is still finishing, and cancelling it drops both.
            try:
                await stale
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Voice TTS drain failed")
        if was_open:
            # Conversation mode may already have armed on the first clip. Close
            # the speak cycle even when cancel left nothing more to render.
            self.bus.publish_nowait(
                Event(
                    EventType.VOICE_SPEECH_DONE,
                    {"utterance": utterance, "clips": clips},
                )
            )

    async def on_turn_error(self, event: Event) -> None:
        """A failed turn never reaches VOICE_SPEAK; close any open speak cycle."""
        if event.payload.get("scope") == "voice":
            return
        async with self._stream_lock:
            # Heard prefix is for a same-turn replacement. This turn is dead.
            # Retract would keep it and silence a later turn that starts
            # with the same first sentence.
            self._heard_sentences = []
            open_stream = self._stream_open
        if not open_stream:
            async with self._stream_lock:
                self._reset_stream(keep_cancel=False)
            return
        await self.on_retract(event)

    async def on_turn_cancel(self, event: Event) -> None:
        """A stopped turn is over. Heard prefix is not for the next reply.

        Retract and tool-start keep heard so a same-turn replacement can
        skip restated sentences. Cancel is a new turn, so the whole speak
        cycle resets. Leaving Titan on the list made the next opener silent.
        """
        async with self._stream_lock:
            was_open = self._stream_open
            utterance = self._stream_utterance
            clips = self._stream_clips
            self.cancel_speech()
            self._reset_stream(keep_cancel=False)
        if was_open:
            self.bus.publish_nowait(
                Event(
                    EventType.VOICE_SPEECH_DONE,
                    {"utterance": utterance, "clips": clips},
                )
            )

    async def on_speak(self, event: Event) -> None:
        """Finish (or fully speak) an answer, then publish VOICE_SPEECH_DONE.

        When deltas already streamed some sentences, this flushes the remainder
        from the authoritative final text and closes the cycle. When nothing
        was streamed (SMS cues, one-sentence answers held until the end), this
        is the whole speak path, same contract as before.
        """
        if not self.tts_enabled or not self.speak_enabled:
            return
        if self.config.get("_phone_turn"):
            return
        clips = 0
        utterance = 0
        try:
            final_text = event.payload.get("text") or ""
            lang = self._speak_language()
            spoken = prepare_spoken_text(
                final_text, max_chars=self.max_spoken_chars, language=lang
            )
            async with self._stream_lock:
                stream_open = self._stream_open
            if not spoken and not stream_open:
                return
            problem = self.tts.problem()
            if problem:
                await self._status(f"Voice output unavailable: {problem}")
                return

            if stream_open:
                # Authoritative final text may differ slightly from the delta
                # buffer (Sources list, citation append). Rebase on it and only
                # synthesize units not already spoken.
                async with self._stream_lock:
                    self._stream_raw = final_text
                    self._queue_from_buffer(finalize=True)
                    self._ensure_drain()
                    utterance = self._stream_utterance
                await self._await_drain()
                async with self._stream_lock:
                    clips = self._stream_clips
                    utterance = self._stream_utterance or utterance
                return

            async with self._speak_lock:
                self._speak_seq += 1
                utterance = self._speak_seq
                already = heard_sentence_count(
                    spoken, self._heard_sentences, language=lang
                )
                sentences, _ = next_speakable_units(
                    spoken, already, finalize=True, language=lang
                )
                if not sentences and not already and spoken:
                    sentences = [spoken]
                self._prune_clips()
                for index, sentence in enumerate(sentences):
                    if self._speak_cancelled >= utterance:
                        break
                    out = self._out_dir / f"reply_{utterance:04d}_{index:03d}.wav"
                    try:
                        path = await self.tts.synthesize(sentence, out, language=lang)
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        log.exception("Synthesis failed")
                        await self._status(f"Voice output failed: {exc}")
                        return
                    clips += 1
                    envelope = await _compute_envelope(path)
                    if index == 0 and turn_telemetry_enabled(self.config):
                        log_span("tts_first", utterance=utterance, chars=len(sentence), streamed=0)
                    await self.bus.publish(
                        Event(
                            EventType.VOICE_AUDIO_READY,
                            {
                                "path": str(path),
                                "utterance": utterance,
                                "index": index,
                                "final": index == len(sentences) - 1,
                                "text": sentence,
                                "envelope": envelope,
                            },
                        )
                    )
        finally:
            async with self._stream_lock:
                self._reset_stream(keep_cancel=False)
            # publish_nowait, not await publish: this also has to run when the
            # task is being cancelled, and an await in a finally during
            # cancellation is not guaranteed to reach the other side.
            self.bus.publish_nowait(
                Event(
                    EventType.VOICE_SPEECH_DONE,
                    {"utterance": utterance, "clips": clips},
                )
            )

    def _queue_from_buffer(self, *, finalize: bool) -> None:
        lang = self._speak_language()
        prepared = prepare_spoken_text(
            self._stream_raw, max_chars=self.max_spoken_chars, language=lang
        )
        # Every queue, not only the first. A chunked restatement completes
        # sentence 2 after sentence 1 already advanced _spoken_count; that
        # later sentence still has to be checked against the heard prefix.
        already = max(
            self._spoken_count,
            heard_sentence_count(
                prepared, self._heard_sentences, language=lang
            ),
        )
        self._spoken_count = already
        # The first unit of a reply may be an opening clause, not a full
        # sentence, so Kokoro can synthesize a short first clip at about
        # 30 ms/char. Later units stay whole sentences.
        units, spoken = next_speakable_units(
            prepared, already, finalize=finalize, language=lang
        )
        if not units:
            return
        if not self._stream_open:
            self._speak_seq += 1
            self._stream_utterance = self._speak_seq
            self._stream_open = True
            self._stream_clips = 0
            if turn_telemetry_enabled(self.config):
                log_span(
                    "tts_queued",
                    utterance=self._stream_utterance,
                    chars=len(units[0]),
                    finalize=int(finalize),
                )
        last_i = len(units) - 1
        for offset, sentence in enumerate(units):
            is_final = finalize and offset == last_i
            self._pending.append((sentence, is_final))
        self._spoken_count = spoken

    def _ensure_drain(self) -> None:
        task = self._drain_task
        if task is None or task.done():
            self._drain_task = asyncio.create_task(
                self._drain_pending(), name="arelis-voice-tts-drain"
            )

    async def _await_drain(self) -> None:
        task = self._drain_task
        if task is not None and not task.done():
            try:
                await task
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Voice TTS drain failed")

    async def _drain_pending(self) -> None:
        """Synthesize queued sentences without holding the bus dispatch."""
        async with self._speak_lock:
            # Keep prune on the loop: a background to_thread here has deadlocked
            # under pytest's asyncio runner (executor wait with no worker
            # progress), and the directory walk is cheap compared to Piper.
            self._prune_clips()
            while self._pending:
                sentence, is_final = self._pending.pop(0)
                utterance = self._stream_utterance
                if not utterance or self._speak_cancelled >= utterance:
                    self._pending.clear()
                    return
                index = self._stream_clips
                out = self._out_dir / f"reply_{utterance:04d}_{index:03d}.wav"
                try:
                    path = await self.tts.synthesize(
                        sentence, out, language=self._speak_language()
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log.exception("Synthesis failed")
                    self._pending.clear()
                    await self._status(f"Voice output failed: {exc}")
                    return
                if self._speak_cancelled >= utterance:
                    # This sentence was withdrawn. Keep going: a reply that
                    # arrived while it was synthesizing is queued behind it
                    # and has a newer utterance the cancel flag does not cover.
                    continue
                self._stream_clips += 1
                self._heard_sentences.extend(
                    split_sentences(sentence, language=self._speak_language())
                    or [sentence]
                )
                envelope = await _compute_envelope(path)
                if index == 0 and turn_telemetry_enabled(self.config):
                    log_span("tts_first", utterance=utterance, chars=len(sentence), streamed=1)
                await self.bus.publish(
                    Event(
                        EventType.VOICE_AUDIO_READY,
                        {
                            "path": str(path),
                            "utterance": utterance,
                            "index": index,
                            "final": is_final,
                            "text": sentence,
                            "envelope": envelope,
                        },
                    )
                )

    def _drop_withdrawn_speech(self) -> None:
        """Forget TTS state for the utterance being withdrawn.

        Caller holds ``_stream_lock``. Pending clips are dropped and the
        in-flight sentence is marked cancelled. The text buffer goes too,
        so a later delta cannot prepend the withdrawn word to the reply.
        Sentences that already reached the player stay in
        ``_heard_sentences`` so a restated replacement is not replayed.
        """
        self._stream_raw = ""
        self._spoken_count = 0
        self._stream_open = False
        self._stream_utterance = 0
        self._stream_clips = 0
        self.cancel_speech()

    def _reset_stream(self, *, keep_cancel: bool) -> None:
        self._stream_raw = ""
        self._spoken_count = 0
        self._stream_utterance = 0
        self._stream_clips = 0
        self._stream_open = False
        self._heard_sentences = []
        self._pending.clear()
        if not keep_cancel:
            # Allow the next reply to speak; leave cancel sticky only across a
            # retract that shares the same speak_seq until reset here.
            pass

    # ----------------------------------------------------------------- input

    async def ingest_audio(
        self,
        audio_path: str | Path,
        *,
        deliver: str = "turn",
        proceed: Callable[[], bool] | None = None,
        strip_wake: bool = False,
    ) -> str:
        """Transcribe a recorded clip and put it into the pipeline.

        deliver is "turn" for speech that should become a message, which
        publishes VOICE_TRANSCRIPT and lets the orchestrator start a normal
        turn; "dictate" for speech that should only land in the composer;
        "control" for a clip captured while she is speaking (stop, allow,
        deny, pause, go only); "follow" for his words while a turn is
        awaiting or busy and she is quiet; or "wake" for
        always-listen clips that are transcribed but not published (the
        window decides whether the wake phrase matched).

        strip_wake peels a leading Hey Arelis (openWakeWord remainder-of-clip)
        so the first conversation turn is the command, not the greeting.

        proceed aborts after the STT lock is taken when a wake clip has been
        superseded (conversation took the mic). Without that, ambient wake
        jobs pile up on the lock and conversation hears nothing for minutes.

        Nothing here can leave a turn hanging: the transcript is what starts
        one, so every failure path returns before the orchestrator is involved
        and reports itself as an ERROR or a STATUS instead.
        """
        path = Path(audio_path)
        if not self.stt_enabled:
            await self._status("Voice input is off. Set voice.enabled and voice.stt.enabled.")
            return ""
        if not self.stt.available():
            await self._error(
                "Speech recognition is not available. "
                'Install the voice extra: pip install -e ".[voice]"'
            )
            return ""
        if not await asyncio.to_thread(path.exists):
            await self._status(f"Nothing to transcribe: {path} is missing.")
            return ""

        if not self.stt.loaded():
            await self._status("Getting the ear…")
        self._bind_stt_progress()
        self._bind_stt_cancel()
        try:
            stt_t0 = time.perf_counter()
            text = (
                await self.stt.transcribe(path, proceed=proceed, purpose=deliver)
            ).strip()
            notice = self.stt.take_fallback_notice()
            if notice:
                await self._status(notice)
            stt_ms = int((time.perf_counter() - stt_t0) * 1000)
            if turn_telemetry_enabled(self.config):
                log_span(
                    "stt",
                    ms=stt_ms,
                    chars=len(text),
                    deliver=deliver,
                    loaded=self.stt.loaded(),
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("Transcription failed")
            notice = self.stt.take_fallback_notice()
            if notice:
                await self._status(notice)
            await self._error(f"Could not transcribe that: {exc}")
            return ""
        finally:
            self._clear_stt_progress()
            self._clear_stt_cancel()
            # The clip has served its purpose either way, and these are the only
            # recordings of the user's voice the app ever writes to disk, so
            # they go unless the user asked to keep them for debugging.
            if not self.keep_recordings:
                await asyncio.to_thread(_remove, path)

        if not text:
            if deliver != "wake":
                log.warning("Voice: transcription empty (deliver=%s)", deliver or "turn")
                await self._status("No speech detected.")
            return ""

        if strip_wake:
            text = _peel_wake(text)
            if not text:
                if deliver != "wake":
                    log.warning(
                        "Voice: transcription empty after wake peel (deliver=%s)",
                        deliver or "turn",
                    )
                    await self._status("No speech detected.")
                return ""

        if deliver == "wake":
            return text
        await self._publish_transcript(text, deliver=deliver)
        return text

    def start_live_stt(self) -> bool:
        """Begin a live Sherpa session. False means fall back to a WAV.

        Does not download a pack. If the Kroko/Zipformer files are not already
        on disk, conversation uses the existing clip path instead.
        """
        self.abort_live_stt()
        if not self.stt_enabled or not self.stt.available():
            return False
        resolved = getattr(self.stt, "resolved_backend", None)
        if callable(resolved) and resolved(purpose="turn") != "sherpa":
            return False
        try:
            from arelis.voice.sherpa_stt import LiveSherpaBridge, sherpa_files_present

            engine = self.stt._sherpa_engine()
            if not engine.loaded() and not sherpa_files_present(
                engine.model_dir, language=getattr(engine, "language", "en")
            ):
                return False
            bridge = LiveSherpaBridge(engine)
            bridge.start()
        except Exception:
            log.exception("Live Sherpa could not start")
            return False
        self._live_bridge = bridge
        log.info("Live Sherpa STT started")
        return True

    def feed_live_stt(self, pcm: bytes, sample_rate: int, channels: int) -> None:
        bridge = self._live_bridge
        if bridge is None or not pcm:
            return
        try:
            bridge.feed(pcm, sample_rate, channels)
        except Exception:
            log.exception("Live Sherpa feed failed")

    def abort_live_stt(self) -> None:
        bridge = self._live_bridge
        self._live_bridge = None
        if bridge is None:
            return
        abort = getattr(bridge, "abort", None)
        if callable(abort):
            abort()
            return
        try:
            bridge.finish(timeout=0.1)
        except Exception:
            pass

    async def finish_live_stt(
        self, *, deliver: str = "turn", strip_wake: bool = False
    ) -> str:
        """End the live session and publish like ingest_audio."""
        bridge = self._live_bridge
        self._live_bridge = None
        if bridge is None:
            return ""
        stt_t0 = time.perf_counter()
        try:
            text = (await asyncio.to_thread(bridge.finish)).strip()
        except Exception as exc:
            log.exception("Live Sherpa finish failed")
            await self._error(f"Could not transcribe that: {exc}")
            return ""
        from arelis.voice.stt import scrub_transcript, soften_stt_case

        text = soften_stt_case(scrub_transcript(text))
        stt_ms = int((time.perf_counter() - stt_t0) * 1000)
        if turn_telemetry_enabled(self.config):
            log_span(
                "stt",
                ms=stt_ms,
                chars=len(text),
                deliver=deliver,
                live=1,
                loaded=True,
            )
        if strip_wake:
            text = _peel_wake(text)
        if not text:
            if deliver != "wake":
                log.warning("Voice: live transcription empty (deliver=%s)", deliver or "turn")
                await self._status("No speech detected.")
            return ""
        await self._publish_transcript(text, deliver=deliver)
        return text

    async def _publish_transcript(self, text: str, *, deliver: str) -> None:
        # follow has to keep its deliver. A bare transcript while a turn
        # is open is barge-in and cancels the call. That is the wrong
        # path for a pause in the middle of a sentence.
        if deliver in {"dictate", "control", "follow"}:
            await self.bus.publish(
                Event(EventType.VOICE_TRANSCRIPT, {"text": text, "deliver": deliver})
            )
        else:
            await self.bus.publish(Event(EventType.VOICE_TRANSCRIPT, {"text": text}))

    async def warm_wake(self) -> None:
        """Sherpa + Kokoro. Whisper can finish later, it must not block speech."""
        if self.stt_enabled and self.stt.available():
            async with self._preload_lock:
                try:
                    await asyncio.to_thread(self.stt.ensure_sherpa)
                except Exception as exc:
                    log.warning("Sherpa wake warm failed: %s", exc)
        self.ear_ready = True
        await self._warm_tts()

    async def _warm_tts(self) -> None:
        if not self.tts_enabled:
            return
        problem = self.tts.problem()
        if problem:
            return
        warm = self._out_dir / "_tts_warm.wav"
        try:
            warm_line = "准备好了。" if self._speak_language() == "zh" else "Ready."
            await self.tts.synthesize(warm_line, warm, language=self._speak_language())
        except Exception as exc:
            log.warning("TTS warm-up failed: %s", exc)
        finally:
            await asyncio.to_thread(_remove, warm)

    async def preload(self) -> None:
        """Warm the speech model and TTS so the first exchange is not the slow one."""
        await self.warm_wake()
        async with self._preload_lock:
            try:
                await self._preload_ear()
            finally:
                self.ear_ready = True

    async def _preload_ear(self) -> None:
        from arelis.voice.prepare import missing_voice_parts, prepare_voice_files

        missing = missing_voice_parts(self.config, allowed_only=True)
        need_warm = bool(
            self.stt_enabled and self.stt.available() and not self.stt.loaded()
        )
        announced = False
        if missing or need_warm:
            await self._status(
                "Getting the voice files, then I'll hear you."
                if missing
                else "Warming the ear…"
            )
            announced = True
        self._bind_stt_progress()
        self._bind_stt_cancel()
        try:
            if missing:
                await asyncio.to_thread(prepare_voice_files, self.config, self._stt_progress)
            if not (self.stt_enabled and self.stt.available()):
                return
            try:
                await self.stt.preload()
            except Exception as exc:
                log.warning("Speech model preload failed: %s", exc)
                await self._status(f"Could not get the ear: {exc}")
                return
            notice = self.stt.take_fallback_notice()
            if notice:
                await self._status(notice)
            if announced and self.stt.loaded():
                await self._status("I'm listening. Say Hey Arelis.")
        finally:
            self._clear_stt_progress()
            self._clear_stt_cancel()

    # ----------------------------------------------------------------- misc

    def _bind_stt_progress(self) -> None:
        """Push first-use download bytes to the existing progress line."""
        loop = asyncio.get_running_loop()
        last = {"t": 0.0}

        def progress(status: str, done: int, total: int) -> None:
            now = time.monotonic()
            is_edge = done <= 0 or (total > 0 and done >= total)
            if not is_edge and now - last["t"] < 0.4:
                return
            last["t"] = now
            self._stt_progress_shown = True

            def emit() -> None:
                self.bus.publish_nowait(
                    Event(
                        EventType.STATUS,
                        {"message": status, "progress": True},
                    )
                )

            try:
                loop.call_soon_threadsafe(emit)
            except RuntimeError:
                emit()

        self._stt_progress_shown = False
        self._stt_progress = progress
        setter = getattr(self.stt, "set_progress", None)
        if callable(setter):
            setter(progress)

    def _clear_stt_progress(self) -> None:
        setter = getattr(self.stt, "set_progress", None)
        if callable(setter):
            setter(None)
        self._stt_progress = None
        shown = self._stt_progress_shown
        self._stt_progress_shown = False
        if not shown:
            # Whisper (and any path that never drew a download line) must
            # not publish a progress clear; that would hide an image line.
            return
        try:
            self.bus.publish_nowait(
                Event(EventType.STATUS, {"message": "", "progress": "clear"})
            )
        except Exception:
            # Best-effort: the download already finished or failed, and a
            # closed bus in finally must not mask that result.
            pass

    def _stt_is_cancelled(self) -> bool:
        return bool(self._stt_cancelled)

    def _bind_stt_cancel(self) -> None:
        # A prior Stop (for speech, not this clip) must not abort this fetch.
        self._stt_cancelled = False
        setter = getattr(self.stt, "set_cancelled", None)
        if callable(setter):
            setter(self._stt_is_cancelled)

    def _clear_stt_cancel(self) -> None:
        setter = getattr(self.stt, "set_cancelled", None)
        if callable(setter):
            setter(None)
        self._stt_cancelled = False

    async def _status(self, message: str) -> None:
        await self.bus.publish(Event(EventType.STATUS, {"message": message}))

    async def _error(self, message: str) -> None:
        # scope marks this as a failure of the voice pipeline rather than of a
        # turn. Voice ingest runs before any turn exists and can fail while an
        # unrelated typed turn is mid-flight, so the UI must not read it as
        # that turn's terminal event. See EventType.ERROR.
        await self.bus.publish(
            Event(EventType.ERROR, {"message": message, "scope": "voice"})
        )

    def _prune_clips(self) -> None:
        try:
            clips = sorted(
                self._out_dir.glob("reply_*.wav"), key=lambda p: p.stat().st_mtime
            )
        except OSError:
            return
        for stale in clips[:-_KEEP_CLIPS]:
            try:
                stale.unlink()
            except OSError:
                # Still held by the player, most likely. It will go next time.
                pass


def _peel_wake(text: str) -> str:
    """Strip a leading Hey Arelis so the remainder is the first turn."""
    remainder = match_wake(text)
    if remainder is None:
        return (text or "").strip()
    return remainder.strip()


def _remove(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


async def _compute_envelope(path: Path) -> Any:
    try:
        if path.stat().st_size <= 44:
            return None
        from arelis.ui.audio import wav_loudness_envelope
    except (OSError, ImportError):
        return None
    try:
        return await asyncio.to_thread(wav_loudness_envelope, path)
    # Envelope is optional lip-sync metadata; SpeechPlayer falls back cleanly when None.
    except Exception:
        return None


__all__ = [
    "VoiceService",
    "heard_sentence_count",
    "match_wake",
    "next_speakable_units",
    "prepare_spoken_text",
    "split_sentences",
    "stt_enabled",
    "tts_enabled",
]
