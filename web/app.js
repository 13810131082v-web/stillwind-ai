/* 微动 AI · Stillwind studio client. No frameworks, no external requests. */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const KIND_LABEL = { sway: "弹性摆动", wave: "水波起伏", glow: "光晕呼吸" };
  const KIND_COLOR = { sway: "#79e5d4", wave: "#78b7ff", glow: "#ffd08a" };
  const BLANK_PLAN = () => ({ version: 1, title: "我的微动", description: "", direction: [1, 0.05], master: 1, layers: [] });
  const nextFrame = () => new Promise((resolve) => requestAnimationFrame(() => resolve()));
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  const state = {
    health: null, project: null, plan: null, duration: 6, master: 1,
    selectedId: null, previewReady: false, previewVisible: false, playing: false,
    dirty: true, busyPreview: false, analyzing: false, loading: false,
    drawing: null, artW: 0, artH: 0, brushPx: 12,
    ai: { apiKey: "", baseUrl: "", model: "" },
    exportJob: null, exporting: false, toastTimer: null,
  };

  function toast(message, tone = "") {
    const node = $("toast");
    node.textContent = message;
    node.className = "toast show " + tone;
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => { node.className = "toast"; }, 4200);
  }

  async function api(path, options = {}) {
    let response;
    try {
      response = await fetch(path, options);
    } catch (error) {
      const failure = new Error("连接本地服务失败，请确认启动窗口还开着。");
      failure.code = "local_offline";
      throw failure;
    }
    let data = null;
    try { data = await response.json(); } catch (error) { /* handled below */ }
    if (!response.ok || !data || data.ok === false) {
      const failure = new Error((data && data.error && data.error.message) || `请求没有完成（HTTP ${response.status}）`);
      failure.code = data && data.error ? data.error.code : "http_error";
      failure.status = response.status;
      throw failure;
    }
    return data;
  }

  function postJson(path, body) {
    return api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  }

  function selectedLayer() {
    return state.plan ? state.plan.layers.find((layer) => layer.id === state.selectedId) || null : null;
  }
  function renderableLayers() {
    return state.plan ? state.plan.layers.filter((layer) => layer.visible && layer.strokes.length > 0) : [];
  }
  function serializedPlan() {
    const plan = JSON.parse(JSON.stringify(state.plan || BLANK_PLAN()));
    plan.master = state.master;
    return plan;
  }

  // ── AI configuration (kept in this tab's memory only) ────────────────────
  function envConfigured() { return Boolean(state.health && state.health.ai && state.health.ai.configured); }
  function updateAIStatus() {
    const pill = $("aiStatus");
    const configured = Boolean(state.ai.apiKey) || envConfigured();
    const model = state.ai.model || (state.health && state.health.ai && state.health.ai.model) || "deepseek-flash";
    pill.className = "status-pill " + (configured ? "ready" : "offline");
    $("aiStatusText").textContent = configured ? `AI 导演已就绪 · ${model}` : "离线模式 · 手动画也能做";
    $("aiEngineLabel").textContent = configured ? (state.ai.apiKey ? `本次会话 · ${model}` : `环境变量 · ${model}`) : "内置示例可离线体验";
  }
  async function loadHealth() {
    try {
      const data = await api("/api/health");
      state.health = data;
      if (!state.ai.baseUrl) state.ai.baseUrl = data.ai.base_url;
      if (!state.ai.model) state.ai.model = data.ai.model;
    } catch (error) {
      $("aiStatus").className = "status-pill offline";
      $("aiStatusText").textContent = "本地服务未连接";
    }
    updateAIStatus();
  }
  function openSettings() {
    $("apiKeyInput").value = state.ai.apiKey || "";
    $("modelInput").value = state.ai.model || "deepseek-flash";
    $("baseUrlInput").value = state.ai.baseUrl || "https://api.deepseek.com";
    $("apiKeyInput").placeholder = envConfigured() ? "环境变量已配置；留空沿用即可" : "sk-…";
    $("apiKeyInput").type = "password";
    $("toggleKey").textContent = "显示";
    openModal("settingsModal");
    setTimeout(() => $("apiKeyInput").focus(), 80);
  }
  function openModal(id) {
    $("modalBackdrop").hidden = false;
    $("settingsModal").hidden = id !== "settingsModal";
    $("helpModal").hidden = id !== "helpModal";
  }
  function closeModals() {
    $("modalBackdrop").hidden = true;
    $("settingsModal").hidden = true;
    $("helpModal").hidden = true;
  }

  // ── Canvas and overlays ───────────────────────────────────────────────────
  function fitArtboard() {
    if (!state.project) return;
    const stage = $("stage").getBoundingClientRect();
    if (stage.width < 20 || stage.height < 20) return;
    const ratio = state.project.width / state.project.height;
    const maxW = Math.max(80, stage.width - 38);
    const maxH = Math.max(80, stage.height - 34);
    let width = maxW, height = width / ratio;
    if (height > maxH) { height = maxH; width = height * ratio; }
    state.artW = Math.round(width); state.artH = Math.round(height);
    const board = $("artboard");
    board.style.width = state.artW + "px";
    board.style.height = state.artH + "px";
    updateOverlay();
    positionCursor();
  }
  function svgNode(name, attrs) {
    const el = document.createElementNS("http://www.w3.org/2000/svg", name);
    for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, String(value));
    return el;
  }
  function updateOverlay() {
    const overlay = $("overlay");
    overlay.replaceChildren();
    if (!state.plan || !state.artW) return;
    const w = state.artW, h = state.artH, short = Math.min(w, h);
    overlay.setAttribute("viewBox", `0 0 ${w} ${h}`);
    for (const layer of state.plan.layers) {
      if (!layer.visible) continue;
      const selected = layer.id === state.selectedId;
      const lineWidth = Math.max(1.6, 2 * layer.radius * short);
      for (const stroke of layer.strokes) {
        if (!stroke.length) continue;
        if (stroke.length > 1) {
          const points = stroke.map(([u, v]) => `${(u * w).toFixed(2)},${(v * h).toFixed(2)}`).join(" ");
          if (selected) overlay.appendChild(svgNode("polyline", { points, fill: "none", stroke: layer.color, "stroke-width": lineWidth + 4, "stroke-linecap": "round", "stroke-linejoin": "round", opacity: .16 }));
          overlay.appendChild(svgNode("polyline", { points, fill: "none", stroke: layer.color, "stroke-width": lineWidth, "stroke-linecap": "round", "stroke-linejoin": "round", opacity: selected ? .95 : .56 }));
        }
        const [u0, v0] = stroke[0];
        overlay.appendChild(svgNode("circle", { cx: u0 * w, cy: v0 * h, r: lineWidth / 2, fill: layer.color, opacity: selected ? .9 : .5 }));
        // A small ring marks the anchored root on the selected elastic layer.
        if (selected && layer.kind === "sway") {
          overlay.appendChild(svgNode("circle", { cx: u0 * w, cy: v0 * h, r: Math.max(3.2, lineWidth / 2 + 2), fill: "none", stroke: "#f5fffd", "stroke-width": 1.2, opacity: .8 }));
        }
      }
    }
  }
  function brushNorm() {
    const short = Math.min(state.artW, state.artH);
    return short > 0 ? (state.brushPx / 2) / short : .006;
  }
  function syncBrushFromLayer(layer) {
    if (!layer) return;
    const shown = state.artW ? 2 * layer.radius * Math.min(state.artW, state.artH) : state.brushPx;
    state.brushPx = clamp(Math.round(shown), 4, 56);
    $("brushRange").value = String(state.brushPx);
    $("brushOut").textContent = state.brushPx + " px";
  }
  function normFromEvent(event) {
    const rect = $("artboard").getBoundingClientRect();
    return [clamp((event.clientX - rect.left) / rect.width, 0, 1), clamp((event.clientY - rect.top) / rect.height, 0, 1)];
  }
  function positionCursor(event) {
    const cursor = $("brushCursor");
    if (!event || !state.artW) return;
    const rect = $("artboard").getBoundingClientRect();
    if (!rect.width) return;
    cursor.style.left = clamp(event.clientX - rect.left, 0, rect.width) + "px";
    cursor.style.top = clamp(event.clientY - rect.top, 0, rect.height) + "px";
    cursor.style.width = state.brushPx + "px";
    cursor.style.height = state.brushPx + "px";
  }
  function canPaintNow() {
    return Boolean(state.project && state.plan && state.selectedId && !state.busyPreview && !state.analyzing && !state.loading && !state.exportJob);
  }

  // ── Rendering the right-hand inspector ────────────────────────────────────
  function renderLayers() {
    const list = $("layerList");
    list.replaceChildren();
    const layers = state.plan ? state.plan.layers : [];
    $("layerCount").textContent = String(layers.length);
    $("emptyLayers").hidden = layers.length > 0;
    for (const layer of layers) {
      const row = document.createElement("div");
      row.className = "layer-item" + (layer.id === state.selectedId ? " selected" : "") + (!layer.visible ? " is-hidden" : "") + (!layer.strokes.length ? " layer-no-strokes" : "");
      row.style.setProperty("--layer-color", layer.color || KIND_COLOR[layer.kind]);
      row.dataset.id = layer.id;
      row.setAttribute("role", "button");
      row.tabIndex = 0;
      const swatch = document.createElement("span"); swatch.className = "layer-swatch";
      const body = document.createElement("div"); body.className = "layer-body";
      const name = document.createElement("span"); name.className = "layer-name"; name.textContent = layer.name;
      const meta = document.createElement("span"); meta.className = "layer-meta";
      meta.textContent = layer.strokes.length ? `${KIND_LABEL[layer.kind]} · ${Math.round(layer.strength * 100)}% · ${layer.strokes.length} 笔` : `${KIND_LABEL[layer.kind]} · 等待你在图上涂抹`;
      body.append(name, meta);
      const eye = document.createElement("button"); eye.type = "button"; eye.className = "layer-eye"; eye.textContent = layer.visible ? "◉" : "○"; eye.title = layer.visible ? "暂时隐藏这一层" : "重新显示这一层"; eye.setAttribute("aria-label", eye.title);
      eye.addEventListener("click", (event) => { event.stopPropagation(); layer.visible = !layer.visible; stopPreview(true); renderLayers(); updateControls(); });
      row.append(swatch, body, eye);
      const choose = () => { if (state.analyzing || state.loading) return; state.selectedId = layer.id; syncBrushFromLayer(layer); renderLayers(); updateControls(); };
      row.addEventListener("click", choose);
      row.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); choose(); } });
      list.appendChild(row);
    }
    renderEditor();
    updateOverlay();
  }
  function setRangeClass(input, layer) {
    input.classList.toggle("amber", Boolean(layer && layer.kind === "glow"));
    input.classList.toggle("blue", Boolean(layer && layer.kind === "wave"));
  }
  function renderEditor() {
    const layer = selectedLayer();
    const editor = $("layerEditor");
    editor.hidden = !layer;
    if (!layer) return;
    $("editorColor").style.background = layer.color || KIND_COLOR[layer.kind];
    $("editorName").textContent = layer.name;
    $("editorKind").textContent = KIND_LABEL[layer.kind];
    $("strengthRange").value = String(Math.round(layer.strength * 100));
    $("cyclesRange").value = String(layer.cycles);
    $("flexRange").value = String(Math.round(layer.flex * 100));
    $("phaseRange").value = String(Math.round(layer.phase * 10));
    $("flexRange").disabled = layer.kind === "glow";
    $("flexRange").classList.toggle("amber", layer.kind === "glow");
    $("flexRange").classList.toggle("blue", layer.kind === "wave");
    $("cyclesRange").classList.toggle("blue", layer.kind !== "sway");
    $("strengthRange").classList.toggle("amber", layer.kind === "glow");
    $("strengthRange").classList.toggle("blue", layer.kind === "wave");
    $("strengthOut").textContent = Math.round(layer.strength * 100) + "%";
    $("cyclesOut").textContent = layer.cycles + " 次 / 循环";
    $("flexOut").textContent = layer.kind === "glow" ? "仅亮度" : (layer.flex >= 0 ? "+" : "") + Math.round(layer.flex * 100);
    $("phaseOut").textContent = Number(layer.phase).toFixed(1) + " rad";
    const tips = {
      sway: "按住鼠标，从固定端向自由端涂抹。起笔处不动，收笔的发梢或衣角摆动最大；白色小圈是固定端。",
      wave: "在要起伏的水面、倒影、烟雾或薄纱上涂抹。调高弯曲值会得到更碎的波纹。",
      glow: "在灯光、烛火、光斑上点一下或短短涂抹。只改变明暗呼吸，不移动任何轮廓。",
    };
    $("brushTip").textContent = tips[layer.kind];
  }
  $("strengthRange").addEventListener("input", (event) => {
    const layer = selectedLayer(); if (!layer) return;
    layer.strength = clamp(Number(event.target.value) / 100, .04, .85);
    $("strengthOut").textContent = Math.round(layer.strength * 100) + "%";
    const meta = $("layerList").querySelector(`.layer-item[data-id="${layer.id}"] .layer-meta`);
    if (meta && layer.strokes.length) meta.textContent = `${KIND_LABEL[layer.kind]} · ${Math.round(layer.strength * 100)}% · ${layer.strokes.length} 笔`;
    stopPreview(true); updateControls(true);
  });
  $("cyclesRange").addEventListener("input", (event) => {
    const layer = selectedLayer(); if (!layer) return;
    layer.cycles = Number(event.target.value);
    $("cyclesOut").textContent = layer.cycles + " 次 / 循环";
    const meta = $("layerList").querySelector(`.layer-item[data-id="${layer.id}"] .layer-meta`);
    if (meta && layer.strokes.length) meta.textContent = `${KIND_LABEL[layer.kind]} · ${Math.round(layer.strength * 100)}% · ${layer.cycles} 次 · ${layer.strokes.length} 笔`.replace(" · " + layer.strokes.length + " 笔", " · " + layer.strokes.length + " 笔");
    stopPreview(true); updateControls(true);
  });
  $("flexRange").addEventListener("input", (event) => {
    const layer = selectedLayer(); if (!layer || layer.kind === "glow") return;
    layer.flex = clamp(Number(event.target.value) / 100, -.8, .8);
    $("flexOut").textContent = (layer.flex >= 0 ? "+" : "") + Math.round(layer.flex * 100);
    stopPreview(true); updateControls(true);
  });
  $("phaseRange").addEventListener("input", (event) => {
    const layer = selectedLayer(); if (!layer) return;
    layer.phase = clamp(Number(event.target.value) / 10, 0, 6.3);
    $("phaseOut").textContent = layer.phase.toFixed(1) + " rad";
    stopPreview(true); updateControls(true);
  });
  $("brushRange").addEventListener("input", (event) => {
    state.brushPx = Number(event.target.value);
    $("brushOut").textContent = state.brushPx + " px";
    const layer = selectedLayer();
    if (layer) { layer.radius = clamp(brushNorm(), .0018, .16); stopPreview(true); updateOverlay(); updateControls(true); }
    positionCursor(state.lastPointer || null);
  });
  $("clearLayerBtn").addEventListener("click", () => {
    const layer = selectedLayer(); if (!layer) return;
    if (!layer.strokes.length) { toast("这一层本来就没有笔触。"); return; }
    layer.strokes = []; stopPreview(true); renderLayers(); updateControls(true); toast("已清空这一层的笔触，可以重新涂抹。");
  });
  $("deleteLayerBtn").addEventListener("click", () => {
    const layer = selectedLayer(); if (!layer) return;
    state.plan.layers = state.plan.layers.filter((item) => item.id !== layer.id);
    state.selectedId = state.plan.layers.length ? state.plan.layers[0].id : null;
    stopPreview(true); renderLayers(); updateControls(true);
    if (state.selectedId) syncBrushFromLayer(selectedLayer());
  });

  // ── Painting ──────────────────────────────────────────────────────────────
  $("artboard").addEventListener("pointerdown", (event) => {
    if (event.button !== 0 || !canPaintNow()) return;
    const layer = selectedLayer();
    if (!layer) { toast("先添加一个运动图层，再在图上涂抹。"); return; }
    if (state.previewVisible) stopPreview(true);
    if (!layer.visible) { layer.visible = true; renderLayers(); }
    layer.radius = clamp(brushNorm(), .0018, .16);
    const points = [normFromEvent(event)];
    layer.strokes.push(points);
    state.drawing = { layerId: layer.id, pointerId: event.pointerId, points };
    try { $("artboard").setPointerCapture(event.pointerId); } catch (error) { /* not fatal */ }
    $("artboard").classList.remove("is-playing");
    state.dirty = true;
    positionCursor(event); updateOverlay(); updateControls(true);
    event.preventDefault();
  });
  $("artboard").addEventListener("pointermove", (event) => {
    state.lastPointer = event;
    if (!canPaintNow()) { $("brushCursor").hidden = true; return; }
    $("brushCursor").hidden = false;
    positionCursor(event);
    const drawing = state.drawing;
    if (!drawing || drawing.pointerId !== event.pointerId) return;
    const [u, v] = normFromEvent(event);
    const last = drawing.points[drawing.points.length - 1];
    const distancePx = Math.hypot((u - last[0]) * state.artW, (v - last[1]) * state.artH);
    if (distancePx >= 1.1 && drawing.points.length < 96) {
      drawing.points.push([Number(u.toFixed(5)), Number(v.toFixed(5))]);
      updateOverlay();
    }
  });
  function finishStroke(event) {
    const drawing = state.drawing;
    if (!drawing) return;
    if (event && drawing.pointerId !== event.pointerId) return;
    state.drawing = null;
    try { $("artboard").releasePointerCapture(drawing.pointerId); } catch (error) { /* already released */ }
    renderLayers(); updateControls(true);
  }
  $("artboard").addEventListener("pointerup", finishStroke);
  $("artboard").addEventListener("pointercancel", finishStroke);
  $("artboard").addEventListener("pointerleave", () => { if (!state.drawing) $("brushCursor").hidden = true; });

  // ── Adding a motion layer ─────────────────────────────────────────────────
  for (const button of document.querySelectorAll(".add-layer")) {
    button.addEventListener("click", () => {
      if (!state.project || state.analyzing || state.loading) return;
      const kind = button.dataset.add;
      stopPreview(true);
      const n = state.plan.layers.filter((item) => item.kind === kind).length + 1;
      const layer = {
        id: `${kind}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 5)}`,
        name: { sway: "手动摆动", wave: "水波 / 雾气", glow: "光晕呼吸" }[kind] + " " + n,
        kind, visible: true, color: KIND_COLOR[kind], radius: clamp(brushNorm(), .0018, .16),
        strength: { sway: .32, wave: .30, glow: .28 }[kind],
        cycles: kind === "glow" ? 2 : 1, phase: Number(((n - 1) * 1.1 % 6.2).toFixed(2)),
        flex: { sway: -.22, wave: .35, glow: 0 }[kind], strokes: [],
      };
      state.plan.layers.push(layer); state.selectedId = layer.id; state.dirty = true;
      syncBrushFromLayer(layer); renderLayers(); updateControls(true);
      toast({ sway: "在图上从发根 / 固定端，向发梢 / 自由端涂抹。", wave: "在水面、雾气或薄纱上涂抹一块区域。", glow: "在灯光或光斑上点一下，再生成预览。" }[kind]);
    });
  }

  // ── Preview and project lifecycle ─────────────────────────────────────────
  function stopPreview(markDirty = false) {
    const video = $("previewVideo");
    if (!video.hidden) { video.pause(); try { video.currentTime = 0; } catch (error) { /* noop */ } }
    video.hidden = true;
    state.previewVisible = false; state.playing = false;
    if (markDirty) state.dirty = true;
    updateTransport();
  }
  function setBusy(title, subtitle) {
    $("stageBusy").hidden = !title;
    if (title) { $("busyTitle").textContent = title; $("busySub").textContent = subtitle || ""; }
  }
  function updateTransport() {
    const play = $("playBtn");
    const has = Boolean(state.project && renderableLayers().length);
    const blocked = state.busyPreview || state.analyzing || state.loading || state.exporting;
    play.disabled = !has || blocked;
    play.classList.toggle("is-busy", state.busyPreview);
    if (state.busyPreview) { $("playLabel").textContent = "生成预览中…"; $("playIcon") && ($("playIcon").textContent = "◌"); }
    const icon = play.querySelector(".play-icon");
    if (state.previewVisible && state.playing) { $("playLabel").textContent = "暂停预览"; icon.textContent = "Ⅱ"; }
    else if (state.previewVisible) { $("playLabel").textContent = "继续播放"; icon.textContent = "▶"; }
    else if (state.previewReady && state.dirty) { $("playLabel").textContent = "更新动态预览"; icon.textContent = "↻"; }
    else { $("playLabel").textContent = "生成动态预览"; icon.textContent = "▶"; }

    const board = $("artboard");
    board.classList.toggle("is-playing", state.previewVisible);
    board.classList.toggle("can-paint", canPaintNow());
    if (!canPaintNow()) $("brushCursor").hidden = true;
    const badge = $("canvasBadge");
    badge.classList.toggle("playing", state.previewVisible && state.playing);
    badge.classList.toggle("editing", canPaintNow());
    let status = "原图 · 尚未添加运动";
    if (state.previewVisible && state.playing) status = "循环预览中 · 24 小时不重绘原画";
    else if (state.previewVisible) status = "预览已暂停 · 点继续播放";
    else if (state.plan && state.plan.layers.length) status = state.dirty ? `编辑中 · ${state.plan.layers.length} 个运动图层` : `已编排 · ${renderableLayers().length} 个运动图层`;
    if (state.previewVisible && state.playing) status = "循环预览中 · 仅动你选的地方";
    $("canvasBadgeText").textContent = status;
    const tag = $("modeTag");
    tag.className = "mode-tag" + (state.playing ? " is-playing" : canPaintNow() ? " is-editing" : "");
    tag.textContent = state.busyPreview ? "正在生成预览" : state.playing ? "● 循环预览" : state.analyzing ? "AI 读图中" : canPaintNow() ? (selectedLayer() && !selectedLayer().strokes.length ? "✎ 请在图上涂抹" : "编辑模式") : !state.project ? "等待画布" : state.previewReady ? "预览就绪" : "已就绪";
    if (!state.project) $("previewStatus").textContent = "打开示例或上传图片开始";
    else if (state.busyPreview) $("previewStatus").textContent = "正在从原图逐帧渲染低清预览…";
    else if (state.playing) $("previewStatus").textContent = `${state.duration} 秒无缝循环 · 12 fps 预演`;
    else if (state.previewVisible) $("previewStatus").textContent = "预览已暂停，点「继续播放」看完整循环";
    else if (state.dirty) $("previewStatus").textContent = has ? "方案已更新，点「更新动态预览」查看效果" : "添加 AI 方案或手动涂抹后再生成预览";
    else $("previewStatus").textContent = `${state.duration} 秒循环已生成 · 可继续调节或导出`;
  }
  function updateControls() {
    const project = Boolean(state.project);
    const has = Boolean(project && renderableLayers().length);
    const lock = state.analyzing || state.loading || state.busyPreview;
    $("durationSelect").disabled = !project || lock;
    $("durationSelect").value = String(state.duration);
    $("masterRange").disabled = !project || lock;
    $("masterRange").value = String(Math.round(state.master * 100));
    $("masterOut").textContent = Math.round(state.master * 100) + "%";
    $("analyzeBtn").disabled = !project || lock;
    $("analyzeBtn").classList.toggle("is-busy", state.analyzing);
    $("analyzeLabel").textContent = state.analyzing ? "AI 正在读图…" : has ? "让 AI 重新导演" : "让 AI 看这张图";
    for (const button of document.querySelectorAll(".add-layer")) button.disabled = !project || lock;
    const exportLock = !has || lock || state.exporting;
    $("exportMp4Btn").disabled = exportLock;
    $("exportGifBtn").disabled = exportLock;
    if (!project) $("modeTag").textContent = "等待画布";
    updateTransport();
  }
  async function playPreview() {
    const video = $("previewVideo");
    if (!video.hidden && !state.dirty) {
      if (video.paused) {
        try { await video.play(); state.playing = true; } catch (error) { toast("浏览器暂停了自动播放，再点一次继续。"); }
        updateTransport();
      } else { video.pause(); state.playing = false; updateTransport(); }
      return;
    }
    await generatePreview();
  }
  async function generatePreview() {
    if (!state.project || state.busyPreview || state.analyzing || state.loading) return;
    if (!renderableLayers().length) { toast("还没有可播放的运动。让 AI 导演写方案，或添加图层后涂抹。", "error"); return; }
    state.busyPreview = true; setBusy("微风正在成形…", "低清预演 · 12 fps · 逐帧从原图采样"); updateControls();
    await nextFrame();
    try {
      const data = await postJson(`/api/projects/${state.project.id}/preview`, { plan: serializedPlan(), duration: state.duration, master: state.master });
      const video = $("previewVideo");
      video.pause(); video.removeAttribute("src"); video.load();
      video.src = data.preview_url; video.hidden = false; video.loop = true; video.muted = true; video.playsInline = true;
      state.previewVisible = true; state.previewReady = true; state.playing = false;
      await new Promise((resolve, reject) => {
        const ready = () => { cleanup(); resolve(); };
        const failed = () => { cleanup(); reject(new Error("预览视频无法解码，请再生成一次。")); };
        const cleanup = () => { video.removeEventListener("loadeddata", ready); video.removeEventListener("error", failed); };
        video.addEventListener("loadeddata", ready, { once: true }); video.addEventListener("error", failed, { once: true });
        video.load();
      });
      try { await video.play(); state.playing = true; } catch (error) { state.playing = false; }
      state.dirty = false;
      toast(`动态预览好了：${data.meta.frames} 帧，用时 ${data.meta.seconds}s。`, "success");
    } catch (error) {
      stopPreview(false); toast(error.message || "预览生成失败，请重试。", "error");
    } finally {
      state.busyPreview = false; setBusy(null); updateControls(); fitArtboard();
    }
  }
  $("playBtn").addEventListener("click", playPreview);
  $("previewVideo").addEventListener("click", playPreview);
  $("previewVideo").addEventListener("play", () => { state.playing = true; updateTransport(); });
  $("previewVideo").addEventListener("pause", () => { state.playing = false; updateTransport(); });
  $("durationSelect").addEventListener("change", (event) => {
    state.duration = Number(event.target.value); if (state.plan) state.plan.master = state.master;
    stopPreview(true); updateControls();
  });
  $("masterRange").addEventListener("input", (event) => {
    const value = Number(event.target.value); state.master = value / 100; if (state.plan) state.plan.master = state.master;
    $("masterOut").textContent = value + "%"; stopPreview(true); updateControls();
  });

  async function openExample(id) {
    if (state.analyzing || state.loading || state.busyPreview) { toast("先等当前这一步完成。"); return; }
    state.loading = true; stopPreview(true); setBusy("正在打开示例…", "准备画布与离线运动方案"); updateControls();
    await nextFrame();
    try {
      const data = await postJson(`/api/examples/${id}/open`, {});
      await adoptProject(data.project, data.plan, data.duration || 6);
      for (const card of document.querySelectorAll(".example-card")) card.classList.toggle("active", card.dataset.id === id);
      toast("示例已就绪，正在为你预演 6 秒微风…", "success");
      state.loading = false; setBusy(null); updateControls();
      await generatePreview();
      return;
    } catch (error) { toast(error.message || "示例打开失败。", "error"); }
    state.loading = false; setBusy(null); updateControls();
  }

  async function adoptProject(project, plan, duration) {
    state.project = project;
    state.plan = plan || BLANK_PLAN();
    state.duration = duration || 6; state.master = Number(state.plan.master || 1);
    state.selectedId = state.plan.layers.length ? state.plan.layers[0].id : null;
    state.previewReady = false; state.previewVisible = false; state.dirty = true;
    $("fileName").textContent = project.filename || project.title || "未命名图片";
    $("imageDims").textContent = `${project.width} × ${project.height}` + (project.resized ? " · 已优化尺寸" : "");
    $("emptyState").hidden = true; $("artboard").hidden = false;
    $("aiResult").hidden = true; $("jobPanel").hidden = true; $("jobDownload").hidden = true;
    const image = $("baseImage");
    await new Promise((resolve, reject) => {
      image.onload = () => resolve();
      image.onerror = () => reject(new Error("图片无法显示。"));
      image.src = project.image_url + "?t=" + Date.now();
      if (image.complete && image.naturalWidth) resolve();
    });
    const video = $("previewVideo"); video.pause(); video.hidden = true; video.removeAttribute("src"); video.load();
    await nextFrame(); fitArtboard();
    if (state.selectedId) syncBrushFromLayer(selectedLayer()); else { state.brushPx = 12; $("brushRange").value = "12"; $("brushOut").textContent = "12 px"; }
    renderLayers(); updateControls();
    $("previewStatus").textContent = "方案已就绪，正在准备动态预览…";
  }

  async function uploadFile(file) {
    if (!file) return;
    if (!/^image\/(png|jpeg|webp|bmp)$/i.test(file.type) && !/\.(png|jpe?g|webp|bmp)$/i.test(file.name)) { toast("请选择 PNG、JPG、WebP 或 BMP 图片。", "error"); return; }
    if (file.size > 30 * 1024 * 1024) { toast("图片超过 30 MB，请压缩后再试。", "error"); return; }
    if (state.analyzing || state.loading || state.busyPreview) { toast("先等当前这一步完成。"); return; }
    state.loading = true; stopPreview(true); setBusy("正在整理你的画布…", "本地读取图片 · 不发送到任何服务器"); updateControls();
    await nextFrame();
    try {
      const response = await fetch("/api/projects", { method: "POST", headers: { "Content-Type": file.type || "application/octet-stream", "X-File-Name": encodeURIComponent(file.name) }, body: await file.arrayBuffer() });
      let data; try { data = await response.json(); } catch (error) { data = null; }
      if (!response.ok || !data || !data.ok) throw new Error((data && data.error && data.error.message) || "上传没有完成。");
      data.project.filename = file.name;
      await adoptProject(data.project, BLANK_PLAN(), 6);
      // Keep the original filename for display; the server sanitizes stored names separately.
      $("fileName").textContent = file.name;
      for (const card of document.querySelectorAll(".example-card")) card.classList.remove("active");
      toast(data.project.resized ? "图片已就绪；为保持流畅，长边已缩到 2560px。" : "图片已就绪。写下你的想法，让 AI 导演给一份运动方案。", "success");
    } catch (error) { toast(error.message || "图片读取失败。", "error"); }
    state.loading = false; setBusy(null); updateControls(); fitArtboard();
  }

  // ── AI director ───────────────────────────────────────────────────────────
  function showAiResult(title, description, foot) {
    const node = $("aiResult"); node.replaceChildren(); node.hidden = false;
    const strong = document.createElement("strong"); strong.textContent = title || "AI 导演方案";
    const p = document.createElement("span"); p.textContent = description || "";
    const small = document.createElement("div"); small.style.color = "#73988f"; small.style.marginTop = "3px"; small.textContent = foot || "";
    if (p.textContent) node.append(strong, p, small); else node.append(strong, small);
  }
  async function analyze() {
    if (!state.project || state.analyzing || state.busyPreview || state.exporting) return;
    if (!state.ai.apiKey && !envConfigured()) {
      toast("先填入 API Key，或打开免费离线示例体验。", "error"); openSettings(); return;
    }
    state.analyzing = true; stopPreview(true); setBusy("AI 导演正在读图…", "看懂光影和轮廓 · 写一份可编辑的运动脚本，不重绘像素"); updateControls();
    await nextFrame();
    let succeeded = false;
    try {
      const payload = { intent: $("promptInput").value.trim(), duration: state.duration, api_key: state.ai.apiKey || undefined, base_url: state.ai.baseUrl || undefined, model: state.ai.model || undefined };
      const data = await postJson(`/api/projects/${state.project.id}/analyze`, payload);
      state.plan = data.plan; state.master = Number(data.plan.master || 1); state.selectedId = data.plan.layers.length ? data.plan.layers[0].id : null;
      state.dirty = true; state.previewReady = false;
      if (state.selectedId) syncBrushFromLayer(selectedLayer()); else { state.brushPx = 12; $("brushRange").value = "12"; $("brushOut").textContent = "12 px"; }
      renderLayers();
      const usage = data.provider && data.provider.usage ? data.provider.usage.total_tokens : 0;
      showAiResult(data.plan.title, data.plan.description, `${data.plan.layers.length} 个运动图层 · ${usage ? "AI 用量 " + usage.toLocaleString() + " tokens · " : ""}可以继续涂抹微调`);
      toast("AI 导演已经写好运动方案，马上为你预演。", "success"); succeeded = true;
    } catch (error) {
      toast(error.message || "AI 导演暂时没有给出方案。", "error");
      if (["auth_failed", "not_configured", "bad_endpoint", "bad_model", "insufficient_balance"].includes(error.code)) { setTimeout(openSettings, 280); }
    } finally {
      state.analyzing = false; setBusy(null); updateControls();
    }
    if (succeeded) await generatePreview();
  }
  $("analyzeBtn").addEventListener("click", analyze);
  $("promptInput").addEventListener("input", () => { $("promptCount").textContent = String($("promptInput").value.length); });
  for (const button of document.querySelectorAll(".suggestions button")) {
    button.addEventListener("click", () => { $("promptInput").value = button.dataset.prompt; $("promptInput").dispatchEvent(new Event("input")); $("promptInput").focus(); });
  }

  // ── Export jobs ───────────────────────────────────────────────────────────
  async function exportVideo(format) {
    if (!state.project || state.exporting || state.busyPreview || state.analyzing || state.loading) return;
    if (!renderableLayers().length) { toast("还没有可以导出的运动图层。", "error"); return; }
    state.exporting = true; updateControls();
    const panel = $("jobPanel"); panel.hidden = false; panel.classList.remove("error");
    $("jobTitle").textContent = format === "mp4" ? "正在渲染 MP4 成片" : "正在渲染循环 GIF";
    $("jobStage").textContent = "提交渲染任务…"; $("jobBar").style.width = "2%"; $("jobPercent").textContent = "0%"; $("jobDownload").hidden = true;
    try {
      const data = await postJson(`/api/projects/${state.project.id}/export`, { plan: serializedPlan(), duration: state.duration, master: state.master, format });
      state.exportJob = data.job.id; updateJobPanel(data.job);
      await pollJob(data.job.id, format);
    } catch (error) {
      state.exporting = false; panel.classList.add("error"); $("jobTitle").textContent = "导出没有开始"; $("jobStage").textContent = error.message || "请重试"; updateControls();
    }
  }
  function updateJobPanel(job) {
    $("jobStage").textContent = job.stage || "正在渲染…";
    const pct = clamp(Number(job.progress || 0), 0, 100);
    $("jobBar").style.width = pct + "%"; $("jobPercent").textContent = pct + "%";
  }
  async function pollJob(id, format) {
    for (let attempts = 0; attempts < 2400; attempts++) {
      if (state.exportJob !== id) return;
      let data;
      try { data = await api(`/api/jobs/${id}`); } catch (error) { await sleep(850); continue; }
      const job = data.job; updateJobPanel(job);
      if (job.status === "done") {
        state.exporting = false; state.exportJob = null;
        $("jobTitle").textContent = format === "mp4" ? "MP4 成片已就绪" : "循环 GIF 已就绪";
        $("jobBar").style.width = "100%"; $("jobPercent").textContent = "100%";
        const result = job.result || {};
        $("jobStage").textContent = `${result.width} × ${result.height} · ${job.elapsed ?? result.seconds ?? ""}s · ${(result.bytes / 1048576).toFixed(1)} MB`;
        const dl = $("jobDownload"); dl.href = job.download_url + "?f=" + Date.now(); dl.download = job.filename || ""; dl.hidden = false;
        toast(`${format.toUpperCase()} 已渲染完成，点右下角「保存到本机」。`, "success"); updateControls(); return;
      }
      if (job.status === "error") {
        state.exporting = false; state.exportJob = null; $("jobPanel").classList.add("error"); $("jobTitle").textContent = "导出遇到问题"; $("jobStage").textContent = job.error || "请重试"; toast(job.error || "导出失败。", "error"); updateControls(); return;
      }
      await sleep(500);
    }
    state.exporting = false; state.exportJob = null; $("jobPanel").classList.add("error"); $("jobStage").textContent = "等待超时，可以重新导出。"; updateControls();
  }
  $("exportMp4Btn").addEventListener("click", () => exportVideo("mp4"));
  $("exportGifBtn").addEventListener("click", () => exportVideo("gif"));
  $("jobClose").addEventListener("click", () => { $("jobPanel").hidden = true; });

  // ── Header, uploads, settings, shortcuts ─────────────────────────────────
  $("uploadBtn").addEventListener("click", () => $("fileInput").click());
  $("emptyUpload").addEventListener("click", () => $("fileInput").click());
  $("fileInput").addEventListener("change", async (event) => { const file = event.target.files[0]; event.target.value = ""; if (file) await uploadFile(file); });
  $("settingsBtn").addEventListener("click", openSettings);
  $("helpBtn").addEventListener("click", () => openModal("helpModal"));
  for (const button of document.querySelectorAll("[data-close-modal]")) button.addEventListener("click", closeModals);
  $("modalBackdrop").addEventListener("mousedown", (event) => { if (event.target === $("modalBackdrop")) closeModals(); });
  $("toggleKey").addEventListener("click", () => { const input = $("apiKeyInput"); const show = input.type === "password"; input.type = show ? "text" : "password"; $("toggleKey").textContent = show ? "隐藏" : "显示"; });
  $("saveSettingsBtn").addEventListener("click", () => {
    const base = $("baseUrlInput").value.trim() || "https://api.deepseek.com";
    if (!/^https:\/\//i.test(base) && !/^http:\/\/(localhost|127\.0\.0\.1|\[::1\])(?::\d+)?(?:\/|$)/i.test(base)) { toast("接口地址需要是 HTTPS，或本机 http://127.0.0.1 服务。", "error"); return; }
    state.ai.apiKey = $("apiKeyInput").value.trim();
    state.ai.baseUrl = base.replace(/\/+$/, ""); state.ai.model = $("modelInput").value.trim() || "deepseek-flash";
    closeModals(); updateAIStatus(); updateControls();
    toast(Boolean(state.ai.apiKey) || envConfigured() ? "AI 设置已保存在这次页面会话中。" : "已保存；当前仍是离线模式。", "success");
  });
  let dragDepth = 0;
  $("stage").addEventListener("dragenter", (event) => { if (!event.dataTransfer || !Array.from(event.dataTransfer.types || []).includes("Files")) return; event.preventDefault(); dragDepth++; $("stage").classList.add("dragging"); });
  $("stage").addEventListener("dragover", (event) => { if (event.dataTransfer && Array.from(event.dataTransfer.types || []).includes("Files")) { event.preventDefault(); event.dataTransfer.dropEffect = "copy"; } });
  $("stage").addEventListener("dragleave", () => { dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) $("stage").classList.remove("dragging"); });
  $("stage").addEventListener("drop", async (event) => { event.preventDefault(); dragDepth = 0; $("stage").classList.remove("dragging"); const file = event.dataTransfer && event.dataTransfer.files[0]; if (file) await uploadFile(file); });
  window.addEventListener("resize", () => { fitArtboard(); });
  window.addEventListener("keydown", (event) => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test((event.target && event.target.tagName) || "");
    if (event.key === "Escape") {
      if (!$("modalBackdrop").hidden) closeModals();
      else if (state.drawing) finishStroke();
      else if (state.playing) { $("previewVideo").pause(); state.playing = false; updateTransport(); }
    }
    if (event.code === "Space" && !typing && !state.busyPreview && !state.analyzing) { event.preventDefault(); if (!$("playBtn").disabled) playPreview(); }
  });

  // ── Boot ──────────────────────────────────────────────────────────────────
  async function loadExamples() {
    try {
      const data = await api("/api/examples");
      const list = $("exampleList"); list.replaceChildren();
      for (const example of data.examples) {
        const card = document.createElement("button"); card.type = "button"; card.className = "example-card"; card.dataset.id = example.id;
        const thumb = document.createElement("div"); thumb.className = "example-thumb";
        const img = document.createElement("img"); img.alt = example.title; img.src = example.image_url; img.draggable = false; img.loading = "lazy";
        const offline = document.createElement("span"); offline.className = "example-offline"; offline.textContent = "离线可玩";
        const play = document.createElement("span"); play.className = "example-play"; play.textContent = "▶";
        thumb.append(img, offline, play);
        const meta = document.createElement("div"); meta.className = "example-meta";
        const title = document.createElement("strong"); title.textContent = example.title;
        const sub = document.createElement("small"); sub.textContent = example.subtitle;
        meta.append(title, sub); card.append(thumb, meta);
        card.addEventListener("click", () => openExample(example.id));
        list.appendChild(card);
      }
    } catch (error) { $("exampleList").innerHTML = '<div class="empty-layers"><span>示例没有加载出来</span></div>'; }
  }
  loadHealth(); loadExamples(); renderLayers(); updateControls();
})();
