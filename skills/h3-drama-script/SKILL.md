---
name: h3-drama-script
description: >-
  將小說或故事段落改寫為完整的 MiniMax H3 分幕影片腳本（每幕 10 秒、不省略劇情、自然轉場），以角色定妝照＋REF2VA（及 VIG MiniMax H3 Director Motion+Audio Carry 無縫延續）為主、複雜構圖幕輔以首幀，並提供繁體中文翻譯、總幕數與參考圖清單，以及本機 Intel B70 ComfyUI（Pika 6 步＋SOL-Attn／20 步原品質）生成含繁體中文字幕影片的標準流程。
---

# MiniMax H3 短劇腳本與 B70 Director / REF2VA 生成規範

當使用者要求將故事／小說段落製作成 MiniMax 影片腳本或直接生成影片時，必須嚴格遵守以下規則。

## 1. 腳本拆幕與內容規範

1. **完整保留內容**：保留重要對話、動作細節與情緒轉折，依劇情長度自然拆分為多幕；拆幕與改寫時需檢視整體劇情的連貫性及合理性。
2. **固定幕長**：每幕固定為 **10 秒**（在 ComfyUI H3 中對應 `243` frames @ 24fps = 10.125 秒），時間戳記嚴格遞增且落於 `00:00.000`–`00:10.000` 內。
3. **自然轉場與參考圖／首幀判斷（定妝照 REF2VA＋VIG Director Motion/Audio Carry 為主）**：
   - **一般單幕與跨場景切換（`REF2VA` 為主）**：優先準備**角色定妝照**（及必要之固定場景參考圖），以 `REF2VA`（`minimax_h3_ref2va_pruned_int8_convrot` + `pika_h3_flex_ref2va_v1_bf16`）直接引用角色 `<Picture 1>`、`<Picture 2>`…生成，無需為每一幕都重畫首幀。
   - **需要製作首幀的時機**：僅在 **(a) 站位／構圖複雜或含關鍵道具**（如多人特定前後景、舉特定相框／道具、特殊鏡頭角度），需鎖定開局畫面時才額外製作首幀圖（可於 `I2VA` 鎖第 0 幀，或於 `REF2VA` 同時放入首幀＋角色定妝照）。
   - **同場景連續戲份（原生 Motion + Audio Carry，免開 VIG 介面）**：優先使用通用腳本 **`/home/knyi/comfyui-h3/run_h3_drama.py`**（底層呼叫 ComfyUI 原生 **`MiniMaxH3AddGuide`**）對續接幕錨定前一段最後 **`22` 幀動態（約 0.92 秒）＋對應 `1` 秒音訊**（於標題加上 `CARRY` / `延續` 或傳入 `--carry N`），並於合併時自動裁掉開頭重疊的 `22` 幀，讓動作、運鏡、環境音與聲線跨幕不斷氣；僅在無法取得前段影片時才退回 I2V 尾幀串接（或選用 VIG Director 網頁時間軸介面進行互動微調）。**建議**：即使開啟 `Motion + Audio Carry`，若該幕使用 **`REF2VA` 模式**，仍建議**保留角色定妝照**作為參考圖輸入（不要因為開了 Carry 就清空定妝照），避免連續多幕延續後五官與衣著逐步漂移；只有確實沒有定妝照時，才改用 `I2V + Carry`（`T2VA` 3 欄位且不引用 `<Picture 1>`）。
