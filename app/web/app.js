"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const grid = $("grid"), tiles = new Map();
  let source = null, lastAlive = 0, signature = "", fetching = false, seen = false;
  let uploadConfig = { enabled: false, max_bytes: 0 }, uploading = false, failedPhotos = [];
  const status = (ok, text) => {
    $("connection").classList.toggle("online", ok);
    $("connection").querySelector("span").textContent = text;
  };
  const alive = () => { lastAlive = Date.now(); status(true, "自动更新中"); };
  // Use native image dragging. Only the CSS layout scales the original bytes.
  const queue = new Set();
  let loading = 0;
  const observer = window.IntersectionObserver ? new IntersectionObserver(entries => {
    for (const entry of entries) {
      const tile = tiles.get(entry.target.dataset.id);
      if (!tile || tile.node !== entry.target || tile.loaded) continue;
      tile.near = entry.isIntersecting;
      if (!tile.near) queue.delete(tile);
      else if (!tile.pending && !tile.retry) queue.add(tile);
    }
    pump();
  }, { rootMargin: "300px 0px" }) : null;

  function pump() {
    if (document.hidden) return;
    while (loading < 3 && queue.size) {
      // Prefer the current viewport over the prefetch margin after a scroll.
      let tile;
      for (const candidate of queue) {
        tile ||= candidate;
        const rect = candidate.node.getBoundingClientRect();
        if (rect.bottom > 0 && rect.top < innerHeight) { tile = candidate; break; }
      }
      queue.delete(tile);
      loading++;
      tile.pending = true;
      const { img, node } = tile;
      const finish = success => {
        if (!tile.pending) return;
        tile.pending = false;
        loading--;
        clearTimeout(tile.timeout);
        img.onload = img.onerror = null;
        if (success) {
          tile.loaded = true;
          observer?.unobserve(node);
          node.classList.remove("loading", "failed");
        } else {
          img.removeAttribute("src");
          node.classList.add("failed");
          tile.retry = setTimeout(() => {
            tile.retry = null;
            if (tile.near) queue.add(tile);
            pump();
          }, Math.min(5000, 750 * 2 ** tile.failures++));
        }
        pump();
      };
      img.onload = () => finish(true);
      img.onerror = () => finish(false);
      tile.timeout = setTimeout(() => finish(false), 60000);
      img.src = tile.url;
    }
  }

  function removeTile(tile) {
    observer?.unobserve(tile.node);
    queue.delete(tile);
    clearTimeout(tile.retry);
    clearTimeout(tile.timeout);
    if (tile.pending) {
      tile.img.onload = tile.img.onerror = null;
      tile.pending = false;
      loading--;
      tile.img.removeAttribute("src");
    }
    tile.node.remove();
  }

  function resumeImages() {
    for (const tile of tiles.values()) {
      if (tile.near && tile.retry) {
        clearTimeout(tile.retry);
        tile.retry = null;
        queue.add(tile);
      }
    }
    pump();
  }

  function render(data) {
    alive();
    uploadConfig = data.upload || { enabled: false, max_bytes: 0 };
    $("upload").disabled = uploading || !uploadConfig.enabled;
    $("retry-upload").disabled = uploading || !uploadConfig.enabled;
    $("upload-hint").textContent = uploadConfig.enabled
      ? "与电脑截图保存到同一文件夹 · 可多选 · JPG / PNG / WEBP · 单张 ≤ " + (uploadConfig.max_bytes / 1048576) + " MiB"
      : "上传暂不可用，请查看电脑程序窗口；截图浏览不受影响。";
    const key = data.session + ":" + data.version;
    $("scope").textContent = data.max_images > 0 ? "最新 " + data.max_images + " 个文件" : "全部图片 · 最新在前";
    $("network-detail").textContent = (data.network.urls.length ? "iPad 访问地址：" + data.network.urls.join(" · ") + "。" : "") + data.network.message;
    const notices = [];
    if (data.error) notices.push(data.error);
    if (data.skipped) {
      const reasons = Object.entries(data.skip_reasons || {}).map(([reason, count]) => reason + "：" + count + " 个");
      notices.push(data.skipped + " 个文件暂未显示。" +
        (reasons.length ? reasons.join("；") + "。" : "") +
        "在电脑窗口点击“图片诊断”可查看具体原因。");
    }
    $("warning").textContent = notices.join(" ");
    $("warning").hidden = notices.length === 0;
    if (signature === key) return;
    signature = key;
    const retained = new Set(data.images.map(item => item.id));
    for (const [id, tile] of tiles) {
      if (!retained.has(id)) { removeTile(tile); tiles.delete(id); }
    }
    data.images.forEach((item, index) => {
      let tile = tiles.get(item.id);
      if (!tile) {
        const node = document.createElement("div");
        node.className = "tile loading" + (seen ? " new" : "");
        node.dataset.id = item.id;
        const img = new Image();
        img.alt = "原图，可长按拖入笔记";
        img.draggable = true;
        img.decoding = "async";
        img.width = item.width;
        img.height = item.height;
        img.style.aspectRatio = "auto " + item.width + " / " + item.height;
        node.append(img);
        tile = { node, img, url: item.url, near: !observer, failures: 0 };
        tiles.set(item.id, tile);
        if (observer) observer.observe(node);
        else queue.add(tile);
      }
      // Keep loaded images in place during SSE updates and native drag gestures.
      const current = grid.children[index];
      if (current !== tile.node) grid.insertBefore(tile.node, current || null);
    });
    $("count").textContent = data.images.length;
    $("empty").hidden = data.images.length !== 0;
    pump();
    seen = true;
  }
  async function refresh() {
    if (fetching) return;
    fetching = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 5000);
    try {
      const r = await fetch("/api/state", { cache: "no-store", signal: controller.signal });
      if (!r.ok) throw new Error("HTTP " + r.status);
      render(await r.json());
    } catch (_) { status(false, "连接中断 · 正在重试"); }
    finally { clearTimeout(timeout); fetching = false; }
  }
  function connect() {
    if (source) source.close();
    if (typeof window.EventSource !== "function") return;
    source = new EventSource("/events");
    source.addEventListener("gallery", event => {
      try { render(JSON.parse(event.data)); } catch (_) { refresh(); }
    });
    source.addEventListener("ping", alive);
    source.onerror = () => status(false, "正在重连");
  }
  function sendPhoto(file, position, total) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.upload.onprogress = event => {
        if (event.lengthComputable) {
          const percent = Math.round(event.loaded * 100 / event.total);
          $("upload-progress").value = percent;
          $("upload-status").textContent = "正在上传 " + position + " / " + total + "：" + file.name +
            (percent === 100 ? " · 正在保存…" : " · " + percent + "%");
        }
      };
      xhr.onload = () => {
        let result;
        try { result = JSON.parse(xhr.responseText); } catch (_) {}
        if (xhr.status === 201 && result && result.ok === true) resolve();
        else reject(new Error(result && result.error || "未收到保存确认（HTTP " + xhr.status + "），请检查图库后再重试。"));
      };
      const uncertain = () => reject(new Error("连接中断或上传超时。照片可能已保存，请检查图库后再重试。"));
      xhr.onerror = uncertain;
      xhr.ontimeout = uncertain;
      xhr.onabort = uncertain;
      xhr.open("POST", "/api/upload");
      xhr.timeout = 150000;
      xhr.setRequestHeader("Content-Type", "application/octet-stream");
      xhr.setRequestHeader("X-SnipGallery-Upload", "1");
      xhr.send(file);
    });
  }
  async function uploadPhotos(files) {
    if (uploading || !uploadConfig.enabled || !files.length) return;
    uploading = true;
    $("upload").disabled = true;
    $("photo-input").disabled = true;
    $("retry-upload").hidden = true;
    $("upload-errors").replaceChildren();
    $("upload-errors").hidden = true;
    $("upload-status").hidden = false;
    $("upload-progress").hidden = false;
    failedPhotos = [];
    let saved = 0;
    try {
      for (let index = 0; index < files.length; index++) {
        const file = files[index];
        $("upload-progress").value = 0;
        $("upload-status").textContent = "正在上传 " + (index + 1) + " / " + files.length + "：" + file.name;
        try {
          if (!file.size) throw new Error("文件为空，请重新选择照片。");
          if (file.size > uploadConfig.max_bytes) {
            throw new Error("文件大小为 " + file.size.toLocaleString() + " 字节，超过单张上限 " +
              uploadConfig.max_bytes.toLocaleString() + " 字节。");
          }
          await sendPhoto(file, index + 1, files.length);
          saved++;
          refresh();
        } catch (error) {
          failedPhotos.push(file);
          const li = document.createElement("li");
          li.textContent = file.name + "：" + error.message;
          $("upload-errors").append(li);
          $("upload-errors").hidden = false;
        }
      }
    } finally {
      uploading = false;
      $("photo-input").disabled = false;
      $("upload").disabled = !uploadConfig.enabled;
      $("retry-upload").disabled = !uploadConfig.enabled;
      $("retry-upload").hidden = failedPhotos.length === 0;
      $("upload-progress").hidden = true;
      $("upload-status").textContent = "已上传 " + saved + " / " + files.length + " 张" +
        (failedPhotos.length ? "，" + failedPhotos.length + " 张未确认成功，请查看下方提示。" : "，照片会自动出现在图库中。");
      refresh();
    }
  }
  $("upload").onclick = () => $("photo-input").click();
  $("photo-input").addEventListener("change", event => {
    const files = Array.from(event.target.files || []);
    event.target.value = "";
    uploadPhotos(files);
  });
  $("retry-upload").onclick = () => uploadPhotos(failedPhotos.slice());
  $("size").addEventListener("input", event => {
    const value = event.target.value;
    document.documentElement.style.setProperty("--tile", value + "px");
    try { localStorage.setItem("snipgallery-width", value); } catch (_) {}
  });
  try {
    const value = Number(localStorage.getItem("snipgallery-width"));
    if (value >= 200 && value <= 640) {
      $("size").value = value;
      document.documentElement.style.setProperty("--tile", value + "px");
    }
  } catch (_) {}
  $("latest").onclick = () => window.scrollTo({ top: 0, behavior: "smooth" });
  function resume() {
    resumeImages();
    refresh();
    connect();
  }
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) resume();
  });
  window.addEventListener("online", resume);
  window.addEventListener("pageshow", event => { if (event.persisted) resume(); });
  window.addEventListener("pagehide", () => { if (source) source.close(); });
  // Poll only as a fallback; SSE normally delivers within one scan interval.
  setInterval(() => {
    if (!document.hidden && Date.now() - lastAlive > 6000) { refresh(); connect(); }
  }, 3000);
  refresh(); connect();
})();
