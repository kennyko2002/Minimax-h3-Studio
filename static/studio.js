let CURRENT_PROJECT = null;
let INPUT_IMAGES = [];
let INPUT_AUDIOS = [];

async function api(url, opts = {}) {
  const res = await fetch(url, opts);
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "API 請求失敗");
  return data;
}

function toggleHelper() {
  document.getElementById("helperBox").classList.toggle("open");
}

async function copyAntigravityPrompt() {
  const novel = document.getElementById("novelInput").value.trim();
  const fname = document.getElementById("targetMdName").value.trim() || "drama_script.md";
  if (!novel) return alert("請先貼上小說原文");
  const scriptsDir = window.H3_SCRIPTS_DIR || "scripts";
  const text = `請依 h3-drama-script 技能為以下小說產生完整的 MiniMax H3 分鏡腳本（每幕 10 秒、含繁體中文翻譯與首幀清單），並存成 ${scriptsDir}/${fname}：\n\n${novel}`;
  await navigator.clipboard.writeText(text);
  document.getElementById("copyHint").textContent = "已複製！請貼回 Antigravity 對話框生成，完成後點「重新掃描」即可載入。";
}

async function refreshScripts(autoLoadFirst = false) {
  const data = await api("/api/scripts");
  INPUT_IMAGES = data.input_images;
  INPUT_AUDIOS = data.input_audios;

  const sel = document.getElementById("scriptSelect");
  const prevVal = sel.value;
  sel.innerHTML = "";
  data.scripts.forEach(s => {
    const opt = document.createElement("option");
    opt.value = s.path;
    opt.textContent = `[${s.dir}] ${s.name}`;
    sel.appendChild(opt);
  });
  if (prevVal && data.scripts.some(s => s.path === prevVal)) sel.value = prevVal;

  const bgmSel = document.getElementById("bgmSelect");
  const prevBgm = bgmSel.value;
  bgmSel.innerHTML = `<option value="">無額外配樂</option>`;
  INPUT_AUDIOS.forEach(a => {
    const opt = document.createElement("option");
    opt.value = a;
    opt.textContent = a;
    bgmSel.appendChild(opt);
  });
  if (prevBgm) bgmSel.value = prevBgm;

  if (autoLoadFirst && data.scripts.length > 0) {
    await loadSelectedScript();
  }
}

async function loadSelectedScript() {
  const mdPath = document.getElementById("scriptSelect").value;
  if (!mdPath) return;
  try {
    CURRENT_PROJECT = await api("/api/project/load", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ md_path: mdPath }),
    });
    renderScenes();
    updateFinalPreview();
    if (CURRENT_PROJECT.srt_text) {
      document.getElementById("srtEditor").value = CURRENT_PROJECT.srt_text;
    } else {
      document.getElementById("srtEditor").value = "";
    }
    renderDialogueRef();
  } catch (err) {
    alert(`載入腳本失敗：${err.message}`);
  }
}

function renderDialogueRef() {
  const box = document.getElementById("dialogueRefBox");
  if (!box || !CURRENT_PROJECT) return;
  const items = CURRENT_PROJECT.script_dialogues || [];
  box.textContent = items.map(it => {
    const lines = it.dialogues.length ? it.dialogues.join(" / ") : "（無台詞）";
    return `第 ${String(it.idx).padStart(2, "0")} 幕 [${it.time_range}]：${lines}`;
  }).join("\n");
}

