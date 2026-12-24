# Cutnote

**Mark the frame, say what should change, and watch the edit before anything is rendered.** Cutnote is a free, open-source review desk for Shorts, Reels, TikTok and long videos. It runs on your computer.

- **Notes that stay with their video.** Each round holds one video's open notes, with exact times and boxes.
- **Drafts instead of renders.** Your editing AI replies with a small text file. Cutnote plays it live over the original, and you keep or skip each change.
- **Made to save tokens.** The AI reads one short file and one picture instead of your whole library, and never re-renders the video just to show you an idea.
- **Private by default.** No account, no API key, no analytics.

[Releases](https://github.com/MarkwRowe/cutnote/releases) · [Source ZIP](https://github.com/MarkwRowe/cutnote/archive/refs/heads/main.zip) · [Agent setup](AGENTS.md) · [MIT license](LICENSE)

**Windows x64**. Look for `Cutnote.exe` under a release’s Assets. If listed, download the one file and double-click it. The first launch prepares a local copy of the editor. If Microsoft WebView2 is missing, Cutnote offers to install it. No terminal or AI assistant is required. If only source archives appear, that release has no packaged app. See the [Windows build guide](windows/README.md).

**Mac and Linux**. Use the source installation instructions below. The Windows preview uses its own library and excludes dictation.

**[▶ Watch the 18-second Cutnote demo](https://github.com/MarkwRowe/cutnote/raw/refs/heads/main/docs/cutnote-launch.mp4)** · MP4, 9.2 MB

[![Watch the Cutnote demo showing how to mark a sailboat and request a zoom](docs/workspace.png)](https://github.com/MarkwRowe/cutnote/raw/refs/heads/main/docs/cutnote-launch.mp4)

## Ask an agent to install it

Paste this into Claude Code or another agent with local terminal access.

> Set up https://github.com/MarkwRowe/cutnote on this computer. Follow AGENTS.md, run the installation check and tests, then open Cutnote for me. Keep my videos local.

Add “Enable local English dictation” to include voice notes. A chat assistant without file and terminal access can explain the steps but cannot install the app for you.

## Run it yourself

Install [Python 3.12](https://www.python.org/downloads/) with pip and venv. Download and extract the ZIP into a writable folder, or run `git clone https://github.com/MarkwRowe/cutnote.git` and `cd cutnote`.

| System | Start the app | Include voice notes |
| --- | --- | --- |
| Windows | Double-click **Cutnote.cmd** | `py -3 run.py --voice` |
| macOS or Linux | `python3 run.py` | `python3 run.py --voice` |

Run commands from the extracted folder. If Windows has `python` instead of `py`, use `python run.py`. The launcher creates a private `.venv` and installs dependencies on first use. It uses FFmpeg and FFprobe from PATH when available, otherwise it tries a prebuilt wheel. Internet access is needed for setup. No API key, account or GPU is required.

Open [127.0.0.1:47892](http://127.0.0.1:47892/) in a desktop browser with H.264 support if it doesn't open automatically. Keep the terminal open. Press **Ctrl+C** there to stop the server. Normal launches also stop after about 15 minutes with no open page or active job.

## Review a clip

1. **Import** a video or drop it on the player. Clips can be up to six hours long. Wide videos start in **16:9**, while vertical and square clips start in **9:16**. Existing reviews keep their framing. Click the aspect ratio above the player to switch formats. Choose **Fill** to crop or **Fit** to keep the full image. Set the framing before marking areas.
2. **Find the moment.** Space plays or pauses. Use the arrows to step one timeline frame, Shift + arrow for one second, or scroll on the timeline. Click the timecode to enter seconds, `MM:SS.FF` or `HH:MM:SS.FF`. For long videos, zoom into the timeline with **+** for finer navigation. At 60 fps, `00:04.30` is 4.5 seconds.
3. **Point to a change.** Draw a box on the paused video or press **N** for the whole picture. Drag the timeline to select a range. Drawing pins the current frame. Click **Use range** to bring back a qualifying selection. Esc clears the selection.
4. **Write or dictate** your note. Press **Ctrl + Enter** to save it. Select **Remember style** for reusable preferences. Resolving a note keeps its saved preference until you uncheck it.
5. **Save round → Copy prompt.** The round includes this video only. Paste the prompt into an editing AI that can read files on this computer, like Claude Code. Cutnote sends nothing automatically.
6. **Watch the draft.** When the AI finishes, its draft appears in Cutnote. Switch between **Original** and **Draft**, untick anything you don't want, then choose **Keep**. Add more notes and save another round, or export.

| Select a range and leave feedback | Check the output before exporting |
| --- | --- |
| [![Timeline range with a caption note](docs/range.png)](docs/range.png) | [![Portrait export settings](docs/export.png)](docs/export.png) |

## Drafts: review before rendering

An editing AI replies to a round with `Draft.json`, a list of changes on the original timeline. Cutnote can play cuts, mutes, volume changes, zooms, on-screen text, attached images, outlines, blurs and simple looks. The preview uses the same pictures and zoom math as the export, so what you approve is what you get.

Nothing is encoded until you choose **Export**. Changes a draft can't describe, like new footage, motion tracking or music, are listed as not done and need a separate editor.

## Suggested note prompts

Pause, mark a box or select a time range. Three prompts appear just above the note text. Hover for the full wording. Click one to append it to the draft, edit the wording and save when ready. Existing text stays in place. If your draft is pinned, the suggestions follow its timecode.

Cutnote samples nearby frames or points across the selection in the browser. It checks brightness, visual changes, audio levels, selection length, image attachments and timeline edits. A box focuses the picture analysis on that area after cropping. These are local editing suggestions. They do not identify objects or transcribe speech. If a second decoder is unavailable, Cutnote uses the timing, waveform and note context.

## Add images to a note

Pause at a frame, select a time range or draw a box. Click **Add image**, drop a picture into Cutnote, or paste with **Ctrl+V** or **⌘V**. You can also attach the image first and then draw the box. If you drew inside a selected time range, click **Use range** to keep both the box and the range.

- **Reference** shows the editor what you mean. For example, attach a screenshot of a highlight and write “Match this glow around the sword.”
- **Use in video** tells the editor to use the actual picture. The first such image previews inside the box while paused. Add any timing or animation instructions, then save the note. Your editor applies it in the next draft. A draft can place it in the video.

Click a thumbnail for a larger view. Use the pencil to change an attachment or remove it with **×**. You can save an image without text. Each note accepts up to eight still PNG, JPEG or WebP images, up to 12 MiB and 25 megapixels each.

Images are copied locally when attached, including in drafts. Removing an attachment unlinks it from the note. The file stays in the clip’s **References** folder. **Save round** copies the original files used in that round into its own **References** folder, so later changes leave earlier rounds intact. Check image contents and metadata before sharing.

## What gets exported?

The **Cut** and **Mute** buttons add notes for your editor. After you keep a draft, **Export → Export MP4** applies its changes and writes a new 60 fps H.264 video in landscape (1920 × 1080) or portrait (1080 × 1920) with AAC when the clip has audio. Low frame rates use repeated frames. Your original is preserved. Notes, boxes, guides, playback speed and the preview speaker switch stay out of the export.

## Local files and privacy

By default the app saves data under `.cutnote` in your home folder. Use **Editing style → Open workspace** to find it. Set `CUTNOTE_ROOT` before launching for a separate library. Use one server per workspace.

- `Library/` holds imported copies, previews and per-clip state. Allow space for a copy, a possible playback conversion and your export.
- `Rounds/` has one folder per saved round, for **one video**. `Review.md` has its open notes, the video's path on this computer and your saved style. `Review.json` also includes that video's resolved notes. Check the contents before sharing.
- `Review.md` in the main folder only lists your videos.
- `Editing style.md` is regenerated from saved preferences. Submitted notes live on disk and unsaved drafts live in that browser profile.
- `Exports/` contains videos. Optional dictation runs locally with a 60 MB English model. Temporary dictation audio is removed after processing.

Cutnote is for a single user on a trusted computer. Only import trusted media. Keep the server on loopback and avoid port forwarding.

## Setup checks

Run `python3 run.py --check` to check dependencies or `python3 run.py --test` to exercise a complete synthetic edit. On Windows substitute `py -3` for `python3`. If a prebuilt media wheel is unavailable or fails, install [FFmpeg](https://ffmpeg.org/download.html) with FFprobe and libx264 on PATH. On Debian or Ubuntu, install `python3-venv` if venv is missing. See [AGENTS.md](AGENTS.md) for port conflicts, voice setup and the handoff format.

## License

Cutnote is [MIT licensed](LICENSE). The bundled [Manrope font](ui/Manrope-LICENSE.txt) and [Lucide icons](ui/Lucide-LICENSE.txt) retain their own licenses. FFmpeg, Python packages and the [optional Whisper model](https://huggingface.co/ggerganov/whisper.cpp) are installed separately. See [third-party notices](NOTICE.md).
