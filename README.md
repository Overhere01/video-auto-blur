# video-auto-blur

This tool finds faces and license plates in your videos and permanently blurs or pixelates them. It checks every frame and follows each face or plate as it moves, so the blur stays steady. Everything runs offline on your own computer, and your original file is never changed.

**[Try the demo](https://overhere01.github.io/video-auto-blur/)** on a sample video, with nothing to install.

![The sample clip before and after](assets/before_after.gif)

*The sample clip uses paintings and invented plate numbers, so no real bystander appears in it.*

> **Watch the whole result before you share it.** No detector finds every face. The report tells you where the tool was unsure, but it cannot tell you what it missed completely.

**New to it?** The [user's guide](docs/user-guide.md) covers setup, blurring, checking and fixing, step by step.

## In plain terms

Imagine going through a video one picture at a time with a marker, covering every face and license plate. A short clip
has hundreds of pictures, so it would take hours, and you'd probably miss a few. This tool does that first pass for you,
and you check its work.

1. **It looks.** A video is really a fast series of still pictures. The tool searches every one for anything that looks
   like a face or a plate. When it isn't sure, it usually covers the spot anyway, because an extra blur does less harm
   than a face left showing.
2. **It follows.** It works out that the face in one picture is the same face in the next. If someone is hidden for a
   moment, say behind a lamppost, it keeps covering the place where they should be. It also starts the cover slightly
   early and ends it slightly late.
3. **It covers.** It makes a new copy of the video with those spots replaced by big blocks of color, a smooth blur or a
   solid black box. This isn't a sticker that someone could peel off: the original detail isn't in the new copy. Blocks
   and blur do leave a rough hint of the colors underneath, so choose the black box when it really matters.
4. **You check.** The tool lists the moments where it was unsure, so you can look at those first. Then you watch the
   whole video beside the original, draw a box over anything it missed, and remove any blur that shouldn't be there.

That last step matters most. The tool can tell you where it had doubts, but not what it never noticed. It also covers
only faces and plates, so a voice, a tattoo or a name badge can still give someone away.

The blurring happens on your own computer, so your video isn't uploaded anywhere, and your original file stays as it was.

## Who it's for

It's for legal, research, media and operations teams that need to share video without exposing bystanders or paying for a cloud redaction service.

Dashcam, bodycam, research, marketing and operations footage often shows the faces and plates of people who just happened to be there. You can cover them by hand in a video editor, but it's slow and expensive, and it's easy to miss someone.

Automating the work can save much of the time spent masking by hand, with no per-minute cloud fees. You still need to watch the result and fix anything it missed. Automating also lowers the risk of accidentally revealing someone's identity and facing a GDPR or other privacy complaint, or a lawsuit.

## Quick start

You need [uv](https://docs.astral.sh/uv/) and ffmpeg (`brew install ffmpeg`). The models are included, so nothing is downloaded when it runs.

```bash
make run
```

That blurs the sample clip. For your own video:

```bash
uv run python auto_blur.py path/to/video.mp4
```

You get `redacted_video.mp4` next to the original, and `redacted_video.json`, which lists what was covered and which times to check first.

| Option | Default | What it does |
| --- | --- | --- |
| `--only face` / `--only plate` | both | Blur just one kind |
| `--style mosaic` / `gaussian` / `solid` | `mosaic` | Large blocks, a smooth blur, or a black box |
| `--padding` | `0.15` | Extra cover on each side, as a share of the box |
| `--hold` | `5` | Frames to keep covering before and after each sighting |
| `--out` | `redacted_<name>.mp4` | Where to save it |
| `--overwrite` | off | Replace an earlier result |

### Compare and fix page

```bash
make page
```

This opens a page at `http://127.0.0.1:8766` that only your computer can reach. Drop in a video, and it shows before and after side by side, playing in step.

If something was left showing:

1. Pause where it first appears and draw a box over it on the **After** video. Zoom in for small things.
2. If it moves, go to a later moment and drag the box onto it again. The blur follows a straight line between those positions, so add more for anything that turns or speeds up.
3. A new blur lasts 2 seconds. Use **Start here** and **End here** to change that.
4. Press **Apply changes**, watch it again, then download it.

If something is blurred that shouldn't be, press **Remove wrong blurs** and click its outline on the After video. That removes it for as long as it lasts, which can be longer than the moment you're looking at, so watch those times again after applying. **Put back** undoes it.

**Reset changes** undoes everything you've drawn or removed and goes back to the tool's own result.

**Download before you close it.** The working copies of your video are deleted when you press Ctrl+C.

**Which style?** `solid` is the only one that keeps nothing. Mosaic and blur leave a few average colours, and there is published research on guessing text back from those. Use `solid` when the stakes are high, above all for plates.

## Use it from an AI assistant

`mcp_server.py` is an [MCP](https://modelcontextprotocol.io) server, so you can ask an assistant such as Claude to blur a video, then check the result yourself on the compare page.

> **You:** Blur the faces and plates in dashcam.mp4.<br>
> **Assistant:** It's finished, but not ready to share yet. Check 0:01.8 to 0:04.0 first, then watch the whole video. Shall I open the review page?

Add this to your assistant's MCP settings (for Claude Desktop, `claude_desktop_config.json`), with your own paths. Run `which uv` to find the first one.

```json
{
  "mcpServers": {
    "video-auto-blur": {
      "command": "/full/path/to/uv",
      "args": ["--directory", "/full/path/to/video-auto-blur", "run", "python", "mcp_server.py", "/full/path/to/your/videos"]
    }
  }
}
```

For Claude Code, run this instead:

```bash
claude mcp add --scope user video-auto-blur -- /full/path/to/uv --directory /full/path/to/video-auto-blur run python mcp_server.py /full/path/to/your/videos
```

The last path is the only folder it may open videos from. Add more after it if you need them. Run `uv sync` in this folder once first, so the assistant isn't kept waiting while things install.

| Tool | What it does |
| --- | --- |
| `start_blur` | Starts on a video in the background: faces, plates or both, in one style. The default here is `solid`. |
| `check_progress` | Says how far it has got, then which times to check first |
| `open_review_page` | Opens the compare and fix page with that video |
| `save_video` | Saves `redacted_<name>.mp4` next to the original, says which of your changes are in it, and never replaces a file |

- **Save before you close the assistant.** Until then the result is only in a temporary folder, which is deleted when the server stops.
- **What the assistant sees:** file names, times, counts, error messages and the names of the folders you allowed. It never gets pictures or sound from this server. With a cloud assistant, what it sees leaves your computer.
- **Videos you add on the page** are saved to the first folder you allowed, and the assistant isn't told their names.
- It works on one video at a time. To stop one early, press **Stop** on the page.

## How it works

1. **Find.** Every frame is checked for faces ([YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet)) and plates (a YOLOv9 model from [open-image-models](https://github.com/ankandrew/open-image-models)). Faces are searched for twice, at full size and on a small copy, because YuNet misses close-ups over about 300 pixels.
2. **Follow.** Sightings of the same thing are joined up. If it disappears for up to a second, the frames between are covered along its path. A few frames before the first sighting and after the last are covered too.
3. **Cover.** The video is read a second time and the pixels are overwritten. However big the face, it becomes at most 6 blocks along its longer side.
4. **Save.** The audio is copied across. Location, device name and dates are removed. The result only gets its final name once it is complete.

## Results

Measured with `make eval` on the 16-second sample (1920×1080, 1,538 labelled faces and plates) on an Apple M5 Pro. "Covered" means at least 90% of the visible face or plate was hidden.

| Setup | Faces covered | Plates covered | Gaps |
| --- | --- | --- | --- |
| Each frame on its own | 73.1% | 85.9% | 22.17% |
| + 15% padding | 100.0% | 97.9% | 0.59% |
| + filling gaps between sightings | 100.0% | 98.5% | 0.39% |
| + 5 frames before and after (default) | 100.0% | 98.7% | 0.39% |

| Goal | Target | Measured |
| --- | --- | --- |
| Faces and plates covered | 98% | 100% and 98.7% |
| Gaps in cover | 0.5% or less | 0.39% |
| Speed, start to finish | 30 frames a second | 35 |
| Original unchanged, audio identical | yes | yes |
| Memory | under 1.5 GB | **1.8 GB, missed** |

**Don't expect these numbers on real footage.** The sample is pictures sliding across a wall, there are only 12 of them, and the face labels began as the detector's own boxes on the large stills, checked by eye. It tests following, gap filling and speed. It says little about crowds, darkness or people turning away. For real photos, the models' authors report:

- YuNet: average precision of 0.88 on easy faces and 0.75 on hard ones (WIDER Face).
- The plate model: finds 91.7% of plates in single images.

## What it misses or doesn't do

- Faces that are sideways, upside down, seen from behind, heavily covered or very small.
- Small plates, because each frame is shrunk to 608 pixels wide for the plate model.
- Anything else that identifies someone: voices, tattoos, clothing, name badges, house numbers, screens.
- It also covers some things that aren't faces. That is deliberate: an extra blur costs less than a missed face.
- In busy scenes the "check first" list can span most of the video. It does for the sample.
- Output is 8-bit H.264. Subtitles are dropped, and variable frame rates become constant.

## Development

```bash
make test     # logic, the page, plus awkward files: no audio, phone rotation, variable frame rate, damaged endings
make eval     # the results above
make sample   # rebuild the sample clip and its labels
make demo     # rebuild the public demo in docs/ after changing page.html
```

One test runs the tool with the network blocked (macOS only).

## Licence

The code is [MIT](LICENSE). The models have [their own MIT licences](models/LICENSES.txt), and the sample pictures are [public domain or CC0](evals/CREDITS.md).