function collectSceneEdits() {
  if (!CURRENT_PROJECT) return;
  CURRENT_PROJECT.scenes.forEach(sc => {
    const pEl = document.getElementById(`prompt_${sc.idx}`);
    const sEl = document.getElementById(`seed_${sc.idx}`);
    const mEl = document.getElementById(`mode_${sc.idx}`);
    const iEl = document.getElementById(`inmode_${sc.idx}`);
    const cEl = document.getElementById(`custom_${sc.idx}`);
    const hpEl = document.getElementById(`hmpussy_${sc.idx}`);
    const hpsEl = document.getElementById(`hmpussy_s_${sc.idx}`);
    const vagsEl = document.getElementById(`vagassist_s_${sc.idx}`);
    const hpnEl = document.getElementById(`hmpenis_${sc.idx}`);
    const hpnsEl = document.getElementById(`hmpenis_s_${sc.idx}`);
    const nfEl = document.getElementById(`nsfw_${sc.idx}`);
    const stEl = document.getElementById(`steps_${sc.idx}`);
    const cmEl = document.getElementById(`carry_${sc.idx}`);
    const cfEl = document.getElementById(`carryf_${sc.idx}`);
    if (pEl) sc.prompt = pEl.value;
    if (sEl) sc.seed = parseInt(sEl.value || "500100", 10);
    if (mEl) sc.node_mode = mEl.value;
    if (iEl) sc.input_mode = iEl.value;
    if (cEl) sc.custom_image = cEl.value;
    if (hpEl) sc.use_hmpussy = hpEl.checked;
    if (hpsEl) sc.hmpussy_strength = parseFloat(hpsEl.value || "0.35");
    if (vagsEl) sc.vagassist_strength = parseFloat(vagsEl.value || "0.3");
    if (hpnEl) sc.use_hmpenis = hpnEl.checked;
    if (hpnsEl) sc.hmpenis_strength = parseFloat(hpnsEl.value || "0.35");
    if (nfEl) sc.nsfw_model = nfEl.value;
    if (stEl) sc.steps_mode = stEl.value;
    if (cmEl) sc.carry_motion = cmEl.checked;
    if (cfEl) sc.carry_frames = parseInt(cfEl.value || "22", 10);
    const refEls = [0, 1, 2].map(i => document.getElementById(`refimg_${sc.idx}_${i}`));
    if (refEls.some(Boolean)) {
      sc.ref_images = refEls.map(el => (el ? el.value.trim() : "")).filter(Boolean);
    }
  });
}

async function saveProject() {
  if (!CURRENT_PROJECT) return;
  collectSceneEdits();
  CURRENT_PROJECT = await api("/api/project/save", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(CURRENT_PROJECT),
  });
  renderScenes();
}

