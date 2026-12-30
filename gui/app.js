const state = {
  html: "",
  jobId: "",
  timer: 0,
  hasSecret: false,
  publicIp: "",
  links: {
    platform: "https://developers.weixin.qq.com/platform/",
    mp: "https://mp.weixin.qq.com/",
    secret_doc: "https://developers.weixin.qq.com/doc/oplatform/developers/product/subscription_service/appid.html",
    whitelist_doc: "https://developers.weixin.qq.com/doc/oplatform/developers/basic_func/ip_whitelist.html",
  },
};

const $ = (id) => document.getElementById(id);

function escapeHtml(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function mediaUrl(path) {
  return `/api/media?path=${encodeURIComponent(path)}`;
}

async function api(path, options) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) {
    throw new Error(data.error || "请求失败");
  }
  return data;
}

function setLog(text) {
  $("log").textContent = text;
}

function appendLog(lines) {
  $("log").textContent = (lines || []).join("\n");
}

function setBanner(kind, html) {
  const banner = $("result-banner");
  banner.hidden = !html;
  banner.className = `result-banner ${kind || ""}`.trim();
  banner.innerHTML = html || "";
}

function setHelp(html) {
  const banner = $("help-banner");
  banner.hidden = !html;
  banner.innerHTML = html || "";
}

function updateCounts() {
  const titleLen = $("title").value.length;
  const digestLen = $("digest").value.length;
  const authorLen = $("author").value.length;
  $("title-count").textContent = `${titleLen} / 32`;
  $("digest-count").textContent = `${digestLen} / 120`;
  $("author-count").textContent = `${authorLen} / 16`;
  $("title-count").classList.toggle("over", titleLen > 32);
  $("digest-count").classList.toggle("over", digestLen > 120);
}

function applyLinks(links) {
  if (!links) return;
  state.links = { ...state.links, ...links };
  $("link-platform").href = state.links.platform;
  $("link-mp").href = state.links.mp;
  $("link-secret-doc").href = state.links.secret_doc;
  $("link-whitelist-doc").href = state.links.whitelist_doc;
}

function setPublicIp(ip) {
  state.publicIp = ip || "";
  const text = ip || "未能探测";
  $("status-ip").textContent = text;
  $("setup-ip").textContent = ip ? ip : "未能探测公网 IP，请自行确认";
  $("btn-copy-ip").hidden = !ip;
}

function fallbackCopy(text) {
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.left = "-9999px";
  document.body.appendChild(area);
  area.select();
  const ok = document.execCommand("copy");
  area.remove();
  return ok;
}

async function copyIp() {
  if (!state.publicIp) return;
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(state.publicIp);
    } else if (!fallbackCopy(state.publicIp)) {
      throw new Error("copy failed");
    }
    $("job-state").textContent = "已复制公网 IP";
    setLog(`公网 IP ${state.publicIp} 已复制。到开发者平台的开发密钥页，把它加进 API IP 白名单。`);
  } catch (error) {
    if (fallbackCopy(state.publicIp)) {
      $("job-state").textContent = "已复制公网 IP";
      setLog(`公网 IP ${state.publicIp} 已复制。到开发者平台的开发密钥页，把它加进 API IP 白名单。`);
      return;
    }
    setLog(`请手动复制公网 IP：${state.publicIp}`);
  }
}

function renderArticles(articles) {
  const list = $("article-list");
  list.innerHTML = "";
  if (!articles.length) {
    const empty = document.createElement("li");
    empty.textContent = "附近没有找到排版 HTML，请点「选文件」。";
    list.appendChild(empty);
    return;
  }
  articles.forEach((article) => {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.path = article.path;
    const title = article.display_name || article.name;
    button.innerHTML = `${escapeHtml(title)}<small>${escapeHtml(article.name)}</small>`;
    button.addEventListener("click", () => selectArticle(article.path));
    item.appendChild(button);
    list.appendChild(item);
  });
}

function markActive(path) {
  document.querySelectorAll(".article-list button").forEach((button) => {
    button.classList.toggle("active", button.dataset.path === path);
  });
}