4. **提示詞格式（嚴格區分模式，通過 VIG 官方校驗器）**：
   - 遵守 `h3-prompt-writing` 與 VIG 校驗規範，**嚴禁混用 Base 與 REF2VA 欄位**：
     - **`REF2VA` 模式（6 欄位）**：必含且依序為 `subject_definitions:`（定義 `<Picture 1>`…、`<Subject 1>`… 的五官、髮型、眼鏡與當前衣著）、`summary:`、`retention_analysis:`、`detailed_description:`、`overall_soundscape:`、`non_diegetic_music:`；**不可**加上 `For the target video, at 0.00 seconds...` 前綴。
     - **`I2VA` 模式（3 欄位＋首幀前綴）**：開頭須帶 `For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.`，接續 `integrated_multimodal_description:`、`overall_soundscape:`、`non_diegetic_music:`（內文直接描述角色外貌，不使用 `<Subject N>`）。
     - **VIG `Motion Carry` 續接幕（`context_frames >= 5`，視為 `T2VA` 3 欄位）**：**不可**加 `For the target video...` 首幀前綴，直接以 `integrated_multimodal_description:`、`overall_soundscape:`、`non_diegetic_music:` 開頭。
   - **`summary:` 與動感對齊（REF2VA 適用）**：`summary:` 會直接影響模型對全域節奏與運鏡的判斷，須與 `detailed_description:` 的節奏、運鏡及鏡頭數保持一致，不可只寫靜態情節摘要。需要加強動感時，依該幕實際分鏡同步加入 `brisk physical motion`、`shifting camera framing`（若有 `[Shot 2]` 切鏡才加上 `and a cut to a tight reaction close-up`）。
   - **中文對白與說話者標記（VIG 強制校驗）**：中文對白原文保留於 `<d>[Chinese] ...</d>` 內（去除過度驚嘆號 `！` 以維持自然語氣），**每句 `<d>` 前必須明確標註說話者 ID**（例如 `<Subject 1> (S1) says in a calm adult female voice, <d>[Chinese] ...</d>` 或 `The 41-year-old woman (S1) says...`），否則無法通過 VIG 格式校驗。**旁白／心聲必須與畫面角色主詞徹底脫鉤**：禁止寫 `The young man (S1) says in an off-screen voiceover:`（否則 H3 會讓畫面中對應角色同步張嘴），應改寫為 **`An unseen off-screen male/female narrator (S0) says in a calm voiceover: <d>[Chinese] ...</d>`**，並明確描述畫面中角色「緊閉雙唇（`keeps his/her mouth firmly closed without speaking`）並持續進行無聲肢體反應」。
   - **雙向同步互動與動態運鏡（禁止陪站發呆）**：每幕不可只安排一人說話或動作而讓另一人在旁全程僵直站立／發呆（例如連續數幕站在門邊拿鑰匙不動）；必須為所有在場角色設計雙向同步互動（走位坐下、眼神交流、手勢比劃、遞接道具、表情反應），並避免全片每幕皆寫 `The camera holds a static shot.`，適時加入緩推／微橫移或 `[Shot 2]` 反應特寫切鏡。 
   - **單幕字數與語速上限（防 10 秒加速）**：每幕固定 10 秒，中文對白與旁白總字數應控制在 **35～45 字以內**（正常語速約每秒 3.5～4.5 字，並預留 1～2 秒動作與呼吸停頓）。若單段台詞或旁白超過 45 字，務必拆分為兩幕，避免塞入過多台詞導致模型自動加速唸詞而顯得急促不自然。
   - **男女聲調與配樂統一**：各幕 `overall_soundscape:` 應使用一致的男女聲線描述；若後製要自行混入連續配樂，各幕 `non_diegetic_music:` 統一設為 `None. Pure diegetic ambient sound and natural dialogue only, with no background music.`，避免每 10 秒出現斷裂的背景音樂。