function renderScenes() {
  const undoBtn = document.getElementById("btnUndo");
  if (undoBtn) undoBtn.disabled = !Boolean(CURRENT_PROJECT?.can_undo);
  const grid = document.getElementById("scenesGrid");
  grid.innerHTML = "";
  const q = document.getElementById("qualitySelect").value;

  CURRENT_PROJECT.scenes.forEach(sc => {
    const card = document.createElement("div");
    card.className = "scene-card";

    const imgOptions = [`<option value="">-- 選擇 input 圖片 --</option>`]
      .concat(INPUT_IMAGES.map(fn => `<option value="${fn}" ${sc.custom_image === fn ? "selected" : ""}>${fn}</option>`))
      .join("");

    const carryOn = Boolean(sc.carry_motion) && sc.idx > 1;
    const carryFrames = [5, 22, 39, 56].includes(Number(sc.carry_frames)) ? Number(sc.carry_frames) : 22;
    const previewFile = sc.input_previews ? sc.input_previews[q] : null;
    const previewHtml = (carryOn && sc.node_mode === "i2v")
      ? `<div class="placeholder">🔗 已開啟 Motion+Audio Carry（將直接錨定第 ${sc.idx - 1} 幕最後 ${carryFrames} 幀動態＋音訊，合併時自動裁切重疊）</div>`
      : previewFile
      ? `<img src="/files/input/${encodeURIComponent(previewFile)}?t=${Date.now()}" alt="preview" />`
      : `<div class="placeholder">${sc.input_mode === "prev_last" && sc.idx > 1 ? `等待第 ${sc.idx - 1} 幕 (${q}) 生成尾幀...` : "尚未選擇首幀圖片"}</div>`;

    const lowVid = sc.videos?.low;
    const highVid = sc.videos?.high;
    const activeVid = q === "high" ? (highVid || lowVid) : (lowVid || highVid);
    const vidHtml = activeVid
      ? `<video controls src="/files/output/${encodeURIComponent(activeVid)}?t=${Date.now()}"></video>
         <div style="font-size:11px; color:var(--muted); margin-top:4px;">目前顯示: ${activeVid} ${lowVid && highVid ? "(Low/High 皆有)" : ""}</div>`
      : `<div class="placeholder">尚未生成影片</div>`;

    const usePussy = sc.use_hmpussy !== undefined
      ? Boolean(sc.use_hmpussy)
      : (Boolean(window.H3_HAS_HMPUSSY) && /\b(hmpussy|vagina|vulva|pussy)\b/i.test(sc.prompt || ""));
    const usePenis = sc.use_hmpenis !== undefined
      ? Boolean(sc.use_hmpenis)
      : (Boolean(window.H3_HAS_HMPENIS) && /\b(hmpenis|penis|cock)\b/i.test(sc.prompt || ""));
    const pussyStr = sc.hmpussy_strength !== undefined ? Number(sc.hmpussy_strength) : 0.35;
    const vagStr = sc.vagassist_strength !== undefined ? Number(sc.vagassist_strength) : 0.3;
    const penisStr = sc.hmpenis_strength !== undefined ? Number(sc.hmpenis_strength) : 0.35;
    const nsfwRe = /(?:\b(?:nsfw|nude|naked|nudity|topless|explicit|sexual|intercourse|penetration|penetrat(?:e|es|ed|ing)|penis|vagina|vulva|pussy|cock|dick|breasts?|nipples?|boobs?|areolas?|erect(?:ion)?|ejaculat(?:e|es|ing|ion)|orgasm|masturbat(?:e|es|ing|ion)|blowjob|oral\s+sex|cunnilingus|handjob|doggy\s*style|missionary|climax|hmpussy|hmpenis|vagassist|genitals?|fondl(?:e|es|ing)|have\s+sex|making\s+love)\b|(?:全裸|赤裸|裸體|露點|乳房|乳頭|乳暈|陰莖|陰道|下體|私處|做愛|性交|口交|自慰|高潮|抽插|插入|射精|情慾|色情|愛撫))/i;
    const nsfwText = `${sc.prompt || ""}\n${sc.zh_translation || ""}`;
    const nsfwAuto = Boolean(usePussy || usePenis || nsfwRe.test(nsfwText));
    const nsfwMode = ["auto", "force", "off"].includes(sc.nsfw_model) ? sc.nsfw_model : "auto";
    const stepsMode = ["global", "pika6", "full20"].includes(sc.steps_mode) ? sc.steps_mode : "global";
    const nsfwActive = Boolean(window.H3_HAS_NSFW_MODEL) && (nsfwMode === "force" || (nsfwMode === "auto" && nsfwAuto));
    const nsfwBadgeColor = !window.H3_HAS_NSFW_MODEL && (nsfwMode === "force" || nsfwAuto)
      ? "#d97706"
      : (nsfwActive ? "#dc2626" : "var(--muted)");
    const nsfwBadgeText = !window.H3_HAS_NSFW_MODEL
      ? (nsfwAuto ? "NSFW(未安裝)" : "未安裝")
      : (nsfwActive ? (nsfwMode === "force" ? "10Eros強制" : "10Eros自動") : (nsfwMode === "off" ? "預設強制" : "預設"));

    card.innerHTML = `
      <div class="scene-header">
        <span>${sc.title}</span>
        <div class="row">
          <select id="nsfw_${sc.idx}" style="font-size:11px; padding:2px 4px;" title="底模選擇：自動偵測 NSFW 或強制使用 ${window.H3_NSFW_MODEL_NAME || '10Eros-Max'} + Pika 6步 LoRA" onchange="onFieldChange(${sc.idx})">
            <option value="auto" ${nsfwMode === "auto" ? "selected" : ""}>底模: 自動${nsfwAuto ? " (NSFW)" : ""}</option>
            <option value="force" ${nsfwMode === "force" ? "selected" : ""} ${window.H3_HAS_NSFW_MODEL ? "" : "disabled"}>底模: 強制 10Eros-Max</option>
            <option value="off" ${nsfwMode === "off" ? "selected" : ""}>底模: 強制預設</option>
          </select>
          <select id="steps_${sc.idx}" style="font-size:11px; padding:2px 4px;" title="單幕步數：跟隨頂部「Pika 6步加速」勾選，或強制指定 6步 (Pika) / 20步 (無Pika)" onchange="onFieldChange(${sc.idx})">
            <option value="global" ${stepsMode === "global" ? "selected" : ""}>步數: 跟隨全域</option>
            <option value="pika6" ${stepsMode === "pika6" ? "selected" : ""}>步數: 6步 (Pika)</option>
            <option value="full20" ${stepsMode === "full20" ? "selected" : ""}>步數: 20步 (無Pika)</option>
          </select>
          <span style="font-size:10px; color:${nsfwBadgeColor}; font-weight:600;">${nsfwBadgeText}</span>
          <label style="font-size:11px; font-weight:400; display:flex; align-items:center; gap:3px; cursor:pointer;" title="此幕套用 hmpussy_v6 + vagassist LoRA">
            <input id="hmpussy_${sc.idx}" type="checkbox" ${usePussy ? "checked" : ""} ${window.H3_HAS_HMPUSSY ? "" : "disabled"} onchange="onFieldChange(${sc.idx})" />
            Pussy
            <input id="hmpussy_s_${sc.idx}" type="number" min="0" max="1.5" step="0.05" value="${pussyStr}" style="width:46px; padding:1px 3px; font-size:11px;" title="hmpussy_v6 強度 (預設 0.35，0 表示停用)" ${window.H3_HAS_HMPUSSY ? "" : "disabled"} onchange="onFieldChange(${sc.idx})" />
            <input id="vagassist_s_${sc.idx}" type="number" min="0" max="1.5" step="0.05" value="${vagStr}" style="width:46px; padding:1px 3px; font-size:11px;" title="vagassist 強度 (預設 0.30，0 表示停用)" ${window.H3_HAS_HMPUSSY ? "" : "disabled"} onchange="onFieldChange(${sc.idx})" />
          </label>
          <label style="font-size:11px; font-weight:400; display:flex; align-items:center; gap:3px; cursor:pointer;" title="此幕套用 PenisV2 LoRA">
            <input id="hmpenis_${sc.idx}" type="checkbox" ${usePenis ? "checked" : ""} ${window.H3_HAS_HMPENIS ? "" : "disabled"} onchange="onFieldChange(${sc.idx})" />
            Penis
            <input id="hmpenis_s_${sc.idx}" type="number" min="0" max="1.5" step="0.05" value="${penisStr}" style="width:46px; padding:1px 3px; font-size:11px;" title="PenisV2 強度 (預設 0.35，10Eros-Max 建議 0.3～0.5)" ${window.H3_HAS_HMPENIS ? "" : "disabled"} onchange="onFieldChange(${sc.idx})" />
          </label>
          <button onclick="runRange(${sc.idx}, ${sc.idx})" class="primary">跑這幕</button>
          <button onclick="runRange(${sc.idx}, ${CURRENT_PROJECT.scenes.length})">從這幕往後</button>
          <button onclick="insertSceneAfter(${sc.idx})" title="在此幕後方插入新的一幕（預設延續上一幀最後動作）">➕ 插入</button>
          <button onclick="deleteScene(${sc.idx})" class="danger" title="刪除此幕並自動順移後續幕次">🗑️ 刪除</button>
        </div>
      </div>

      <!-- 最上方：提示詞與 Seed -->
      <div class="block">
        <div class="block-label">
          <span>1. 提示詞 (Prompt) & Seed</span>
          <div class="row">
            <input id="seed_${sc.idx}" type="number" value="${sc.seed}" style="width:110px; padding:3px 6px;" />
            <button onclick="randomizeSeed(${sc.idx})" title="隨機 Seed">🎲</button>
          </div>
        </div>
        <textarea id="prompt_${sc.idx}" class="prompt-box">${escapeHtml(sc.prompt)}</textarea>
        ${sc.zh_translation ? `<div class="zh-trans">${escapeHtml(sc.zh_translation)}</div>` : ""}
      </div>

      <!-- 中間：輸入首幀或沿用前一幕尾幀 -->
      <div class="block">
        <div class="block-label">
          <span>2. 輸入畫面來源</span>
          <div class="row">
            ${previewFile ? `<button onclick="enhancePreview('${escapeHtml(previewFile)}')" style="font-size:11px; padding:3px 7px;" title="使用 RealESRGAN 提亮並銳化這張輸入圖">✨ 提亮銳化</button>` : ""}
            <select id="mode_${sc.idx}" onchange="onModeChange(${sc.idx})">
              <option value="i2v" ${sc.node_mode === "i2v" ? "selected" : ""}>I2V (單圖鎖定)</option>
              <option value="ref2v" ${sc.node_mode === "ref2v" ? "selected" : ""}>Ref2V (參考模式)</option>
            </select>
          </div>
        </div>
        ${sc.node_mode === "ref2v"
          ? `<div style="font-size:11px; color:#8ab4ff; margin-bottom:6px;">💡 建議：使用角色定妝照／參考圖（同場景連貫請開 Motion+Audio Carry，勿用尾幀）</div>`
          : (sc.recommend_text ? `<div style="font-size:11px; color:#8ab4ff; margin-bottom:6px;">💡 ${escapeHtml(sc.recommend_text)}</div>` : "")}
        ${sc.idx > 1 ? `
        <div class="row" style="margin-bottom:6px; align-items:center; gap:8px;">
          <label style="font-size:12px; display:flex; align-items:center; gap:4px; cursor:pointer; color:#9fd4b8;" title="使用 ComfyUI 原生 MiniMaxH3AddGuide 錨定前一幕尾段動態＋音訊，合併時自動裁掉開頭重疊幀">
            <input id="carry_${sc.idx}" type="checkbox" ${carryOn ? "checked" : ""} onchange="onFieldChange(${sc.idx})" />
            延續前幕動態+音訊 (Motion+Audio Carry)
          </label>
          <select id="carryf_${sc.idx}" style="font-size:11px; padding:2px 6px; ${carryOn ? "" : "display:none;"}" onchange="onFieldChange(${sc.idx})">
            <option value="5" ${carryFrames === 5 ? "selected" : ""}>5 幀 (~0.2s)</option>
            <option value="22" ${carryFrames === 22 ? "selected" : ""}>22 幀 (~0.9s，推薦)</option>
            <option value="39" ${carryFrames === 39 ? "selected" : ""}>39 幀 (~1.6s)</option>
            <option value="56" ${carryFrames === 56 ? "selected" : ""}>56 幀 (~2.3s)</option>
          </select>
        </div>` : ""}
        <div class="row" style="margin-bottom:6px; ${(carryOn && sc.node_mode === "i2v") ? "display:none;" : ""}">
          <select id="inmode_${sc.idx}" onchange="onFieldChange(${sc.idx})">
            <option value="prev_last" ${sc.input_mode === "prev_last" ? "selected" : ""} ${sc.idx === 1 ? "disabled" : ""}>沿用第 ${Math.max(1, sc.idx - 1)} 幕無損尾幀</option>
            <option value="custom" ${sc.input_mode === "custom" ? "selected" : ""}>${sc.node_mode === "ref2v" ? "使用自訂參考圖 (<Picture 1>)" : "使用額外自訂首幀"}</option>
          </select>
          <select id="custom_${sc.idx}" style="flex:1; ${sc.input_mode === "prev_last" ? "display:none;" : ""}" onchange="onFieldChange(${sc.idx})">${imgOptions}</select>
          <label style="cursor:pointer; font-size:12px; padding:4px 8px; border:1px solid var(--border); border-radius:6px; background:#263044; ${sc.input_mode === "prev_last" ? "display:none;" : ""}">
            上傳圖片
            <input type="file" accept="image/*" style="display:none;" onchange="uploadCustomImg(${sc.idx}, this)" />
          </label>
        </div>
        <div id="preview_${sc.idx}" class="preview-img-wrap">${previewHtml}</div>
        ${sc.node_mode === "ref2v" ? `
        <div style="margin-top:8px; padding-top:8px; border-top:1px solid var(--border);">
          <div style="font-size:11px; color:var(--muted); margin-bottom:6px;">
            Ref2V 額外參考圖（上方輸入圖為 &lt;Picture 1&gt;，最多共 4 張）
          </div>
          ${[0, 1, 2].map(ri => {
            const curRef = (sc.ref_images && sc.ref_images[ri]) ? sc.ref_images[ri] : "";
            const refOpts = [`<option value="">-- 未使用 --</option>`]
              .concat(INPUT_IMAGES.map(fn => `<option value="${fn}" ${curRef === fn ? "selected" : ""}>${fn}</option>`))
              .join("");
            return `
            <div class="row" style="margin-bottom:5px; align-items:center; gap:6px;">
              <span style="font-size:11px; color:#8ab4ff; min-width:68px;">&lt;Picture ${ri + 2}&gt;</span>
              <select id="refimg_${sc.idx}_${ri}" style="flex:1; font-size:12px;" onchange="onFieldChange(${sc.idx})">${refOpts}</select>
              <label style="cursor:pointer; font-size:11px; padding:3px 7px; border:1px solid var(--border); border-radius:6px; background:#263044;">
                上傳
                <input type="file" accept="image/*" style="display:none;" onchange="uploadRefImg(${sc.idx}, ${ri}, this)" />
              </label>
              ${curRef ? `<button onclick="clearRefImg(${sc.idx}, ${ri})" style="font-size:11px; padding:3px 6px;" title="清除此參考圖">✕</button>` : ""}
            </div>
            ${curRef ? `<img src="/files/input/${encodeURIComponent(curRef)}?t=${Date.now()}" alt="ref${ri + 2}" style="max-height:76px; border-radius:4px; margin:0 0 6px 74px; border:1px solid var(--border);" />` : ""}`;
          }).join("")}
        </div>` : ""}
      </div>

      <!-- 最下方：該幕影片輸出 -->
      <div class="block">
        <div class="block-label">
          <span>3. 本幕生成結果</span>
          <span>${highVid ? "✅ High" : ""} ${lowVid ? "✅ Low" : ""}</span>
        </div>
        ${vidHtml}
      </div>
    `;
    grid.appendChild(card);
  });
}