function renderCover(path) {
  const box = $("cover-preview");
  if (!path) {
    box.hidden = true;
    $("cover-image").removeAttribute("src");
    $("cover-caption").textContent = "";
    return;
  }
  box.hidden = false;
  $("cover-image").src = mediaUrl(path);
  $("cover-caption").textContent = path.split("/").pop();
}

function renderInspect(info) {
  $("current-path").textContent = info.html_path;
  $("current-name").textContent = info.title || "未命名稿件";
  $("title").value = info.title || "";
  $("digest").value = info.digest || "";
  $("cover").value = info.cover || "";
  updateCounts();
  renderCover(info.cover || "");

  const images = info.images || [];
  $("image-summary").textContent = `${images.length} 张，按正文出现顺序上传。`;
  $("image-list").innerHTML = images
    .map((image, index) => {
      const size = `${(image.bytes / 1024).toFixed(1)} KB`;
      const flag = image.needs_prepare ? '<span class="need">需压缩</span>' : size;
      return `<li><span class="idx">${index + 1}</span><img src="${mediaUrl(image.path)}" alt="" /><span>${escapeHtml(image.name)}</span>${flag}</li>`;
    })
    .join("");

  $("warn-list").innerHTML = (info.warnings || [])
    .map((warning) => `<li>${escapeHtml(warning)}</li>`)
    .join("");

  $("btn-dry").disabled = false;
  $("btn-push").disabled = false;
  $("btn-open-html").disabled = false;
}

function setSetupReady(ready) {
  const sheet = $("setup-sheet");
  sheet.classList.toggle("is-ready", ready);
  sheet.classList.toggle("is-collapsed", ready);
  $("btn-toggle-setup").textContent = ready ? "更换凭证" : "收起";
  $("setup-lead").textContent = ready
    ? "凭证已保存在本机。接口不通时，先核对白名单，再检查 AppSecret 是否被重置。"
    : "先拿到开发密钥，再把本机公网 IP 加进白名单。凭证只写在这台电脑上。";
  $("app-secret").placeholder = ready ? "已保存，留空则不修改" : "只显示一次，请当场保存";
}

async function selectArticle(path) {
  state.html = path;
  markActive(path);
  $("job-state").textContent = "正在读稿";
  setBanner("", "");
  try {
    const info = await api("/api/inspect", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ html: path }),
    });
    renderInspect(info);
    $("job-state").textContent = "稿件已就绪";
    setLog("已读取正文、标题和配图清单。");
  } catch (error) {
    $("job-state").textContent = "读稿失败";
    setLog(error.message);
  }
}

