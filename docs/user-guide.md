# Video blur: user's guide

This tool finds faces and license plates in a video and covers them. It runs on your own computer, and your original video is never changed.

> **Always watch the whole blurred video before you share it.** The tool can miss a face or a plate, and it can't tell you when it has.

**In this guide**
- [Choose how to use it](#choose-how-to-use-it)
- [Set it up](#set-it-up)
- [Blur a video with an assistant](#blur-a-video-with-an-assistant)
- [Blur a video on the page](#blur-a-video-on-the-page)
- [Check and fix the result](#check-and-fix-the-result)
- [Before you share](#before-you-share)
- [If something goes wrong](#if-something-goes-wrong)
- [Privacy](#privacy)

## Choose how to use it

| Way | Best for |
| --- | --- |
| **Ask an assistant**, such as Claude Desktop or Claude Code | Asking in plain words, with your videos in one folder |
| **Use the page on its own** | Dropping in a video from anywhere, with no assistant involved |

Both use the same page to check and fix the result. To try that page first, with nothing to install, open the [demo](https://overhere01.github.io/video-auto-blur/).

There is also a [command](../README.md#quick-start) for people who prefer the terminal.

## Set it up

These steps are for a Mac with [Homebrew](https://brew.sh). You only do them once.

**1. Install the two programs it needs.** Open the Terminal app and run:

```bash
brew install uv ffmpeg
```

**2. Get the tool and install its parts.**

```bash
git clone https://github.com/Overhere01/video-auto-blur.git
cd video-auto-blur
uv sync
```

If you only want the page, you're finished. Go to [Blur a video on the page](#blur-a-video-on-the-page).

**3. Make a folder for the videos you want to blur.** The assistant can open videos only from this folder.

```bash
mkdir -p ~/Movies/ToBlur
```

**4. Find two paths you'll need.** Run this inside the `video-auto-blur` folder. The first line it shows is where `uv` is, and the second is where the tool is.

```bash
which uv; pwd
```

**5. Add the tool to your assistant.** Follow the steps for the one you use.

### Claude Desktop

Open its settings file:

```bash
open -e ~/Library/Application\ Support/Claude/claude_desktop_config.json
```

Add the `video-auto-blur` part below, using your own paths. If the file already has an `"mcpServers"` section, add it inside that section, with a comma between it and the next one.

```json
{
  "mcpServers": {
    "video-auto-blur": {
      "command": "/opt/homebrew/bin/uv",
      "args": ["--directory", "/Users/you/video-auto-blur", "run", "python", "mcp_server.py", "/Users/you/Movies/ToBlur"]
    }
  }
}
```

Quit Claude Desktop with Cmd+Q, then open it again. Allow the tools if Claude asks, and allow access to the folder if your Mac asks.

### Claude Code

Run this in the Terminal, using your own paths:

```bash
claude mcp add --scope user video-auto-blur -- /opt/homebrew/bin/uv --directory /Users/you/video-auto-blur run python mcp_server.py /Users/you/Movies/ToBlur
```

`--scope user` makes it available whichever folder you work in. Then start a new session with `claude`. If it asks whether you trust the folder you're in, say yes only if it's your own or one you trust. Type `/mcp` to check that `video-auto-blur` is connected, and allow the tools when Claude asks.

To remove it later, run `claude mcp remove video-auto-blur -s user`.

### Other assistants

Any app that can run local MCP servers should work, but only the two above have been tested. Use the same command and paths in its MCP settings. Claude on the web or on a phone can't use it, because the tool runs on your computer.

Each app runs its own copy of the tool, so save a video in the same app you started it in.

## Blur a video with an assistant

Put your video in the `ToBlur` folder, then start a new chat or session.

| Step | What to say | What happens |
| --- | --- | --- |
| 1 | "Blur the faces and plates in street.mp4." | The work starts in the background. |
| 2 | "How's it going?" | You see how far it has got. When it's done, you get the times to check first. |
| 3 | "Open the review page." | Your browser shows the video before and after. |
| 4 | *Check and fix it on the page.* | See [Check and fix the result](#check-and-fix-the-result). |
| 5 | "Save it." | `redacted_street.mp4` appears next to the original. |

**Save before you quit the assistant.** Until then, the result is only in a temporary folder and will be lost.

You can also ask for:
- **Only faces or only plates:** "Blur just the plates in street.mp4."
- **A different look:** "Use large blocks instead." Black boxes are the default because they hide the most. One look covers the whole video.

Saving again never replaces a file. You get `redacted_street_2.mp4`, and so on.

## Blur a video on the page

**1. Start the page.** In the `video-auto-blur` folder, run:

```bash
make page
```

Your browser opens the page. Leave the Terminal window open while you work.

**2. Drop in a video**, or press **Choose a video**.

**3. Choose what to cover and how.** Pick **Black box** when it matters most, above all for plates. The page starts on **Large blocks**.

**4. Press Blur the video** and wait. **Stop** ends it early.

**5. Check and fix the result**, as described below.

**6. Press Download blurred video.** Do this before you close the page's Terminal window or press Ctrl+C there, because your working copies are deleted then.

## Check and fix the result

![The review page: the video before and after, with a box being drawn on the After video](review-page.jpg)

*The sample video uses a painting and an invented plate number. The yellow box is one being added by hand, over an ear and some hair the tool left showing.*

### Watch it
1. Click each time under **Check these times first**. The tool was unsure there.
2. Then press **Play** and watch the whole video. Use **‹** and **›** to move one frame at a time, and **Zoom** for small things.

### Cover something that was missed
1. Pause where it first appears.
2. Draw a box over it on the **After** video.
3. If it moves, go to a later moment and drag the box onto it again. The blur follows in a straight line between those positions, so add more if it turns or speeds up.
4. A new box lasts 2 seconds. To change that, go to the right moment and press **Start here** or **End here**.
5. Press **Apply changes** and wait for the video to update.

### Remove a blur that shouldn't be there
1. Press **Remove wrong blurs**.
2. Click its outline on the After video. This removes it for as long as it lasts, which can be longer than the moment you're looking at.
3. Press **Done removing**, then **Apply changes**.
4. Watch those times again. **Put back** undoes it.

**Boxes you haven't applied aren't saved.** After every change, press **Apply changes** first.

**Reset changes** removes everything you drew and puts back everything you removed.

## Before you share

- [ ] I watched the whole blurred video, not only the times it listed.
- [ ] Every face and plate is covered, including small, sideways and partly hidden ones.
- [ ] Nothing else gives someone away: voices, tattoos, clothing, name badges, house numbers or screens. **The tool doesn't cover any of these.** You can draw boxes over things you can see, but it can't change the sound.
- [ ] I'm sharing the file that starts with `redacted_`, not the original.

## If something goes wrong

| What you see | What to do |
| --- | --- |
| **Claude Desktop doesn't have the tool** | Check the paths in the settings file, then quit with Cmd+Q and reopen it. If it still fails, read `~/Library/Logs/Claude/mcp-server-video-auto-blur.log`. |
| **Claude Code doesn't have the tool** | Run `claude mcp get video-auto-blur` to see its status and paths. Start a new session after any change. |
| **"Not checked (folder not trusted)"** | This isn't an error. Claude Code doesn't start tools in a folder until you trust it. Run `claude` there, say yes if you trust the folder, then type `/mcp` to check the connection. |
| **"ffmpeg was not found"** | Run `brew install ffmpeg`. |
| **"Only videos in these folders can be opened"** | Move the video into your `ToBlur` folder. |
| **"The last result has not been saved"** | Say "Save it", or tell the assistant it can throw that result away. |
| **"The page's program has stopped running"** | The page has lost the tool behind it, and anything unsaved is gone. Start again from the assistant or with `make page`. |
| **"There is not enough free disk space"** | Free up more than four times the video's size. |
| **The page shows an older video** | Refresh it, or ask the assistant to open the review page again. |
| **My box isn't in the saved video** | Press **Apply changes**, wait for it to update, then save again. |
| **It made few blurs, or none** | It may have missed some. Watch the video and draw boxes yourself. |
| **It takes a long time** | A 10-minute 1080p video takes about 9 minutes on an M5 Pro, and longer on older Macs. |

**Pressing New video on the page replaces the one you're working on.** Save or download that one first.

## Privacy

- **Your video stays on your computer.** The page can only be opened there.
- **The assistant never gets pictures or sound from this tool.** It does get file names, times, counts, error messages and the names of the folders you allowed. If your assistant runs in the cloud, those leave your computer, so avoid file names that identify someone.
- **Videos you add on the page yourself** are saved in your `ToBlur` folder when you say "Save it". The assistant isn't told their names.
- **Working copies are deleted** when the tool closes. If the assistant's copy of the tool was force quit, they're cleared the next time it starts. If the page was force quit, copies can stay in your Mac's temporary folder, in a folder whose name starts with `blur-`.
- **Location, device name and dates are removed** from the blurred video.

For how it works, test results and limits, see the [README](../README.md).