async function onModeChange(idx) {
  const mEl = document.getElementById(`mode_${idx}`);
  const iEl = document.getElementById(`inmode_${idx}`);
  const cmEl = document.getElementById(`carry_${idx}`);
  if (mEl && mEl.value === "ref2v") {
    if (iEl && iEl.value === "prev_last") iEl.value = "custom";
    if (cmEl && idx > 1) cmEl.checked = true;
  }
  await saveProject();
}

async function onFieldChange(idx) {
  await saveProject();
}

async function enhancePreview(filename) {
  const quality = document.getElementById("qualitySelect").value;
  const aspect = document.getElementById("aspectSelect").value;
  await api("/api/image/enhance", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ filename, quality, aspect }),
  });
  renderScenes();
}

function randomizeSeed(idx) {
  document.getElementById(`seed_${idx}`).value = Math.floor(100000000 + Math.random() * 900000000);
  saveProject();
}

async function uploadRefImg(idx, refSlot, inputEl) {
  const file = inputEl.files[0];
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  const res = await fetch("/api/upload/image", { method: "POST", body: fd });
  const data = await res.json();
  if (!res.ok) return alert(data.error || "上傳失敗");
  await refreshScripts(false);
  const sc = CURRENT_PROJECT.scenes.find(s => s.idx === idx);
  if (sc) {
    const arr = Array.isArray(sc.ref_images) ? [...sc.ref_images] : [];
    arr[refSlot] = data.filename;
    sc.ref_images = arr.filter(Boolean);
    await saveProject();
  }
}

