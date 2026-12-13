# Voice

Talking and listening both come bundled in the Windows installer. If
you're running from a source checkout, you'll need
`pip install -e ".[voice]"` first.

There are exactly three listen modes (no fourth hiding somewhere):

| Control | Mode |
|---|---|
| **Hey Arelis**, or the two-arcs button / Ctrl+Shift+M | Conversation. She talks back. Say **goodbye** to hang up. |
| Mic button / Ctrl+M | Dictation into the composer. Doesn't send anything on its own. |
| Idle, after hangup | Wake-only. Deaf to ordinary speech, including a bare **Arelis**. |

## What actually happens when you say something

| You say | What happens |
|---|---|
| **Hey Arelis** or **Hey Arelis, what's the weather** | She enters conversation mode, same as pressing the two-arcs talk button. Anything after her name in that same clip counts as the first turn. |
| **Goodbye**, **that's all**, **stop listening**, **go to sleep** | She hangs up. Wake detection stays on in the background. Just say **Hey Arelis** again when you want her back. Whatever room you were in stays put. |
| **Stop**, **be quiet**, **shut up** | She cuts off mid-turn. Works in conversation, on a one-shot wake, and while you are dictating, if a turn or a card is live. |
| **Pause**, **hold on** | Freezes her Chrome drive. The page stays. In Reality with no live drive, **pause** is still the sim. |
| **Go**, **resume**, **keep going** | Continues a held drive. After a stop, **keep going** is ordinary talk. |
| **Yes** / **no** (or **allow** / **deny**) | Resolves an open card. Sodium paints it. Filament (testing) asks out loud, and a spoken yes is the approval. Sends, deletes, and calendar writes wait for that yes. A calendar change you already named does not, except a delete. Pay still waits. |
| **What did you say**, **I didn't hear that**, **say that again** | Replays the last spoken answer. No new turn. "What did I say about X" still searches History. |
| A bare **Arelis**, **Hi Arelis**, **Okay Arelis**, or her name mentioned in passing | Nothing happens. Those trigger too easily during a call or while you're just talking in a room. |

A real match is meant to be unmistakable: the talk button latches on,
flares, and the composer or empty session shows **listening**. A bare
**Hey Arelis** with nothing after it still latches. No new chat
starts; she waits for the next sentence with the two-arcs lit.
Close-to-tray keeps that ear open (hangs up talk, stays on wake).
Quit from the tray is what actually stops the mic.
From there it's just ordinary conversation until you say goodbye (or
toggle the button / Ctrl+Shift+M). If an allow / deny card is up on
screen, the mic stays live specifically for **allow** or **deny**.
Anything else gets ignored, including a hangup attempt, until you've
actually decided on the card.

Conversation speech-to-text runs on Sherpa-ONNX Zipformer, not
Whisper. The default pack is Kroko 2025 (mixed case, with
punctuation); the 2023 LibriSpeech pack is the fallback if Kroko
isn't available. Sherpa has a habit of mishearing mail-related words:
"email" sometimes comes out as a French-sounding name, "inbox" as
two separate words. Isolated ah / um / er get dropped. The default Whisper ear uses a
small beam and a short hotword list (plus, Stop) so "two plus two"
is less likely to come back as "2 Please 2". If that mix-up still
lands, "please" between two numbers is repaired to "plus". A near-miss
that matches a name from the last few turns (tighten / Titan, your
rope / Europa) is rewritten before intent or the model see it. Wake-word
matching runs on a completely separate engine and doesn't get this same
repair pass.

The end of an utterance is a short Silero pause plus Pipecat Smart
Turn v3 when `models/smart_turn/` is present. If that ONNX is missing,
she falls back to longer silence windows.

Those weights are not in the setup `.exe`. First open fetches Sherpa,
Kokoro (~300 MB), Silero, and Smart Turn (~8 MB) with the chat model.
Until they are on disk and loaded, wake stays off and the idle line
says **getting the ear…**, not **say "hey arelis"**. Both
speech-to-text and text-to-speech run on the CPU; the GPU stays on
the model server.

If you're on a headset, talking over her counts as the start of a new
turn: she stops talking, and whatever you said becomes the question.
A short pause after **Stop.** is still the same ask, so "Stop. What's
two plus two?" is heard as one question, not as a bare stop followed
by the rest.
In conversation she skips the model's thinking phase, including when
a tool is needed, so the first sentence of the answer can start
playing as soon as it exists rather than after the whole reply is
done.

`voice.conversation.barge_in` controls when talking over her is
allowed. The default is `headset`: barge-in is armed only when the
current output device looks like a headset or headphones (names such
as Headset, Headphones, AirPods, or Bluetooth hands-free). On
speakers, or an output she cannot recognise, her own voice would
reach the microphone with no echo cancellation, so she will not
interrupt herself. Press **Stop**, or use a headset, until echo
cancellation lands. `always` keeps today's behaviour on any device,
including speakers. `off` turns playback interrupts off entirely.
The **Stop** button and **Hey Arelis** still work in every mode. If
you do leave barge-in on for speakers, set
`conversation.barge_in_as_turn: false` so a clip that picks up both
her voice and yours stays control-only (interpreted as stop / allow
/ deny rather than a new question).

