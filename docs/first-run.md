# First run

The first time you open Arelis, she asks two things.

## The folder

She asks which folder she may use. She can only read and write inside that
folder. You can add more folders later in Settings.

## The chat model

She looks at this PC (graphics memory, system memory, and free disk), then
recommends a chat model and downloads it. Nothing is sent to a paid chat
service. The file stays on this machine.

There are two sizes of the same model (each downloaded as 2 shard files):

- About 32.0 GB (`UD-IQ4_XS`). This is the usual choice on a 12 GB graphics card.
- About 28.7 GB (`UD-IQ3_XXS`). This is the smaller build when memory is tight, or when she
  cannot read how much graphics memory this PC has.

She also fetches a smaller picture file (`mmproj-BF16.gguf`, ~0.9 GB) next to it, so she can look at images
you send.

You need enough free space on the same drive as her models folder, a bit more
than the download size.

## If the connection drops

The unfinished file stays on disk. Open Arelis again and continue. She picks
up from where it stopped, and does not start the download over.

If you close the window before the download finishes, the next launch asks
again. The unfinished file is still there.

Once the file is on this PC, she does not ask again.

## After that

Talk as you normally would. Those chats are saved. Open History
(Ctrl+Shift+F) later to find one and continue it. See
[chat-history.md](chat-history.md).