async function clearRefImg(idx, refSlot) {
  const sc = CURRENT_PROJECT.scenes.find(s => s.idx === idx);
  if (!sc) return;
  const arr = Array.isArray(sc.ref_images) ? [...sc.ref_images] : [];
  arr.splice(refSlot, 1);
  sc.ref_images = arr.filter(Boolean);
  await saveProject();
}

async function uploadCustomImg(idx, inputEl) {
  const file = inputEl.files[0];
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  const res = await fetch("/api/upload/image", { method: "POST", body: fd });
  const data = await res.json();
  if (!res.ok) return alert(data.error || "上傳失敗");
  await refreshScripts(false);
  const sc = CURRENT_PROJECT.scenes.find(s => s.idx === idx);
  if (sc) {
    sc.input_mode = "custom";
    sc.custom_image = data.filename;
  }
  await saveProject();
}

async function runRange(fromIdx, toIdx) {
  await saveProject();
  const quality = document.getElementById("qualitySelect").value;
  const aspect = document.getElementById("aspectSelect").value;
  const force_nsfw = Boolean(document.getElementById("forceNsfwGlobal")?.checked);
  const use_pika = document.getElementById("usePikaGlobal") ? Boolean(document.getElementById("usePikaGlobal").checked) : true;
  await api("/api/scene/run", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ md_path: CURRENT_PROJECT.md_path, from_idx: fromIdx, to_idx: toIdx, quality, aspect, force_nsfw, use_pika }),
  });
}

