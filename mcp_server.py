"""An MCP server, so an AI assistant can blur a video and a person can check it on the compare page.

    uv run python mcp_server.py ~/Videos/ToBlur

It runs the page from page.py and works on the same one video. The assistant gets file names, times and counts,
never pictures: with a cloud assistant, whatever a tool returns leaves this computer.
"""

import argparse
import os
import shutil
import signal
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path
from typing import Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

import page
from auto_blur import CLASSES

PREFIX = "blur-mcp-"
MOST_TIMES = 20  # enough to start checking; the page lists them all
WATCH = ("Not ready to share yet. Tell the user to watch the whole video first: the times to check are only where the "
         "tool was unsure, and it cannot list what it missed.")
COVER = {"faces and plates": CLASSES, "faces": ("face",), "plates": ("plate",)}

mcp = MCPServer("video-auto-blur", instructions=(
    "Blurs faces and license plates in a video on the user's own computer, one video at a time. Start with start_blur, "
    "then open_review_page so the user can watch the result and fix it, then save_video once they are happy. Finding "
    "nothing does not mean there is nothing there. Never say a result is anonymous or safe to share: only a person who "
    "has watched the whole video can decide that. It cannot hide voices, tattoos, name badges or anything else."))
folders: list[Path] = []
server = None  # the page's web server, set in main


def allowed(video):
    """The real path of a video inside an allowed folder. resolve() follows shortcuts and '..' first."""
    path = Path(video).expanduser()
    tries = [path] if path.is_absolute() else [folder / path for folder in folders]
    inside = [p for t in tries if any((p := t.resolve()).is_relative_to(f) for f in folders)]
    if not inside:
        raise ToolError("Only videos in these folders can be opened: " + ", ".join(map(str, folders)))
    if not (found := [p for p in inside if p.is_file()]):
        raise ToolError(f"There is no file called {path.name} there.")
    return found[0]


def clock(seconds):
    seconds = round(seconds, 1)
    return f"{int(seconds // 60)}:{seconds % 60:04.1f}"


def unsaved(job):
    return job.state == "ready" and job.version != job.saved


@mcp.tool()
def start_blur(
    video: str,
    cover: Literal["faces and plates", "faces", "plates"] = "faces and plates",
    style: Literal["solid", "mosaic", "gaussian"] = "solid",
    discard_unsaved: bool = False,
) -> str:
    """Start blurring a video. Returns at once; the work goes on in the background, often for minutes.

    video: a path inside an allowed folder, absolute or relative to that folder.
    style: one style for the whole video. "solid" is the only one that keeps nothing of what was there, so suggest it
    when the stakes are high, above all for plates.
    discard_unsaved: only when the user has said the previous, unsaved result can be thrown away.
    """
    path, job = allowed(video), server.RequestHandlerClass.job
    with job.lock:
        if unsaved(job) and not discard_unsaved:
            raise ToolError("The last result has not been saved. Ask the user whether to save it or throw it away.")
        try:
            with path.open("rb") as f:
                job.load(path.name, path.stat().st_size, lambda to: shutil.copyfileobj(f, to))
        except (ValueError, OSError) as e:
            raise ToolError(str(e)) from e
        job.origin, job.style = path, style
        job.attempt(lambda: job.blur(COVER[cover]), "loaded")
    return f"Started on {path.name}. Check when the user asks, or after a while, rather than again and again."