Every wake and conversation decision gets logged to `logs/voice.log`,
even with `voice.debug` turned off: things like `wake_heard`,
`wake_ack`, `wake_drop`, `barge_in`, `smart_turn`,
`utterance_dropped`. The full raw VAD firehose only gets written when
`voice.debug` is actually set to true.

## Switching the speech-to-text engine

The default ear is Whisper (`faster-whisper`, `base`, int8 on CPU). To try
NVIDIA Parakeet TDT 0.6B v3 instead, add this to `data/config.local.yaml`
and restart Arelis:

```yaml
voice:
  stt:
    engine: parakeet
```

Parakeet is opt-in until a bench says otherwise. It is not a tool or a
chat routing setting, and it is not in Settings. The first time you use
it, Arelis downloads about 487 MB from the official sherpa-onnx release
(`sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2`), checks the size
and SHA-256, and unpacks it into the user models folder
(`models/parakeet/`). A progress line shows how far the download has
got. The weights are never shipped in the repo or the installer. If the
download is stopped or fails, she says so and keeps using Whisper. A
pack that is already on disk is not downloaded again.

Parakeet and sherpa-onnx licences are listed in [THIRD_PARTY.md](../THIRD_PARTY.md).

`voice.stt.backend: sherpa` is a separate choice: the live Zipformer
stream, not Parakeet.

## Phrase matching (`arelis/voice/wake.py`)

A wake requires **Hey** (or Whisper's occasional mishearing of it as
**Hay** / **Hair** / **Hier** / **Pay**), followed by a tight list of
accepted name variants: arelis, airelyse, aurelis, arrelis, arilis,
rellis, relus, relics, and a few mashed one-word spellings
(Hierrallus, Hayorellus). Mid-clip matching only looks for **Hey** /
**Hay** plus the name. A clip that *opens* with **Pay** / **Hair** /
**Here** plus her name also counts. "Here we go" does not.
Near-miss cousins that overlap with normal speech ("or Ellis,"
"air Elise") are deliberately not accepted.

Idle Whisper clips are never given the `initial_prompt: "Hey Arelis"`
hint, on purpose. That prompt was actually getting echoed back out
of background noise and registering as a false wake. Wake starts as
soon as Sherpa is up; Whisper can still be phoning HuggingFace.

## Engines involved

| Job | Engine |
|---|---|
| Idle wake (**Hey Arelis**) | faster-whisper until `models/wake/hey_arelis.onnx` exists, then openwakeword running on that ONNX. Whatever's left in the same audio clip becomes the first turn. |
| Voice activity detection | Silero VAD |
| End of turn | Smart Turn v3, after a short pause, with a `500 ms` default `wake_silence` window and a 1400 ms silence ceiling (`voice.conversation.end_silence_ms`) even if it thinks you are still mid-thought. A fixed silence window if that ONNX file is missing. Raise the ceiling in config if you pause longer. |
| Conversation + dictation (Ctrl+M) | faster-whisper by default (`voice.stt.engine: whisper`). Set `engine: parakeet` to use NVIDIA Parakeet TDT 0.6B v3 (int8, CPU via sherpa-onnx) on the finished clip. `backend: sherpa` still selects the live Kroko Zipformer ear. |
| Speech output | Kokoro-82M (`af_heart` voice): the first clause of a reply can start before the first sentence has finished generating. Later sentences stay whole, and neighboring ones can share a clip. A short leftover after the opening is held so she does not say four words and stall. Falls back to Piper Jenny if Kokoro can't run |

If you're training your own wake model, train it on **Hey Arelis**
specifically, not the bare name alone. The openwakeword package is
kept as an optional extra simply because there's no freely
downloadable `hey_arelis.onnx` out there to bundle.

Porcupine isn't used anywhere in this codebase, for what it's worth.

## Code map

| File | Job |
|---|---|
| `arelis/voice/prepare.py` | First-open / first-talk fetch; idle stays on **getting the ear…** until ready |
| `arelis/voice/wake.py` | The compound-phrase matching regex |
| `arelis/voice/openwake.py` | Optional ONNX-based wake detection, once `models/wake/hey_arelis.onnx` exists |
| `arelis/ui/voice_control.py` | Manages WAKE / CONVERSATION / DICTATE states |
| `arelis/ui/app.py` | `_on_wake_detected` latches into conversation mode |
| `arelis/voice/telemetry.py` | `record_always` / `record_wake`: always writes to `logs/voice.log` |
| `arelis/voice/stt.py` | No prompt-seeding on wake clips; mail-word repair applied during conversation and dictation |
| `arelis/voice/sherpa_stt.py` | The live Kroko session, with the 2023 pack as fallback |
| `arelis/voice/parakeet_stt.py` | Opt-in Parakeet TDT v3 int8 engine, first-use download |
| `arelis/voice/smart_turn.py` | Pipecat Smart Turn v3 ONNX |
| `arelis/voice/whisper_mel.py` | Whisper-compatible mel spectrogram, used for Smart Turn |
| `arelis/voice/speech_text.py` | Extracts an opening clause, then whole sentences, for TTS to start on |
| `arelis/voice/kokoro_tts.py` | Kokoro-82M (`af_heart`), running on CPU |
| `arelis/voice/vad.py` / `silero_vad.py` | Live speech onset and end-point detection |