function runAll() {
  if (!CURRENT_PROJECT) return;
  runRange(1, CURRENT_PROJECT.scenes.length);
}

async function cancelAll() {
  await api("/api/scene/cancel", { method: "POST" });
}

async function insertSceneAfter(afterIdx) {
  if (!CURRENT_PROJECT) return;
  await saveProject();
  CURRENT_PROJECT = await api("/api/scene/insert", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ md_path: CURRENT_PROJECT.md_path, after_idx: afterIdx }),
  });
  renderScenes();
  renderDialogueRef();
}

async function deleteScene(idx) {
  if (!CURRENT_PROJECT) return;
  if (!confirm(`確定要刪除第 ${idx} 幕嗎？（後續幕次與影片檔會自動遞補，也可按「復原幕次」還原）`)) return;
  await saveProject();
  CURRENT_PROJECT = await api("/api/scene/delete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ md_path: CURRENT_PROJECT.md_path, idx }),
  });
  renderScenes();
  renderDialogueRef();
}

async function undoSceneOp() {
  if (!CURRENT_PROJECT) return;
  CURRENT_PROJECT = await api("/api/scene/undo", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ md_path: CURRENT_PROJECT.md_path }),
  });
  renderScenes();
  renderDialogueRef();
}

async function withLoading(btnId, busyText, statusMsg, fn) {
  const btn = document.getElementById(btnId);
  const st = document.getElementById("postStatus");
  const origText = btn ? btn.textContent : "";
  if (btn) {
    btn.disabled = true;
    btn.style.opacity = "0.6";
    btn.textContent = busyText;
  }
  if (st) {
    st.style.color = "#ffd166";
    st.textContent = `⏳ ${statusMsg}`;
  }
  try {
    await fn();
    if (st) {
      st.style.color = "#2ecc71";
      st.textContent = `✅ 完成：${statusMsg}`;
    }
  } catch (err) {
    if (st) {
      st.style.color = "#e74c3c";
      st.textContent = `❌ 失敗：${err.message}`;
    }
    alert(err.message);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.style.opacity = "1";
      btn.textContent = origText;
    }
  }
}

