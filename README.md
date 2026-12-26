# H3 Drama Studio

English | [繁體中文說明](README.zh-TW.md)

A lightweight Flask web UI for orchestrating multi-scene **MiniMax H3** drama / short-film workflows on top of **ComfyUI** — supporting Markdown storyboard import, I2V / Ref2V generation, 16:9 landscape & 9:16 portrait aspect ratios, lossless last-frame extraction with optional `RealESRGAN_x2plus` restoration, `ffmpeg` scene merging, Faster-Whisper + OpenCC Traditional Chinese subtitle generation & burning, and optional Tailscale mobile sharing.

## Features

- **Markdown Storyboard Import**: Parses `.md` scripts (`## 第 N 幕` or `## SN` sections with ```` ```text ```` / ```` ``` ```` prompt blocks) into editable per-scene cards.
- **I2V & Ref2V Modes**:
  - `I2V` (`fl2va` UNet + LoRA): custom start frames or auto-extracted lossless PNG last frames from the previous scene.
  - `Ref2V` (auto-switches to `ref2va` UNet + LoRA): configure up to **4 reference images** in the UI (`<Picture 1>` from the primary input plus `<Picture 2>` – `<Picture 4>` extra reference selectors/uploaders).
- **Motion + Audio Carry**: From scene 2 onward, toggle **Motion+Audio Carry** with `5 / 22 (recommended) / 39 / 56` frames. Uses ComfyUI `VHS_LoadVideo` → `MiniMaxH3AddGuide` to anchor the previous clip's trailing frames and audio, and automatically trims the overlapping head frames during `ffmpeg` merging and Whisper ASR alignment.
  - **Anti-drift tip**: In `REF2V + Motion + Audio Carry`, keep original character reference images attached instead of reusing `prev_last` (`Ref2V + prev_last` without `Carry` is blocked with HTTP 400). Use `I2V + Carry` when no reference images exist.
- **NSFW Base Model Auto-Detection & Override (`10Eros-Max`)**:
  - Supports `10Eros_Max_raw_v1.0_ref2va_int8.safetensors` in `models/diffusion_models/`.
  - Auto-switches when `Pussy`/`Penis` LoRAs are checked or EN/ZH NSFW keywords appear in `prompt` / `zh_translation`.
  - Priority: global `force_nsfw` checkbox ＞ per-scene `nsfw_model` (`auto` / `force` / `off`) ＞ auto-detection.
- **Pika 6-Step Toggle & Per-Scene Steps**:
  - Global `Pika 6-step` checkbox (enabled by default): ON attaches `pika_h3_flex_*` LoRA with 6-step `lcm` (+ 2-step refine on High); OFF skips Pika LoRA and runs native **20-step `res_multistep` + `BasicScheduler(simple)`**.
  - Per-scene `steps_mode` selector supports `global`, `pika6`, and `full20`.
- **Per-Scene Adult LoRA Strength Controls**:
  - `Pussy`: `hmpussy_v6` (default `0.35`) + `vagassist` (default `0.30`); `Penis`: `PenisV2` (default **`0.35`**).
  - Range `0–1.5`; setting `0` skips loading that LoRA node. With `10Eros-Max`, test without these LoRAs first and only add `0.3–0.5` if needed.
- **Landscape (16:9) & Portrait (9:16)**:
  - Low preview (`672×384` / `384×672`)
  - High 768p (`1344×768` / `768×1344`, with latent refinement)
- **Single-Frame Upscale / Restore**: Optional `RealESRGAN_x2plus.pth` restoration on extracted last frames to reduce multi-hop I2V degradation.
- **Audio, Subtitles & Merging**:
  - Merge all generated scenes with `ffmpeg`
  - Auto-transcribe dialogue with `faster-whisper` + `OpenCC` (Simplified → Traditional Chinese)
  - Edit `.srt` subtitles in-browser, compare against original script dialogue, and burn subtitles into the final MP4
- **Optional Tailscale Sharing**: Send the finished MP4 directly to a Tailscale device via `tailscale file cp`.

## Prerequisites

1. **ComfyUI** running locally (default `http://127.0.0.1:8188`) with MiniMax-H3 models and custom nodes installed:
   - `MiniMax-H3` (`diffusion_models`: `fl2va` & `ref2va`, `loras`: `pika_h3_flex_fl2va` & `pika_h3_flex_ref2va`, `text_encoders`, `vae`)
   - `MiniMaxH3AddGuide` & `VHS_LoadVideo` (ComfyUI-VideoHelperSuite, required for Motion + Audio Carry)
   - `BlockSparseAttention`
   - `ImageUpscaleWithModel` + `RealESRGAN_x2plus.pth` (for single-frame restoration)
2. **System tools**:
   - Python 3.10+
   - `ffmpeg` and `ffprobe` on `PATH`
   - (Optional) `tailscale` CLI if using mobile file transfer

## Quick Start

1. Place this directory inside your ComfyUI folder (e.g. `ComfyUI/h3_studio`) or configure paths via environment variables.
2. Install Python dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. (Optional) Copy `.env.example` and export environment variables:
   ```bash
   export COMFYUI_URL="http://127.0.0.1:8188"
   export COMFYUI_BASE_DIR="/path/to/comfyui"
   export H3_SCRIPTS_DIR="/path/to/scripts"
   export H3_TAILSCALE_TARGET=""
   ```
4. Start the studio:
   ```bash
   ./start.sh
   ```
5. Open `http://127.0.0.1:7860` in your browser.

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `COMFYUI_URL` | `http://127.0.0.1:8188` | ComfyUI API endpoint |
| `COMFYUI_BASE_DIR` | Parent directory of `h3_studio` | ComfyUI root containing `input/` and `output/` |
| `COMFYUI_INPUT_DIR` | `$COMFYUI_BASE_DIR/input` | Override ComfyUI input directory |
| `COMFYUI_OUTPUT_DIR` | `$COMFYUI_BASE_DIR/output` | Override ComfyUI output directory |
| `COMFYUI_DIFFUSION_MODELS_DIR` | `$COMFYUI_BASE_DIR/models/diffusion_models` | Diffusion models directory for NSFW model detection |
| `H3_NSFW_MODEL` | `10Eros_Max_raw_v1.0_ref2va_int8.safetensors` | Filename of the NSFW diffusion model |
| `H3_SCRIPTS_DIR` | `./scripts` | Directory containing `.md` storyboard scripts |
| `H3_TAILSCALE_TARGET` | *(empty)* | Default Tailscale target device name |
| `H3_STUDIO_HOST` | `127.0.0.1` | Flask bind host |
| `H3_STUDIO_PORT` | `7860` | Flask bind port |

## Storyboard Skill

See [skills/h3-drama-script/SKILL.md](skills/h3-drama-script/SKILL.md) for the Markdown storyboard format and MiniMax-H3 prompting guidelines.
