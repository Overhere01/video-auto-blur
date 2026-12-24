// Runs the real page (page.html) on saved results, with no server. Loaded before the page's own script.
{
  let status, changed = false;
  const real = window.fetch;
  const answer = data => new Response(JSON.stringify(data), {headers: {"Content-Type": "application/json"}});
  window.fetch = async (path, options) => {
    if (path === "/found") return real("found.json");
    if (path === "/status") status = await (await real("status.json")).json();
    if (path === "/changes") { status = {...status, ...JSON.parse(options.body)}; changed = true; }
    return answer(status);
  };
  addEventListener("beforeunload", e => e.stopImmediatePropagation());  // nothing here is worth a warning

  document.addEventListener("DOMContentLoaded", () => {
    // The finished video can't be made again here, so changes are painted over it, from the original picture.
    const canvas = document.createElement("canvas"), ctx = canvas.getContext("2d", {willReadFrequently: true});
    canvas.style.cssText = "position:absolute;inset:0;width:100%;height:100%;pointer-events:none";
    layer.before(canvas);
    now = 210;  // open where there is something to see

    function paint() {
      canvas.hidden = !applied() || before.readyState < 2;
      if (canvas.hidden) return;
      const w = canvas.width = before.videoWidth, h = canvas.height = before.videoHeight;
      ctx.drawImage(before, 0, 0);
      const boxes = found.filter((_, i) => !job.removed.includes(i)).map(f => f.boxes[now - f.start]).filter(Boolean)
        .concat(job.blurs.filter(b => now >= b.start && now <= b.end).map(b => at(b, now)));
      for (const [x0, y0, x1, y1] of boxes) {
        const x = Math.floor(x0 * w), y = Math.floor(y0 * h), bw = Math.ceil(x1 * w) - x, bh = Math.ceil(y1 * h) - y;
        if (bw > 0 && bh > 0) mosaic(x, y, bw, bh);
      }
    }
    function mosaic(x, y, w, h) {  // the average colour of each block, at most 6 along the longer side, like the tool
      const pixels = ctx.getImageData(x, y, w, h).data, k = 6 / Math.max(w, h);
      const across = Math.max(1, Math.round(w * k)), down = Math.max(1, Math.round(h * k));
      for (let r = 0; r < down; r++) for (let c = 0; c < across; c++) {
        const left = Math.floor(c * w / across), right = Math.floor((c + 1) * w / across), top = Math.floor(r * h / down), end = Math.floor((r + 1) * h / down);
        const sum = [0, 0, 0], n = (right - left) * (end - top);
        for (let v = top; v < end; v++) for (let u = left; u < right; u++) for (let i = 0; i < 3; i++) sum[i] += pixels[(v * w + u) * 4 + i];
        if (n) { ctx.fillStyle = `rgb(${sum.map(t => Math.round(t / n))})`; ctx.fillRect(x + left, y + top, right - left, end - top); }
      }
    }
    before.addEventListener("seeked", paint);
    const drawPage = draw, readyPage = ready;
    draw = () => { drawPage(); if (playing || !before.seeking) paint(); };
    ready = () => {
      if (changed) { changed = false; blurs = structuredClone(job.blurs); removed = new Set(job.removed); dirty = false; picked = Math.min(picked, blurs.length - 1); }
      readyPage(); paint();
    };
  });
}