async function mergeClips() {
  if (!CURRENT_PROJECT) return;
  const prefer = document.getElementById("mergePrefer").value;
  await withLoading("btnMerge", "⏳ 合併中...", "正在合併全部段落（重新編碼對齊時間軸）...", async () => {
    const data = await api("/api/postprocess/merge", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ md_path: CURRENT_PROJECT.md_path, prefer }),
    });
    CURRENT_PROJECT.merged_video = data.merged_video;
    updateFinalPreview();
  });
}

async function runAsr() {
  if (!CURRENT_PROJECT) return;
  const prefer = document.getElementById("mergePrefer").value;
  await withLoading("btnAsr", "⏳ 辨識中...", "正在逐幕執行 Whisper 語音辨識（約需 20～60 秒）...", async () => {
    const data = await api("/api/postprocess/asr", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ md_path: CURRENT_PROJECT.md_path, prefer }),
    });
    document.getElementById("srtEditor").value = data.srt_text;
  });
}

async function saveSrt() {
  if (!CURRENT_PROJECT) return;
  const srt_text = document.getElementById("srtEditor").value;
  await withLoading("btnSaveSrt", "⏳ 儲存中...", "正在儲存字幕檔 .srt...", async () => {
    const data = await api("/api/postprocess/save_srt", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ md_path: CURRENT_PROJECT.md_path, srt_text }),
    });
    CURRENT_PROJECT.srt_text = srt_text;
  });
}