5. **畫面與物理防呆規範**：
   - **單一道具線性軌跡**：同一件道具（如內褲、手機、衣物）在單一 10 秒內只能有一條線性狀態軌跡，不可前半段已拿在手上、後半段又從身上脫下，避免生成兩件重複道具；並明確寫出 `the single ...`。
   - **防動作鬼打牆（三段式單向進程＋收束姿態）**：每幕 10 秒不得只寫單一短動作（如揮手、擁抱、拿取藥瓶）以免模型在剩餘秒數反覆重播同一動作；必須拆為「起手（0–3s）→ 轉折／收手（3–6s）→ 收束姿態（6–10s）」的單向進程，對短動作明確加上一次性限定與結束後靜止狀態（如 `gives one brief wave, then lowers her hand and keeps it resting still`、`pulls her into one steady embrace and holds her continuously until the shot ends`、`sets the single bottle down once and leaves it untouched`），或於第 4–5 秒切 `[Shot 2]` 臉部反應特寫轉移焦點。若短戲份採彈性縮短幀數或後製裁除重複尾段，**必須先以 Whisper ASR 確認最後一句台詞已完整說完並保留至少 0.5 秒呼吸尾音緩衝**，嚴禁切斷任何對話或旁白。
   - **雙手占用上限**：避免在同一幕讓單一角色同時執行兩項占用雙手的精細動作（如手持電話＋塗乳液），以免長出第三隻手。
   - **表情去誇張化**：害羞／臉紅改用 `looks shy and slightly flustered`、`looks bashful` 等神情描述，避免 `blushes crimson`、`cheeks flushed` 造成臉頰色塊。
   - **禁用否定詞**：`detailed_description` 一律使用正面空間／狀態描述（如 `clear gap of open air`、`completely bare`），避免出現不希望發生的動詞名詞。
   - **防背景亂碼與假字幕**：場景中的招牌、海報、書架、螢幕等應搭配 `shallow depth of field, softly blurred background` 與無字色塊描述；靜態密集對白幕可加上 `clean borderless raw camera footage`，避免模型自己在畫面底部生出假字幕。
6. **回覆必備項目**：
   - 總幕數與總時長
   - 明確列出**哪幾幕需要製作首幀**（其餘沿用前一幕尾幀）
   - 每一幕的 **MiniMax H3 英文腳本** ＋ **繁體中文翻譯**

## 2. 本機 ComfyUI 768p I2V 生成與後製標準流程

1. **XPU VRAM 與記憶體防撞規範（生成前必做）**：
   - 本機 Intel Battlemage XPU（32 GB VRAM）與本機 vLLM 容器（如 `qw38speed`／`vllm-openai-xpu`，預設 `--gpu-memory-utilization 0.94`）共用同一張顯示卡。啟動 `comfyui-h3` 或開始生成影片前，**務必先檢查並暫停佔用 XPU 的 LLM 容器**（例如記錄原本為執行狀態後執行 `docker stop qw38speed`，並視需要停用未使用的 `comfyui-h3-llm`），避免雙方同時搶 VRAM 導致顯存溢出至系統 RAM／Swap，進而引發 `comfyui-h3` OOM（`Exited 137`）或桌面／Antigravity 假死。
   - 全部影片生成完成、不再需要 ComfyUI 後（可於後製前先停止 `comfyui-h3`），**務必將原先執行中的 LLM 服務與 vLLM 一併完整重啟恢復**（因 `qw38speed` 容器入口為 `sleep infinity`，不可只執行 `docker start qw38speed`；應執行 `/home/knyi/llm-scaler-qw38.v32.sh restart` 並確認 `http://127.0.0.1:18080/v1/models` 回應 HTTP 200）。
   - 當主機同時運行高記憶體佔用服務（如 `win10` VM）時，批次生成預設加上 `--no-enhance-last`，避免在 H3 與 `RRDBNet` 模型間反覆切換觸發 OOM。
