"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const grid = $("grid"), viewer = $("viewer"), nodes = new Map();
  let source = null, lastAlive = 0, active = null, signature = "", fetching = false, seen = false;
  let uploadConfig = { enabled: false, max_bytes: 0 }, uploading = false, failedPhotos = [];
  const status = (ok, text) => {
    $("connection").classList.toggle("online", ok);
    $("connection").querySelector("span").textContent = text;
  };
  const alive = () => { lastAlive = Date.now(); status(true, "自动更新中"); };
  function openImage(item) {
    active = item;
    $("original").src = item.url;
    $("open").href = item.url;
    $("copy-note").textContent = "长按原图可尝试拖入 Goodnotes，或使用系统“拷贝”菜单。";
    if (!viewer.open) viewer.showModal();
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
    for (const [id, node] of nodes) {
      if (!retained.has(id)) { node.remove(); nodes.delete(id); }
    }
    data.images.forEach((item, index) => {
      let node = nodes.get(item.id);
      if (!node) {
        node = document.createElement("div");
        node.className = "tile" + (seen ? " new" : "");
        node.tabIndex = 0;
        node.setAttribute("role", "button");
        node.setAttribute("aria-label", "查看图片原图");
        node.dataset.id = item.id;
        const img = new Image();
        img.alt = "图片，可长按拖入笔记";
        img.draggable = true;
        img.loading = index < 8 ? "eager" : "lazy";
        img.decoding = "async";
        img.width = item.width; img.height = item.height;
        img.src = item.url;
        let retries = 0;
        img.onerror = () => {
          node.classList.add("failed");
          const delay = Math.min(15000, 700 * 2 ** Math.min(retries++, 6));
          setTimeout(() => {
            if (node.isConnected && node.classList.contains("failed")) img.src = item.url;
          }, delay);
        };
        img.onload = () => { retries = 0; node.classList.remove("failed"); };
        node.append(img);
        node.addEventListener("click", () => openImage(item));
        node.addEventListener("keydown", event => {
          if (event.key === "Enter" || event.key === " ") { event.preventDefault(); openImage(item); }
        });
        nodes.set(item.id, node);
      }
      // Preserve existing DOM/image nodes; do not disrupt long press or a drag.
      const current = grid.children[index];
      if (current !== node) grid.insertBefore(node, current || null);
    });
    $("count").textContent = data.images.length;
    $("empty").hidden = data.images.length !== 0;
    if (active && !retained.has(active.id)) {
      viewer.close(); active = null; $("original").removeAttribute("src");
    }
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
      // Retry an image whose first fetch lost a connection, using its same original URL.
      grid.querySelectorAll(".failed img").forEach(img => { img.src = img.getAttribute("src"); });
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
    try { localStorage.setItem("snipgallery-size", value); } catch (_) {}
  });
  try {
    const value = Number(localStorage.getItem("snipgallery-size"));
    if (value >= 120 && value <= 320) {
      $("size").value = value;
      document.documentElement.style.setProperty("--tile", value + "px");
    }
  } catch (_) {}
  $("latest").onclick = () => window.scrollTo({ top: 0, behavior: "smooth" });
  $("close").onclick = () => viewer.close();
  viewer.addEventListener("close", () => { active = null; $("original").removeAttribute("src"); });
  $("copy").onclick = async () => {
    if (!active) return;
    if (!window.isSecureContext || !navigator.clipboard || !window.ClipboardItem || active.mime !== "image/png") {
      $("copy-note").textContent = "当前 HTTP 页面或图片格式不支持一键复制。请长按上方原图，选择系统“拷贝”；也可以点“打开原图”后操作。";
      return;
    }
    const url = active.url;
    $("copy").disabled = true;
    try {
      // Construct the promise during the tap so Safari can retain user activation.
      const blob = fetch(url).then(r => { if (!r.ok) throw new Error(); return r.blob(); });
      await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
      $("copy-note").textContent = "已复制，可在 Goodnotes 中尝试粘贴。";
    } catch (_) { $("copy-note").textContent = "系统未允许一键复制。请长按原图，选择“拷贝”，或打开原图后操作。"; }
    finally { $("copy").disabled = false; }
  };
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) { refresh(); connect(); }
  });
  window.addEventListener("online", () => { refresh(); connect(); });
  window.addEventListener("pageshow", event => { if (event.persisted) { refresh(); connect(); } });
  window.addEventListener("pagehide", () => { if (source) source.close(); });
  // Poll only as a fallback; SSE normally delivers within one scan interval.
  setInterval(() => {
    if (!document.hidden && Date.now() - lastAlive > 6000) { refresh(); connect(); }
  }, 3000);
  refresh(); connect();
})();