@mcp.tool()
def check_progress() -> dict:
    """How the blurring is going and, once it is finished, the times a person should check first."""
    job = server.RequestHandlerClass.job
    with job.lock:
        s = job.summary()
        if s["state"] == "empty":
            return {"state": "nothing started"}
        if not job.origin:
            return {"state": "in use", "note": "The user added a video on the page themselves. They can finish it there, or ask you to save it."}
        out = {"video": job.name}
        if s["error"]:
            out["error"] = s["error"].replace(f"{job.folder.resolve()}/", "")
        if s["state"] == "running":
            percent = min(99, 100 * s["done"] // max(1, s["total"]))
            return out | {"state": "working", "step": s["step"], "percent_of_step": percent}
        if s["state"] == "loaded":
            return out | {"state": "failed" if s["error"] else "stopped"}
        times, length = s["check"], s["total"] / s["fps"]
        out |= {
            "state": "finished", "saved": not unsaved(job), "length": clock(length), "blurs_made": len(job.found),
            "check_first": [f"{clock(a)} to {clock(b)}" for a, b in times[:MOST_TIMES]], "times_to_check": len(times),
            "note": WATCH,
        }
        if not job.found:
            out["note"] = "It found nothing to cover, which does not mean there is nothing there. " + WATCH
        elif sum(b - a for a, b in times) > length / 2:
            out["note"] = "It was unsure through most of this video. " + WATCH
        if s["problems"]:
            out["damaged"] = "Part of the video could not be read, so the result may be missing some of it."
        return out


@mcp.tool()
def open_review_page() -> str:
    """Open a page on the user's computer with the video before and after, side by side, where they can cover
    anything missed and remove wrong blurs. Changes count once they press Apply changes."""
    if server.RequestHandlerClass.job.state == "empty":
        raise ToolError("There is no video yet. Start one first.")
    address = f"http://127.0.0.1:{server.server_address[1]}"
    if webbrowser.open(address):
        return f"Opened {address} in the user's browser."
    return f"The browser did not open. Ask the user to open {address} on this computer."


@mcp.tool()
def save_video() -> str:
    """Save the blurred video next to the original, under a new name. Never replaces a file. Only use it when the user
    asks to save. A video the user added on the page goes to the first allowed folder. Tell the user which changes the
    answer says are included: anything drawn on the page but not applied is left out."""
    job = server.RequestHandlerClass.job
    with job.lock:
        if job.state != "ready":
            raise ToolError("There is no finished video to save yet.")
        if job.origin:
            folder, name = job.origin.parent, f"redacted_{job.origin.stem}"
        else:  # the page sent this name, so keep only what is safe in a file name
            stem = "".join(c for c in Path(job.name).stem if c.isprintable() and c not in "/\\:")[:50]
            folder, name = folders[0], f"redacted_{stem or 'video'}"
        out, n = folder / f"{name}.mp4", 2
        while out.exists():
            out, n = folder / f"{name}_{n}.mp4", n + 1
        # Written under another name first, so an interrupted copy never looks finished.
        partial = out.with_name(f".{out.stem}.partial.mp4")
        try:
            shutil.copyfile(job.after, partial)
            partial.rename(out)
        except OSError as e:
            raise ToolError(f"It could not be saved there ({e.strerror}). The page's Download button still works.") from e
        finally:
            partial.unlink(missing_ok=True)
        job.saved = job.version
        drawn, removed = len(job.blurs), len(job.removed)
    if job.origin:
        where = f"Saved {out.name} next to the original, which is unchanged."
    else:
        where = f"Saved the video the user added on the page in {folder}. Its name, which starts with redacted_, is kept from you."
    if drawn or removed:
        changes = f"It includes the changes applied on the page: {drawn} drawn, {removed} wrong blurs removed."
    else:
        changes = "No changes from the page are in it."
    return f"{where} {changes} If the user drew or removed anything since, they must press Apply changes and save again. {WATCH}"


def clear_leftovers():
    """Delete copies of private video left by a server that was force quit. The folder name holds its process number."""
    for old in Path(tempfile.gettempdir()).glob(f"{PREFIX}*"):
        try:
            os.kill(int(old.name.removeprefix(PREFIX).split("-")[0]), 0)  # only asks whether it is still running
        except ProcessLookupError:
            shutil.rmtree(old, ignore_errors=True)
        except (ValueError, OSError):
            pass


def main():
    global server
    p = argparse.ArgumentParser(description="Let an AI assistant blur videos in the folders you name.")
    p.add_argument("folder", type=Path, nargs="+", help="a folder it may open videos from and save results to")
    for folder in p.parse_args().folder:
        if not folder.expanduser().is_dir():
            sys.exit(f"{folder} is not a folder.")
        folders.append(folder.expanduser().resolve())
    # Desktop apps start servers without the terminal's PATH, so Homebrew's ffmpeg would not be found.
    os.environ["PATH"] = os.pathsep.join([os.environ.get("PATH", ""), "/opt/homebrew/bin", "/usr/local/bin"])
    if missing := [t for t in ("ffmpeg", "ffprobe") if not shutil.which(t)]:
        sys.exit(f"{missing[0]} was not found. Install ffmpeg first (macOS: brew install ffmpeg).")
    clear_leftovers()
    with tempfile.TemporaryDirectory(prefix=f"{PREFIX}{os.getpid()}-", ignore_cleanup_errors=True) as folder:
        server = page.serve(folder)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        job = server.RequestHandlerClass.job

        def quit_now(*_):
            # A normal exit would wait for the assistant's next message, which may never come.
            shutil.rmtree(folder, ignore_errors=True)
            os._exit(0)

        signal.signal(signal.SIGTERM, quit_now)
        try:
            mcp.run()
        finally:
            job.stop = True
            until = time.monotonic() + 1.5  # assistants force quit a server about 2 seconds after closing it
            while job.state == "running" and time.monotonic() < until:
                time.sleep(0.05)


if __name__ == "__main__":
    main()