2. **ComfyUI 端點、VIG Director 與模型**：
   - **通用執行腳本（推薦，免開 VIG 介面）**：`/home/knyi/comfyui-h3/run_h3_drama.py`（自動依 `## S<N>` 標題與欄位判斷 `REF2VA` / `I2VA` / `T2VA`，支援 `--carry` 透過原生 `MiniMaxH3AddGuide` 無縫延續動態＋音訊、`--quality low|high`、`--aspect 9:16|16:9`、`--steps pika6|full20`、`--nsfw`（切換 `10Eros_Max_raw_v1.0_ref2va_int8.safetensors` 非加速版）、`--dry-run` 與 `--merge-only`）。
   - **互動介面（可選）**：`VIG-MiniMaxH3-Director-B70-SOL-Pika6Step.json` 與 `VIG-MiniMaxH3-Director-B70-SOL.json`。
   - Base 模型（T2VA / I2VA / Motion Carry）：`minimax_h3_fl2va_pruned_int8_convrot.safetensors` + `pika_h3_flex_fl2va_v1_bf16.safetensors`（6 步 `lcm` + `pika_6step` 排程，配 `BlockSparseAttention` `sol-attn`）
   - Ref2VA 模型（定妝照／多圖參考）：`minimax_h3_ref2va_pruned_int8_convrot.safetensors` + `pika_h3_flex_ref2va_v1_bf16.safetensors`（6 步 `lcm` + `pika_6step` 排程，配 `BlockSparseAttention` `sol-attn`；若重要對白幕要更自然人聲，可於 VIG 單幕切 20 步原品質重算）
   - **H3 Studio 網頁介面（`http://127.0.0.1:7860/`）**：支援自動偵測 NSFW 切換 `10Eros_Max_raw_v1.0_ref2va_int8.safetensors`（頂部可勾選「強制 NSFW 底模」，單幕可設 `auto / force / off`）、頂部 `Pika 6步加速` 開關（預設勾選）與單幕 `步數: 跟隨全域 / 6步 / 20步`、以及單幕 `Pussy`（`hmpussy_v6` 預設 `0.35`、`vagassist` 預設 `0.30`）與 `Penis`（`PenisV2` 預設 `0.35`）強度調整（設 `0` 略過節點；搭配 `10Eros-Max` 建議先不勾選測試原生表現，不夠再補 `0.3～0.5`）。
   - NSFW 底模（`--nsfw`）：`10Eros_Max_raw_v1.0_ref2va_int8.safetensors`（來自 `TenStrip/10Eros-Max`，`beta5 + beta7 + sulphur3` hybrid 非加速版，支援 `REF2VA` 與 `I2VA`/`FL2VA`；預設搭配 `--steps pika6` 掛載 `pika_h3_flex_ref2va_v1_bf16.safetensors` 跑 6 步，亦可選 `--steps full20` 跑原生無 LoRA 20 步）
   - 文本編碼器：`qwen3vl_32b_minimax_h3_int8_convrot.safetensors`（`CLIPLoader` type=`minimax`）
   - VAE：`minimax_h3_video_vae_int8_convrot.safetensors` 與 `minimax_h3_audio_vae_fp32.safetensors`
   - 提示詞寫手（可選）：`http://127.0.0.1:8080/v1`（純 CPU `Qwen3-4B`，不佔 B70 顯存）