async function browse(kind) {
  try {
    const data = await api("/api/browse", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind }),
    });
    return data.path || "";
  } catch (error) {
    const label = kind === "cover" ? "封面图" : "排版 HTML ";
    const path = window.prompt(`请粘贴${label}的完整路径`) || "";
    return path.trim().replace(/^["']|["']$/g, "");
  }
}

function helpHtml(help) {
  const items = help || [];
  if (items.includes("whitelist")) {
    return `<p>当前公网 IP 还不在白名单。先复制 <strong>${escapeHtml(state.publicIp || "左侧公网 IP")}</strong>，再到开发者平台加进去。
      <a href="${state.links.platform}" target="_blank" rel="noopener noreferrer">打开微信开发者平台</a>
      <a href="${state.links.whitelist_doc}" target="_blank" rel="noopener noreferrer">查看白名单说明</a></p>`;
  }
  if (items.includes("credentials")) {
    return `<p>先到开发者平台核对 AppID，并确认 AppSecret 已启用。
      <a href="${state.links.platform}" target="_blank" rel="noopener noreferrer">打开微信开发者平台</a>
      <a href="${state.links.secret_doc}" target="_blank" rel="noopener noreferrer">查看启用说明</a>
      <a href="${state.links.mp}" target="_blank" rel="noopener noreferrer">打开公众号后台</a></p>`;
  }
  return "";
}

async function pollJob() {
  if (!state.jobId) return;
  const job = await api(`/api/jobs/${state.jobId}`);
  appendLog(job.logs || []);
  if (job.status === "running") {
    $("job-state").textContent = "正在处理";
    return;
  }
  clearInterval(state.timer);
  state.timer = 0;
  $("btn-dry").disabled = false;
  $("btn-push").disabled = false;
  if (job.status === "error") {
    $("job-state").textContent = "失败";
    appendLog([...(job.logs || []), job.error]);
    const message = job.error || "写入失败";
    const help = [];
    if (message.includes("40164") || message.includes("白名单")) help.push("whitelist");
    if (message.includes("AppSecret") || message.includes("凭证") || message.includes("40125")) help.push("credentials");
    setBanner("bad", `<p>${escapeHtml(message)}</p>${helpHtml(help)}`);
    if (help.length) {
      $("setup-sheet").classList.remove("is-collapsed");
      setHelp(helpHtml(help));
    }
    return;
  }
  const result = job.result || {};
  if (result.dry_run) {
    $("job-state").textContent = "本地检查完成";
    appendLog([...(job.logs || []), "未调用微信接口。"]);
    setBanner(
      "ok",
      `<p>本地检查完成，没有调用微信接口。超限图片已压到临时目录，原图未改。</p>`
    );
    return;
  }
  $("job-state").textContent = "草稿已写入";
  const extra = [];
  if (result.preview_url) extra.push(`预览：${result.preview_url}`);
  extra.push("已自动打开浏览器，请在草稿箱核对后手动发布。");
  appendLog([...(job.logs || []), ...extra]);
  const preview = result.preview_url
    ? `<a href="${escapeHtml(result.preview_url)}" target="_blank" rel="noopener noreferrer">打开预览</a>`
    : "";
  setBanner(
    "ok",
    `<p>草稿已写入。请核对标题、封面和配图位置，确认后再手动发布。</p>
     <div class="result-actions">${preview}<a href="${state.links.mp}" target="_blank" rel="noopener noreferrer">打开公众号后台</a></div>`
  );
}

async function startDraft(dryRun) {
  if (!state.html) return;
  if (!dryRun) {
    if (!state.hasSecret) {
      $("setup-sheet").classList.remove("is-collapsed");
      $("job-state").textContent = "还没接入公众号";
      setLog("写入草稿箱前，先保存 AppID 和 AppSecret，并完成接口检查。");
      setHelp(helpHtml(["credentials"]));
      $("app-id").focus();
      return;
    }
    if ($("title").value.trim().length > 32) {
      $("job-state").textContent = "标题超限";
      setLog("标题超过 32 字，请改短后再写入草稿箱。");
      $("title").focus();
      return;
    }
    if (!$("cover").value.trim()) {
      $("job-state").textContent = "缺少封面";
      setLog("请指定一张 2.35:1 首图。");
      $("cover").focus();
      return;
    }
    const ok = window.confirm("将写入公众号草稿箱，不会群发。确认继续？");
    if (!ok) return;
  }
  $("btn-dry").disabled = true;
  $("btn-push").disabled = true;
  $("job-state").textContent = dryRun ? "正在本地检查" : "正在写入草稿箱";
  setLog("");
  setBanner("", "");
  const data = await api("/api/draft", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      html: state.html,
      title: $("title").value.trim(),
      digest: $("digest").value.trim(),
      author: $("author").value.trim(),
      cover: $("cover").value.trim(),
      open_comment: $("open-comment").checked,
      dry_run: dryRun,
      open_browser: true,
    }),
  });
  state.jobId = data.job_id;
  state.timer = setInterval(() => {
    pollJob().catch((error) => {
      clearInterval(state.timer);
      $("job-state").textContent = "失败";
      setLog(error.message);
    });
  }, 500);
}

async function saveCredentials() {
  const data = await api("/api/credentials", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      app_id: $("app-id").value.trim(),
      secret: $("app-secret").value.trim(),
    }),
  });
  $("app-secret").value = "";
  state.hasSecret = true;
  $("status-cred").textContent = `已保存 ${data.app_id}`;
  setSetupReady(true);
  setLog("凭证已写入本机 .env。");
  return data;
}