async function burnSubtitles() {
  if (!CURRENT_PROJECT) return;
  const srt_text = document.getElementById("srtEditor").value;
  const bgm_name = document.getElementById("bgmSelect").value;
  await withLoading("btnBurn", "⏳ 壓制中...", "正在將字幕與配樂壓制成片...", async () => {
    const data = await api("/api/postprocess/burn", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ md_path: CURRENT_PROJECT.md_path, srt_text, bgm_name }),
    });
    CURRENT_PROJECT.final_sub_video = data.final_sub_video;
    updateFinalPreview();
  });
}

function updateFinalPreview() {
  if (!CURRENT_PROJECT) return;
  const vname = CURRENT_PROJECT.final_sub_video || CURRENT_PROJECT.merged_video || "";
  document.getElementById("finalVideoName").value = vname;
  if (vname) {
    document.getElementById("finalVideo").src = `/files/output/${encodeURIComponent(vname)}?t=${Date.now()}`;
  }
}

async function sendTailscale() {
  const filename = document.getElementById("finalVideoName").value.trim();
  const target = document.getElementById("tailscaleTarget").value.trim();
  if (!filename) return alert("尚無可傳送的影片");
  if (!target) return alert("請先輸入 Tailscale 目標裝置名稱");
  await withLoading("btnTailscale", "⏳ 傳送中...", `正在透過 Tailscale 傳送至 ${target}...`, async () => {
    await api("/api/share/tailscale", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ filename, target }),
    });
  });
}

function escapeHtml(str) {
  return (str || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

let LAST_BUSY = false;
let LAST_TASK = null;
async function pollStatus() {
  try {
    const md = CURRENT_PROJECT ? encodeURIComponent(CURRENT_PROJECT.md_path) : "";
    const st = await api(`/api/status?md_path=${md}`);
    const pill = document.getElementById("statusPill");
    if (st.busy) {
      pill.className = "status-pill busy";
      pill.textContent = `執行中：${st.current_task || ""} (排隊 ${st.queued.length})`;
    } else {
      pill.className = "status-pill";
      pill.textContent = st.last_error ? `錯誤：${st.last_error}` : "待機中";
    }
    document.getElementById("logBox").textContent = (st.logs || []).join("\n") || "等待操作...";

    // Refresh cards both when a task finishes and when the active shot advances (so prev_last previews show while running)
    if (st.project && ((LAST_BUSY && !st.busy) || (st.current_task && st.current_task !== LAST_TASK))) {
      CURRENT_PROJECT = st.project;
      renderScenes();
    }
    LAST_BUSY = st.busy;
    LAST_TASK = st.current_task;
  } catch (e) {}
}

document.getElementById("qualitySelect").addEventListener("change", () => {
  if (CURRENT_PROJECT) renderScenes();
});

refreshScripts(true);
setInterval(pollStatus, 3000);