3. **解析度與兩段式精修（無放大）**：
   - **快速預覽（`--quality low`）**：直接以 `672×384`、`243 frames` 單段採樣（`ManualSigmas`: `1.0, 0.972973, 0.923077, 0.8, 0.571429, 0.333333, 0.0`），快速確認動作與運鏡。
   - **低品質獨立審查關卡（必做，進入高品質前強制執行）**：低品質全幕生成完畢後，**優先先將低品質全幕合併成一支完整預覽片（含音軌與初步字幕），直接呼叫 `/home/knyi/gemini_web_review.mjs` 送交網頁版 Gemini 完整觀看審片**（走使用者 Gemini 網頁版額度，且比靜態抽幀更能抓出動態換臉、口型／發音怪腔、表情與台詞衝突及轉場硬傷；**逾時強制排查**：若 `gemini_web_review.mjs` 發生逾時無回應，**嚴禁未查證就推測為拒審並跳過此步驟**，必須先連上 Chrome CDP `127.0.0.1:9222` 檢查分頁 `document.body.innerText` 與 DOM 狀態，排查是否被「同意」確認彈窗、未登入或上傳卡住擋住，排除後重新送審直到確實取得文字回覆；若確認收到網頁版 Gemini 的明確拒絕訊息（如內容政策限制），再改切分合規片段送審，並向使用者誠實說明哪段未由 Gemini 觀看、僅以本機多幀抽樣＋Whisper ASR 核對；僅在網頁版確認未登入或服務不可用時，才退回產出每幕 5 幀拼圖＋Whisper ASR 對照並派出獨立 `research` subagent 審查）。審查涵蓋：角色五官與服裝一致性、肢體與手部合理性、眼神與情緒對齊、道具物理連貫性、I2V 尾幀串接自然度、背景亂碼／假字幕及發音／台詞完整度，輸出逐幕 `PASS` / `MINOR` / `MUST_FIX` 報告。**硬性誠實與放行規範**：每次審片回傳後，**必須原封不動向使用者回報網頁版 Gemini 的原始判定（`READY` 或 `NEED_FIX`）與完整殘留問題清單**，嚴禁自行將 `NEED_FIX` 包裝成「關鍵項目過關」或擅自合理化忽略；凡 `MUST_FIX`（及連動受影響的 I2V 串接幕）須在低品質階段修正提示詞或換 seed 重抽並複檢，**未取得網頁版 Gemini 明確 `READY`（或由使用者本人看過 `NEED_FIX` 清單後明確拍板放行）前，嚴禁啟動 `--quality high` 正式生成**；凡需請使用者決定是否重修或放行時，須同步以 `schedule` 工具設 180 秒計時器，若使用者超過 3 分鐘未回覆，則自動以較嚴格方式（繼續修正至通過）執行，不無限期停等。
   - **正式輸出（`--quality high`，768p）**：直接以 `1344×768`、`243 frames` 跑第一段採樣後，**不做放大**，直接把潛空間接進第二段 `SamplerCustomAdvanced`（`ManualSigmas`: `0.25, 0.125, 0.0`，即 `denoise 0.25` 兩步精修）提升皮膚質感與五官細節。
   - **尾幀擇優挑選、裁切與臉部防漂移（I2V 串接必做）**：
     - **最後幾幀擇優**：需要以尾幀接續下一幕時，不盲取絕對最後 1 幀（第 243 幀），改從**最後 0.5～1 秒（約最後 12～24 幀）且該幕台詞已講完的靜默／環境音空檔**抽取 6～8 張候選幀（無損 PNG），對照**第 1 幕原始角色定妝照**挑選「人物五官維持最接近原設、臉部清晰無動態模糊、非半閉眼／張大嘴定格且手部正常」的一幀（記錄幀號 `k`）作為下一幕 `first_frame`。
     - **截掉多餘與重複幀**：合併成片時，須將上一幕視訊精確裁切至第 **`k - 1` 幀**（保留 `0..k-1`，截掉第 `k` 幀與後段多餘幀，避免與下一幕第 0 幀重複造成卡頓），音軌同步裁切於 `k / 24` 秒並於接點做 10～20ms 極短淡出入防爆音。
     - **臉部微漂移先拉回再接**：挑圖或審查時若發現該幕尾幀的五官已出現明顯漂移或偏離原始人設，須先參考**原始角色定妝照**對該張選定尾幀做局部修臉／換臉錨定（僅修正五官、不動背景與肢體姿勢），再送入下一幕 `first_frame`，避免跑偏的臉逐幕累積放大。
   - **任意幕重跑**：腳本應支援 `--scene N`、`--from-scene N --to-scene M --merge-all`、`--merge-only`，並支援記錄／讀取每幕選定尾幀幀號 `k` 以自動裁切多餘幀並存為無損 PNG 供下一幕 `first_frame` 接續。
4. **語音辨識對齊字幕與合併輸出**：
   - 合併段落時重新編碼音視訊以防止跨段時間軸漂移。
   - 使用 **`faster-whisper`** 逐段對實際生成音軌執行語音辨識取得真實台詞與精確時間軸（開啟低門檻 VAD `threshold=0.25` ＋ `condition_on_previous_text=False`，**不可將整串台詞塞進 `initial_prompt`** 以免靜音外洩或幻覺；過濾純標點與常見幻覺詞、嚴格夾限 `[0, dur]`，並以 `OpenCC("s2twp")` 轉為繁體中文／修正專有名詞同音字；若完全無辨識結果再退回該幕腳本台詞）。
   - 腳本保留 `--use-existing-srt` 參數，讓使用者手動微調 `.srt` 後直接壓制、不再重跑 Whisper；並提供 `--bgm` 參數供合併時混入統一連續配樂。
   - `ffmpeg` 輸出維持原生 `1344×768`（不額外升頻或裁切），使用 `-crf 20 -maxrate 8M -bufsize 16M` 控制檔案大小。