async function runDoctor() {
  $("job-state").textContent = "正在检查接口";
  const data = await api("/api/doctor", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ html: state.html || "" }),
  });
  applyLinks(data.links);
  setPublicIp(data.public_ip || "");
  state.hasSecret = Boolean(data.has_secret);
  $("status-cred").textContent = data.has_secret ? `已保存 ${data.app_id}` : "未配置";
  $("status-draft").textContent =
    data.draft_count === null || data.draft_count === undefined ? "—" : `${data.draft_count} 篇`;
  $("job-state").textContent = data.ok ? "接口可用" : "接口未就绪";
  if (!state.timer) setLog(data.message || "");
  setHelp(helpHtml(data.help));
  if (data.ok) {
    setSetupReady(true);
    setBanner("ok", `<p>${escapeHtml(data.message || "接口可用")}</p>`);
  } else {
    $("setup-sheet").classList.remove("is-collapsed");
    setBanner("bad", `<p>${escapeHtml(data.message || "接口未就绪")}</p>${helpHtml(data.help)}`);
  }
  return data;
}

async function boot() {
  const data = await api("/api/bootstrap");
  applyLinks(data.links);
  renderArticles(data.articles || []);
  $("app-id").value = data.app_id || "";
  state.hasSecret = Boolean(data.has_secret);
  $("status-cred").textContent = data.has_secret ? `已保存 ${data.app_id}` : "未配置";
  setSetupReady(Boolean(data.has_secret));
  if (!data.pillow) {
    setLog("当前环境没有 Pillow。超限图片压缩会失败，请先安装 requirements.txt。");
  }
  if (data.articles && data.articles[0]) {
    selectArticle(data.articles[0].path);
  }
  try {
    const ipData = await api("/api/ip");
    setPublicIp(ipData.public_ip || "");
  } catch (error) {
    setPublicIp("");
  }
}

$("title").addEventListener("input", updateCounts);
$("digest").addEventListener("input", updateCounts);
$("author").addEventListener("input", updateCounts);
$("cover").addEventListener("change", () => renderCover($("cover").value.trim()));

$("btn-pick-html").addEventListener("click", async () => {
  const path = await browse("html");
  if (path) selectArticle(path);
});

$("btn-pick-cover").addEventListener("click", async () => {
  const path = await browse("cover");
  if (path) {
    $("cover").value = path;
    renderCover(path);
  }
});

$("btn-toggle-secret").addEventListener("click", () => {
  const input = $("app-secret");
  const hidden = input.type === "password";
  input.type = hidden ? "text" : "password";
  $("btn-toggle-secret").textContent = hidden ? "隐藏" : "显示";
});

$("btn-toggle-setup").addEventListener("click", () => {
  const sheet = $("setup-sheet");
  const collapsed = sheet.classList.toggle("is-collapsed");
  $("btn-toggle-setup").textContent = collapsed ? (state.hasSecret ? "更换凭证" : "展开") : "收起";
});

$("btn-copy-ip").addEventListener("click", copyIp);
$("btn-copy-setup-ip").addEventListener("click", copyIp);

$("btn-save-cred").addEventListener("click", async () => {
  try {
    await saveCredentials();
  } catch (error) {
    setLog(error.message);
    setHelp(helpHtml(["credentials"]));
  }
});

$("btn-save-check").addEventListener("click", async () => {
  try {
    await saveCredentials();
    await runDoctor();
  } catch (error) {
    $("job-state").textContent = "检查失败";
    setLog(error.message);
    setHelp(helpHtml(["credentials"]));
  }
});

$("btn-doctor").addEventListener("click", async () => {
  try {
    await runDoctor();
  } catch (error) {
    $("job-state").textContent = "检查失败";
    setLog(error.message);
  }
});

$("btn-open-html").addEventListener("click", async () => {
  if (!state.html) return;
  try {
    await api("/api/open-file", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: state.html }),
    });
  } catch (error) {
    setLog(error.message);
  }
});

$("btn-dry").addEventListener("click", () => {
  startDraft(true).catch((error) => {
    $("btn-dry").disabled = false;
    $("btn-push").disabled = false;
    setLog(error.message);
  });
});

$("btn-push").addEventListener("click", () => {
  startDraft(false).catch((error) => {
    $("btn-dry").disabled = false;
    $("btn-push").disabled = false;
    setLog(error.message);
  });
});

boot().catch((error) => setLog(error.message));
