#!/usr/bin/env python3
"""MiniMax H3 Drama Studio — Flask backend for 768p I2V/Ref2V storyboard workflow."""

import difflib
import glob
import json
import os
import queue
import re
import subprocess
import threading
import time
import urllib.request
import wave
from pathlib import Path

import numpy as np
from flask import Flask, jsonify, render_template, request, send_from_directory
from faster_whisper import WhisperModel
from opencc import OpenCC

STUDIO_DIR = Path(__file__).resolve().parent
COMFY_URL = os.environ.get("COMFYUI_URL", "http://127.0.0.1:8188")
BASE_DIR = Path(os.environ.get("COMFYUI_BASE_DIR", str(STUDIO_DIR.parent)))
INPUT_DIR = Path(os.environ.get("COMFYUI_INPUT_DIR", str(BASE_DIR / "input")))
OUTPUT_DIR = Path(os.environ.get("COMFYUI_OUTPUT_DIR", str(BASE_DIR / "output")))
LORAS_DIR = Path(os.environ.get("COMFYUI_LORAS_DIR", str(BASE_DIR / "models" / "loras")))
DIFFUSION_MODELS_DIR = Path(os.environ.get("COMFYUI_DIFFUSION_MODELS_DIR", str(BASE_DIR / "models" / "diffusion_models")))
NSFW_UNET_NAME = os.environ.get("H3_NSFW_MODEL", "10Eros_Max_raw_v1.0_ref2va_int8.safetensors")
BRIDGE_DIR = Path(os.environ.get("H3_SCRIPTS_DIR", str(STUDIO_DIR / "scripts")))
PROJECTS_DIR = STUDIO_DIR / "projects"
WORK_DIR = OUTPUT_DIR / "h3_studio_work"
DEFAULT_TAILSCALE_TARGET = os.environ.get("H3_TAILSCALE_TARGET", "")

for d in (INPUT_DIR, OUTPUT_DIR, BRIDGE_DIR, PROJECTS_DIR, WORK_DIR):
    d.mkdir(parents=True, exist_ok=True)

app = Flask(__name__, template_folder=str(STUDIO_DIR / "templates"), static_folder=str(STUDIO_DIR / "static"))

JOB_QUEUE: queue.Queue = queue.Queue()
STATE_LOCK = threading.Lock()
CANCEL_EVENT = threading.Event()
RUNTIME_STATUS = {
    "busy": False,
    "current_task": None,
    "queued": [],
    "last_error": None,
    "logs": [],
}


def log_msg(msg: str) -> None:
    ts = time.strftime("%H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    with STATE_LOCK:
        RUNTIME_STATUS["logs"].append(line)
        RUNTIME_STATUS["logs"] = RUNTIME_STATUS["logs"][-120:]


def project_slug(md_path: str) -> str:
    stem = Path(md_path).stem
    return re.sub(r"[^a-zA-Z0-9_-]+", "_", stem).strip("_") or "project"


def project_json_path(md_path: str) -> Path:
    return PROJECTS_DIR / f"{project_slug(md_path)}.json"


def parse_md_script(md_path: str) -> list[dict]:
    """Parse ```text or ``` prompt blocks and Traditional Chinese translations from a script .md."""
    text = Path(md_path).read_text(encoding="utf-8")
    sections = re.split(r"(?=^##\s*(?:第\s*\d+\s*幕|S\d+\b)|^第\s*\d+\s*幕)", text, flags=re.MULTILINE)
    scenes = []
    idx = 0
    for sec in sections:
        m_code = re.search(r"```(?:text)?\s*\n(.*?)\n```", sec, flags=re.DOTALL)
        if not m_code:
            continue
        idx += 1
        prompt = m_code.group(1).strip()
        m_title = re.match(r"^(?:#+\s*)?([^\n]+)", sec.strip())
        title = m_title.group(1).strip() if m_title else f"第 {idx} 幕"
        need_first = ("需製作首幀" in title) or ("新首幀" in title) or ("Referencing <Picture 1>" in prompt) or (idx == 1)
        m_reason = re.search(r"(?:需製作首幀|新首幀)[（(]([^）)]+)[）)]", title)
        if need_first:
            rec_text = f"建議：上傳／選擇自訂首幀（{m_reason.group(1)}）" if m_reason else "建議：上傳／選擇自訂首幀（新場景／新鏡位或開場）"
        else:
            rec_text = f"建議：沿用第 {idx - 1} 幕無損尾幀（同場景連貫）"

        custom_img = ""
        m_img = re.search(r"\*\*首幀[：:]\*\*\s*([^\s（(]+)", sec)
        if m_img and (INPUT_DIR / m_img.group(1)).exists():
            custom_img = m_img.group(1)

        zh_trans = ""
        m_zh = re.search(r"\*\*繁體中文翻譯[：:]\*\*\s*\n?(.*?)(?:\n---|\Z)", sec, flags=re.DOTALL)
        if m_zh:
            zh_trans = m_zh.group(1).strip()

        scenes.append({
            "idx": idx,
            "title": title,
            "prompt": prompt,
            "zh_translation": zh_trans,
            "recommend_text": rec_text,
            "seed": 500100 + idx,
            "node_mode": "i2v",
            "input_mode": "custom" if need_first else "prev_last",
            "custom_image": custom_img,
            "ref_images": [],
        })

    if not scenes:
        blocks = re.findall(r"```(?:text)?\s*\n(.*?)\n```", text, flags=re.DOTALL)
        for idx, blk in enumerate(blocks, 1):
            scenes.append({
                "idx": idx,
                "title": f"第 {idx} 幕",
                "prompt": blk.strip(),
                "zh_translation": "",
                "recommend_text": "建議：上傳／選擇自訂首幀" if idx == 1 else f"建議：沿用第 {idx - 1} 幕無損尾幀",
                "seed": 500100 + idx,
                "node_mode": "i2v",
                "input_mode": "custom" if idx == 1 else "prev_last",
                "custom_image": "",
                "ref_images": [],
            })
    return scenes


def write_prompts_back_to_md(md_path: str, scenes: list[dict]) -> None:
    """Update ```text or ``` blocks in the .md file while preserving surrounding markdown structure."""
    path = Path(md_path)
    if not path.exists():
        return
    text = path.read_text(encoding="utf-8")
    blocks = list(re.finditer(r"```(?:text)?\s*\n(.*?)\n```", text, flags=re.DOTALL))
    if len(blocks) != len(scenes):
        return
    out = []
    last_end = 0
    for m, sc in zip(blocks, scenes):
        out.append(text[last_end:m.start(1)])
        out.append(sc["prompt"].strip())
        last_end = m.end(1)
    out.append(text[last_end:])
    path.write_text("".join(out), encoding="utf-8")


def load_or_sync_project(md_path: str) -> dict:
    """Load scenes from .md (source of truth for prompts) and merge saved seeds/modes/outputs."""
    md_scenes = parse_md_script(md_path)
    jpath = project_json_path(md_path)
    saved = {}
    if jpath.exists():
        try:
            saved = json.loads(jpath.read_text(encoding="utf-8"))
        except Exception:
            saved = {}

    saved_by_idx = {s["idx"]: s for s in saved.get("scenes", [])}
    merged = []
    for sc in md_scenes:
        old = saved_by_idx.get(sc["idx"])
        if old:
            for k in ("seed", "node_mode", "input_mode", "custom_image", "ref_images", "use_hmpussy", "use_hmpenis", "hmpussy_strength", "vagassist_strength", "hmpenis_strength", "carry_motion", "carry_frames", "nsfw_model", "steps_mode"):
                if k in old and old[k] is not None and (old[k] != "" or k in ("use_hmpussy", "use_hmpenis", "carry_motion")):
                    sc[k] = old[k]
        sc.setdefault("carry_motion", False)
        sc.setdefault("carry_frames", 22)
        sc["hmpussy_strength"] = normalize_lora_strength(sc.get("hmpussy_strength"), 0.35)
        sc["vagassist_strength"] = normalize_lora_strength(sc.get("vagassist_strength"), 0.3)
        sc["hmpenis_strength"] = normalize_lora_strength(sc.get("hmpenis_strength"), 0.35)
        sc["nsfw_model"] = normalize_nsfw_mode(sc.get("nsfw_model"))
        sc["steps_mode"] = normalize_steps_mode(sc.get("steps_mode"))
        merged.append(sc)

    proj = {
        "md_path": md_path,
        "slug": project_slug(md_path),
        "bgm_path": saved.get("bgm_path", ""),
        "merged_video": saved.get("merged_video", ""),
        "final_sub_video": saved.get("final_sub_video", ""),
        "srt_path": saved.get("srt_path", ""),
        "scenes": merged,
    }
    jpath.write_text(json.dumps(proj, ensure_ascii=False, indent=2), encoding="utf-8")
    return proj


def save_project(proj: dict) -> None:
    jpath = project_json_path(proj["md_path"])
    jpath.write_text(json.dumps(proj, ensure_ascii=False, indent=2), encoding="utf-8")


def build_continuation_prompt(prev_scene: dict | None) -> str:
    """Build a default H3 continuation prompt that seamlessly continues the previous frame's last action."""
    subj_block = (
        "<Picture 1> is the starting frame continuing seamlessly from the previous scene's final frame.\n"
        "<Subject 1> retains the exact appearance, hairstyle, expression, and clothing/state from <Picture 1>."
    )
    if prev_scene and prev_scene.get("prompt"):
        m = re.search(r"subject_definitions:\s*\n(.*?)(?=\n(?:summary|retention_analysis|detailed_description):|\Z)", prev_scene["prompt"], flags=re.DOTALL)
        if m and m.group(1).strip():
            subj_block = m.group(1).strip()

    return (
        "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\n\n"
        f"subject_definitions:\n{subj_block}\n\n"
        "summary:\n"
        "[video continuation] Continuing seamlessly from the final frame and ongoing motion of the previous shot, preserving all subjects' appearance, clothing, lighting, and spatial layout while developing the last action smoothly forward.\n\n"
        "retention_analysis:\n"
        "<Picture 1> ([Shot 1] first frame): fully_preserved - the exact posture, expression, clothing, lighting, and environment from the previous scene's final frame are retained at 0.00 seconds.\n\n"
        "detailed_description:\n"
        "[Shot 1] Live-action, cinematic, continuing seamlessly from the exact posture, momentum, and last ongoing action shown in <Picture 1>. From 00:00.000 to 00:10.000, the movement from the final frame of the previous shot carries forward naturally and smoothly without resetting or jumping, keeping the camera perspective, lighting, and subject details consistent throughout.\n\n"
        "overall_soundscape:\n"
        "Natural continuous room tone and subtle physical movement sounds matching the ongoing action.\n\n"
        "non_diegetic_music:\n"
        "None. Pure diegetic ambient sound and natural dialogue only, with no background music."
    )


def _rename_prefixed_files(directory: Path, old_prefix: str, new_prefix: str, suffix_glob: str) -> None:
    if not directory.exists():
        return
    for p in list(directory.glob(f"{old_prefix}{suffix_glob}")):
        new_name = new_prefix + p.name[len(old_prefix):]
        p.rename(directory / new_name)


def shift_scene_files(slug: str, insert_idx: int, old_count: int) -> None:
    """Shift generated video/frame/wav filenames for scenes >= insert_idx up by +1 in reverse order."""
    for old_idx in range(old_count, insert_idx - 1, -1):
        new_idx = old_idx + 1
        for q in ("low", "high"):
            _rename_prefixed_files(OUTPUT_DIR, f"{slug}_s{old_idx:02d}_{q}_", f"{slug}_s{new_idx:02d}_{q}_", "*.mp4")
            _rename_prefixed_files(OUTPUT_DIR, f"{slug}_rawlast_{old_idx:02d}_{q}_", f"{slug}_rawlast_{new_idx:02d}_{q}_", "*.png")
            old_last = INPUT_DIR / prev_last_frame_name(slug, old_idx, q)
            if old_last.exists():
                old_last.rename(INPUT_DIR / prev_last_frame_name(slug, new_idx, q))
        old_wav = WORK_DIR / f"{slug}_s{old_idx:02d}.wav"
        if old_wav.exists():
            old_wav.rename(WORK_DIR / f"{slug}_s{new_idx:02d}.wav")


def _renumber_md_sections(sections: list[str], start_pos: int, start_num: int) -> None:
    cur_num = start_num
    for i in range(start_pos, len(sections)):
        if re.search(r"```(?:text)?\s*\n.*?\n```", sections[i], flags=re.DOTALL):
            sections[i] = re.sub(r"^(##\s*)第\s*\d+\s*幕", rf"\g<1>第 {cur_num} 幕", sections[i], count=1, flags=re.MULTILINE)
            sections[i] = re.sub(r"^(##\s*)S\d+\b", rf"\g<1>S{cur_num}", sections[i], count=1, flags=re.MULTILINE)
            cur_num += 1


def unshift_scene_files(slug: str, del_idx: int, old_count: int, trash_dir: Path | None = None) -> list[dict]:
    """Move deleted scene's files to trash_dir (if given) and shift scenes > del_idx down by -1."""
    moved: list[dict] = []
    if trash_dir is not None:
        import shutil
        if trash_dir.exists():
            shutil.rmtree(trash_dir)
        trash_dir.mkdir(parents=True, exist_ok=True)
        for q in ("low", "high"):
            for directory, pref, pat in [
                (OUTPUT_DIR, f"{slug}_s{del_idx:02d}_{q}_", "*.mp4"),
                (OUTPUT_DIR, f"{slug}_rawlast_{del_idx:02d}_{q}_", "*.png"),
                (INPUT_DIR, prev_last_frame_name(slug, del_idx, q), ""),
            ]:
                targets = [directory / pref] if pat == "" else list(directory.glob(f"{pref}{pat}"))
                for src in targets:
                    if src.exists():
                        dst = trash_dir / src.name
                        src.rename(dst)
                        moved.append({"src": str(src), "dst": str(dst)})
        wav = WORK_DIR / f"{slug}_s{del_idx:02d}.wav"
        if wav.exists():
            dst = trash_dir / wav.name
            wav.rename(dst)
            moved.append({"src": str(wav), "dst": str(dst)})

    for old_idx in range(del_idx + 1, old_count + 1):
        new_idx = old_idx - 1
        for q in ("low", "high"):
            _rename_prefixed_files(OUTPUT_DIR, f"{slug}_s{old_idx:02d}_{q}_", f"{slug}_s{new_idx:02d}_{q}_", "*.mp4")
            _rename_prefixed_files(OUTPUT_DIR, f"{slug}_rawlast_{old_idx:02d}_{q}_", f"{slug}_rawlast_{new_idx:02d}_{q}_", "*.png")
            old_last = INPUT_DIR / prev_last_frame_name(slug, old_idx, q)
            if old_last.exists():
                old_last.rename(INPUT_DIR / prev_last_frame_name(slug, new_idx, q))
        old_wav = WORK_DIR / f"{slug}_s{old_idx:02d}.wav"
        if old_wav.exists():
            old_wav.rename(WORK_DIR / f"{slug}_s{new_idx:02d}.wav")
    return moved


def delete_scene_in_md(md_path: str, del_idx: int) -> None:
    """Remove the `del_idx`-th scene section from .md and renumber subsequent headings."""
    path = Path(md_path)
    text = path.read_text(encoding="utf-8")
    sections = re.split(r"(?=^##\s*(?:第\s*\d+\s*幕|S\d+\b)|^第\s*\d+\s*幕)", text, flags=re.MULTILINE)
    scene_pos = [i for i, sec in enumerate(sections) if re.search(r"```(?:text)?\s*\n.*?\n```", sec, flags=re.DOTALL)]
    if scene_pos and 1 <= del_idx <= len(scene_pos):
        target_pos = scene_pos[del_idx - 1]
        del sections[target_pos]
        _renumber_md_sections(sections, target_pos, del_idx)
        path.write_text("".join(sections), encoding="utf-8")
        return

    blocks = list(re.finditer(r"```(?:text)?\s*\n.*?\n```", text, flags=re.DOTALL))
    if 1 <= del_idx <= len(blocks):
        b = blocks[del_idx - 1]
        path.write_text(text[:b.start()] + text[b.end():], encoding="utf-8")


def _save_undo_snapshot(slug: str, md_path: str, action: str, idx: int, old_count: int, moved_files: list[dict] | None = None) -> None:
    meta_path = WORK_DIR / f"{slug}_undo_meta.json"
    jpath = project_json_path(md_path)
    snap = {
        "action": action,
        "idx": idx,
        "old_count": old_count,
        "md_text": Path(md_path).read_text(encoding="utf-8"),
        "proj_json": jpath.read_text(encoding="utf-8") if jpath.exists() else "",
        "moved_files": moved_files or [],
    }
    meta_path.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")


def insert_scene_in_md(md_path: str, after_idx: int, new_prompt: str) -> int:
    """Insert a new scene block after `after_idx` in the .md file and renumber subsequent headings."""
    path = Path(md_path)
    text = path.read_text(encoding="utf-8")
    insert_idx = max(1, after_idx + 1)
    new_block = (
        f"\n## 第 {insert_idx} 幕（插入延續）\n\n"
        f"```text\n{new_prompt.strip()}\n```\n\n"
        "**繁體中文翻譯：**\n延續上一幕最後一幀的動作自然接續發展。\n"
    )

    sections = re.split(r"(?=^##\s*(?:第\s*\d+\s*幕|S\d+\b)|^第\s*\d+\s*幕)", text, flags=re.MULTILINE)
    scene_pos = [i for i, sec in enumerate(sections) if re.search(r"```(?:text)?\s*\n.*?\n```", sec, flags=re.DOTALL)]

    if scene_pos:
        if after_idx <= 0:
            target_pos = scene_pos[0]
            sections.insert(target_pos, new_block)
            start_renum = target_pos + 1
        elif after_idx <= len(scene_pos):
            target_pos = scene_pos[after_idx - 1]
            sections.insert(target_pos + 1, new_block)
            start_renum = target_pos + 2
        else:
            sections.append(new_block)
            start_renum = len(sections)

        cur_num = insert_idx + 1
        for i in range(start_renum, len(sections)):
            if re.search(r"```(?:text)?\s*\n.*?\n```", sections[i], flags=re.DOTALL):
                sections[i] = re.sub(
                    r"^(##\s*)第\s*\d+\s*幕",
                    rf"\g<1>第 {cur_num} 幕",
                    sections[i],
                    count=1,
                    flags=re.MULTILINE,
                )
                sections[i] = re.sub(
                    r"^(##\s*)S\d+\b",
                    rf"\g<1>S{cur_num}",
                    sections[i],
                    count=1,
                    flags=re.MULTILINE,
                )
                cur_num += 1
        path.write_text("".join(sections), encoding="utf-8")
        return insert_idx

    # Fallback: .md only has bare ``` blocks without ## headings
    blocks = list(re.finditer(r"```(?:text)?\s*\n.*?\n```", text, flags=re.DOTALL))
    if not blocks:
        path.write_text(text.rstrip() + "\n" + new_block, encoding="utf-8")
        return 1
    pos = blocks[0].start() if after_idx <= 0 else blocks[min(after_idx, len(blocks)) - 1].end()
    updated = text[:pos] + "\n" + new_block + text[pos:]
    path.write_text(updated, encoding="utf-8")
    return insert_idx


def find_scene_videos(slug: str, idx: int) -> dict:
    """Find latest low and high videos for a given scene."""
    res = {"low": None, "high": None}
    for q in ("low", "high"):
        prefix = f"{slug}_s{idx:02d}_{q}"
        matches = sorted(OUTPUT_DIR.glob(f"{prefix}_*.mp4"), key=lambda p: p.stat().st_mtime)
        if matches:
            res[q] = matches[-1].name
    return res


def prev_last_frame_name(slug: str, idx: int, quality: str) -> str:
    return f"{slug}_last_{idx:02d}_{quality}.png"


def extract_last_frame(video_path: Path, out_name: str) -> str:
    dest = INPUT_DIR / out_name
    subprocess.run(
        ["ffmpeg", "-y", "-sseof", "-0.08", "-i", str(video_path), "-frames:v", "1", str(dest)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    return out_name


def enhance_single_frame(img_name: str, width: int = 1344, height: int = 768) -> str:
    """Restore sharpness on a single frame via RealESRGAN_x2plus without altering gamma/brightness."""
    src = INPUT_DIR / img_name
    if not src.exists():
        raise FileNotFoundError(f"找不到圖片：{img_name}")
    wf = {
        "1": {"class_type": "LoadImage", "inputs": {"image": img_name}},
        "2": {"class_type": "UpscaleModelLoader", "inputs": {"model_name": "RealESRGAN_x2plus.pth"}},
        "3": {"class_type": "ImageUpscaleWithModel", "inputs": {"upscale_model": ["2", 0], "image": ["1", 0]}},
        "4": {"class_type": "ImageScale", "inputs": {"image": ["3", 0], "upscale_method": "lanczos", "width": width, "height": height, "crop": "disabled"}},
        "5": {"class_type": "SaveImage", "inputs": {"images": ["4", 0], "filename_prefix": "tmp_h3_enhance"}},
    }
    _, png_path = submit_comfy_and_wait(f"單幀修復-{img_name}", wf)
    if png_path and png_path.exists():
        import shutil
        shutil.copy2(png_path, src)
        try:
            png_path.unlink()
        except OSError:
            pass
    return img_name


def resolve_dims(quality: str, aspect: str = "landscape") -> tuple[int, int]:
    w, h = (1344, 768) if quality == "high" else (672, 384)
    return (h, w) if aspect == "portrait" else (w, h)


def has_hmpussy_loras() -> bool:
    return (
        (LORAS_DIR / "hmpussy_v6_epoch30.safetensors").exists()
        and (LORAS_DIR / "vagassist_e40.safetensors").exists()
    )


def get_hmpenis_lora() -> str | None:
    for name in ("PenisV2_minimax-h3_epoch60.safetensors", "HMPenis_v2_e35.safetensors"):
        if (LORAS_DIR / name).exists():
            return name
    return None


NSFW_PROMPT_RE = re.compile(
    r"(?:\b(?:nsfw|nude|naked|nudity|topless|explicit|sexual|intercourse|penetration|"
    r"penetrat(?:e|es|ed|ing)|penis|vagina|vulva|pussy|cock|dick|breasts?|nipples?|"
    r"boobs?|areolas?|erect(?:ion)?|ejaculat(?:e|es|ing|ion)|orgasm|masturbat(?:e|es|ing|ion)|"
    r"blowjob|oral\s+sex|cunnilingus|handjob|doggy\s*style|missionary|climax|"
    r"hmpussy|hmpenis|vagassist|genitals?|fondl(?:e|es|ing)|have\s+sex|making\s+love)\b|"
    r"(?:全裸|赤裸|裸體|露點|乳房|乳頭|乳暈|陰莖|陰道|下體|私處|做愛|性交|口交|自慰|高潮|抽插|插入|射精|情慾|色情|愛撫))",
    re.IGNORECASE,
)


def has_nsfw_model() -> bool:
    return (DIFFUSION_MODELS_DIR / NSFW_UNET_NAME).exists()


def normalize_nsfw_mode(val) -> str:
    v = str(val or "auto").strip().lower()
    return v if v in ("auto", "force", "off") else "auto"


def normalize_steps_mode(val) -> str:
    v = str(val or "global").strip().lower()
    return v if v in ("global", "pika6", "full20") else "global"


def normalize_lora_strength(val, default: float) -> float:
    try:
        v = float(val)
    except (TypeError, ValueError):
        return default
    return round(max(0.0, min(1.5, v)), 2)


def detect_nsfw_scene(scene: dict) -> tuple[bool, str]:
    if scene.get("use_hmpussy") or scene.get("use_hmpenis"):
        return True, "已勾選成人 LoRA"
    hay = f"{scene.get('prompt', '')}\n{scene.get('zh_translation', '')}"
    m = NSFW_PROMPT_RE.search(hay)
    if m:
        return True, f"關鍵字: {m.group(0)}"
    return False, ""


def resolve_use_nsfw(scene: dict, force_nsfw_global: bool = False) -> tuple[bool, bool, str]:
    auto_detected, auto_reason = detect_nsfw_scene(scene)
    if not has_nsfw_model():
        return False, auto_detected, "模型檔尚未安裝"
    if force_nsfw_global:
        return True, auto_detected, "全域強制"
    mode = normalize_nsfw_mode(scene.get("nsfw_model"))
    if mode == "force":
        return True, auto_detected, "單幕強制"
    if mode == "off":
        return False, auto_detected, "單幕停用"
    return auto_detected, auto_detected, (auto_reason or "一般內容")


FPS = 24
BASE_FRAMES = 243
VALID_CARRY_FRAMES = (5, 22, 39, 56)


def snap_up_grid(frames: int) -> int:
    """Align frame count up to MiniMax H3 17k + 5 grid."""
    if frames <= 5:
        return 5
    k = (frames - 5 + 16) // 17
    return 17 * k + 5


def normalize_carry_frames(val) -> int:
    try:
        n = int(val)
    except (TypeError, ValueError):
        return 22
    if n in VALID_CARRY_FRAMES:
        return n
    return min(VALID_CARRY_FRAMES, key=lambda x: abs(x - n))


def prev_carry_clip_name(slug: str, idx: int, quality: str) -> str:
    return f"{slug}_carry_s{idx:02d}_{quality}.mp4"


def extract_carry_clip(prev_mp4: Path, out_name: str, carry_frames: int) -> str:
    """Extract the exact last `carry_frames` frames + matching audio from prev_mp4 for MiniMaxH3AddGuide."""
    dur = get_duration(prev_mp4)
    want_sec = carry_frames / FPS
    start = max(0.0, dur - want_sec)
    dest = INPUT_DIR / out_name
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg", "-y", "-ss", f"{start:.4f}", "-i", str(prev_mp4),
            "-vf", f"fps={FPS}", "-frames:v", str(carry_frames),
            "-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            str(dest),
        ],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    return out_name


def resolve_carry_clip(slug: str, scene: dict, quality: str) -> tuple[str | None, int]:
    """Return (staged_carry_filename, carry_frames) when Motion+Audio Carry is enabled and prev clip exists."""
    idx = scene["idx"]
    if not scene.get("carry_motion") or idx <= 1:
        return None, 0
    vids = find_scene_videos(slug, idx - 1)
    vname = vids.get(quality) or vids.get("high") or vids.get("low")
    if not vname:
        raise FileNotFoundError(f"第 {idx} 幕已開啟 Motion+Audio Carry，但第 {idx - 1} 幕尚未生成影片")
    cframes = normalize_carry_frames(scene.get("carry_frames", 22))
    out_name = prev_carry_clip_name(slug, idx, quality)
    extract_carry_clip(OUTPUT_DIR / vname, out_name, cframes)
    return out_name, cframes


def build_comfy_workflow(
    slug: str,
    scene: dict,
    quality: str,
    first_img: str | None,
    aspect: str = "landscape",
    use_hmpussy: bool = False,
    use_hmpenis: bool = False,
    use_nsfw: bool = False,
    use_pika: bool = True,
    carry_video: str | None = None,
    carry_frames: int = 0,
) -> dict:
    width, height = resolve_dims(quality, aspect)
    prompt_text = scene["prompt"].strip()
    node_mode = scene.get("node_mode", "i2v")
    is_ref = node_mode == "ref2v"

    if carry_video and prompt_text.startswith("For the target video"):
        # Strip I2V first-frame prefix when anchored by Motion+Audio Carry clip
        prompt_text = re.sub(r"^For the target video[^\n]*\n+", "", prompt_text).strip()
    elif node_mode == "i2v" and not carry_video and not prompt_text.startswith("For the target video"):
        prompt_text = (
            "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\n\n"
            + prompt_text
        )

    length = snap_up_grid(BASE_FRAMES + carry_frames) if (carry_video and carry_frames > 0) else BASE_FRAMES
    use_nsfw_model = bool(use_nsfw and has_nsfw_model())
    if use_nsfw_model:
        unet_name = NSFW_UNET_NAME
        lora_name = "pika_h3_flex_ref2va_v1_bf16.safetensors"
    else:
        unet_name = "minimax_h3_ref2va_pruned_int8_convrot.safetensors" if is_ref else "minimax_h3_fl2va_pruned_int8_convrot.safetensors"
        lora_name = "pika_h3_flex_ref2va_v1_bf16.safetensors" if is_ref else "pika_h3_flex_fl2va_v1_bf16.safetensors"
    wf = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": unet_name, "weight_dtype": "default"}},
    }
    if use_pika:
        wf["2"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["1", 0], "lora_name": lora_name, "strength_model": 1.0}}
        model_ref = ["2", 0]
    else:
        model_ref = ["1", 0]
    penis_lora = get_hmpenis_lora()
    hmpenis_strength = normalize_lora_strength(scene.get("hmpenis_strength"), 0.35)
    hmpussy_strength = normalize_lora_strength(scene.get("hmpussy_strength"), 0.35)
    vagassist_strength = normalize_lora_strength(scene.get("vagassist_strength"), 0.3)
    if use_hmpenis and penis_lora and hmpenis_strength > 0:
        wf["20"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": model_ref, "lora_name": penis_lora, "strength_model": hmpenis_strength}}
        model_ref = ["20", 0]
    if use_hmpussy and has_hmpussy_loras():
        if hmpussy_strength > 0:
            wf["21"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": model_ref, "lora_name": "hmpussy_v6_epoch30.safetensors", "strength_model": hmpussy_strength}}
            model_ref = ["21", 0]
        if vagassist_strength > 0:
            wf["22"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": model_ref, "lora_name": "vagassist_e40.safetensors", "strength_model": vagassist_strength}}
            model_ref = ["22", 0]

    wf.update({
        "3": {"class_type": "BlockSparseAttention", "inputs": {"model": model_ref, "selection": "sol-attn", "selection.tau": 1.3, "start_percent": 0.2, "end_percent": 1.0, "dense_blocks": "", "min_tokens": 12288, "extra_tokens": 256, "sink_conditioning": "exact_kv_and_rows", "verbose": False}},
        "4": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen3vl_32b_minimax_h3_int8_convrot.safetensors", "type": "minimax", "device": "default"}},
        "5": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_video_vae_int8_convrot.safetensors"}},
        "6": {"class_type": "VAELoader", "inputs": {"vae_name": "minimax_h3_audio_vae_fp32.safetensors"}},
    })

    if is_ref:
        ref_list = ([first_img] if first_img else []) + [r for r in scene.get("ref_images", []) if r and r != first_img]
        ref_inputs = {
            "clip": ["4", 0], "vae": ["5", 0], "audio_vae": ["6", 0],
            "prompt": prompt_text, "width": width, "height": height, "length": length, "ref_image_size": "match",
        }
        for i, rimg in enumerate(ref_list[:4], start=1):
            nid = str(30 + i)
            wf[nid] = {"class_type": "LoadImage", "inputs": {"image": rimg}}
            ref_inputs[f"ref_images.ref_image_{i}"] = [nid, 0]
        wf["7"] = {"class_type": "MiniMaxH3ReferenceToVideo", "inputs": ref_inputs}
    else:
        i2v_inputs = {
            "clip": ["4", 0], "vae": ["5", 0],
            "prompt": prompt_text, "width": width, "height": height, "length": length,
        }
        if first_img and not carry_video:
            wf["31"] = {"class_type": "LoadImage", "inputs": {"image": first_img}}
            i2v_inputs["first_frame"] = ["31", 0]
        wf["7"] = {
            "class_type": "MiniMaxH3ImageToVideo",
            "inputs": i2v_inputs,
        }

    cond_ref = ["7", 0]
    latent_ref = ["7", 1]
    if carry_video:
        wf["50"] = {
            "class_type": "VHS_LoadVideo",
            "inputs": {
                "video": carry_video,
                "force_rate": FPS,
                "custom_width": width,
                "custom_height": height,
                "frame_load_cap": 0,
                "skip_first_frames": 0,
                "select_every_nth": 1,
            },
        }
        wf["51"] = {
            "class_type": "MiniMaxH3AddGuide",
            "inputs": {
                "positive": cond_ref,
                "vae": ["5", 0],
                "audio_vae": ["6", 0],
                "latent": latent_ref,
                "image": ["50", 0],
                "audio": ["50", 2],
                "frame_idx": 0,
            },
        }
        cond_ref = ["51", 0]

    wf.update({
        "8": {"class_type": "BasicGuider", "inputs": {"model": ["3", 0], "conditioning": cond_ref}},
        "9": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "lcm" if use_pika else "res_multistep"}},
        "10": (
            {"class_type": "ManualSigmas", "inputs": {"sigmas": "1.0, 0.972973, 0.923077, 0.8, 0.571429, 0.333333, 0.0"}}
            if use_pika
            else {"class_type": "BasicScheduler", "inputs": {"model": ["3", 0], "scheduler": "simple", "steps": 20, "denoise": 1.0}}
        ),
        "11": {"class_type": "RandomNoise", "inputs": {"noise_seed": int(scene["seed"])}},
        "12": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["11", 0], "guider": ["8", 0], "sampler": ["9", 0], "sigmas": ["10", 0], "latent_image": latent_ref}},
    })

    final_latent = "12"
    if quality == "high" and use_pika:
        wf["24"] = {"class_type": "ManualSigmas", "inputs": {"sigmas": "0.25, 0.125, 0.0"}}
        wf["25"] = {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["11", 0], "guider": ["8", 0], "sampler": ["9", 0], "sigmas": ["24", 0], "latent_image": ["12", 0]}}
        final_latent = "25"

    prefix = f"{slug}_s{scene['idx']:02d}_{quality}"
    raw_last_prefix = f"{slug}_rawlast_{scene['idx']:02d}_{quality}"
    wf.update({
        "13": {"class_type": "VAEDecode", "inputs": {"samples": [final_latent, 0], "vae": ["5", 0]}},
        "14": {"class_type": "VAEDecodeAudio", "inputs": {"samples": [final_latent, 0], "vae": ["6", 0]}},
        "15": {"class_type": "CreateVideo", "inputs": {"images": ["13", 0], "audio": ["14", 0], "fps": 24}},
        "16": {"class_type": "SaveVideo", "inputs": {"video": ["15", 0], "filename_prefix": prefix, "format": "mp4", "codec": "h264"}},
        "17": {"class_type": "ImageFromBatch", "inputs": {"image": ["13", 0], "batch_index": -1, "length": 1}},
        "18": {"class_type": "SaveImage", "inputs": {"images": ["17", 0], "filename_prefix": raw_last_prefix}},
    })
    return wf


def submit_comfy_and_wait(label: str, wf: dict) -> tuple[Path, Path | None]:
    payload = json.dumps({"prompt": wf}).encode("utf-8")
    req = urllib.request.Request(f"{COMFY_URL}/prompt", data=payload, headers={"Content-Type": "application/json"})
    resp = json.loads(urllib.request.urlopen(req).read().decode("utf-8"))
    pid = resp["prompt_id"]
    log_msg(f"[{label}] 已送出 ComfyUI 任務 (prompt_id={pid[:8]})")
    t0 = time.time()
    while True:
        if CANCEL_EVENT.is_set():
            raise RuntimeError(f"[{label}] 已由使用者取消")
        time.sleep(2)
        hist = json.loads(urllib.request.urlopen(f"{COMFY_URL}/history/{pid}").read().decode("utf-8"))
        if pid in hist:
            status = hist[pid].get("status", {})
            if status.get("status_str") == "error":
                if CANCEL_EVENT.is_set():
                    raise RuntimeError(f"[{label}] 已由使用者取消")
                raise RuntimeError(f"[{label}] ComfyUI 執行失敗: {json.dumps(status)}")
            outputs = hist[pid].get("outputs", {})
            if outputs:
                video_path = None
                png_path = None
                for nid, node_out in outputs.items():
                    for key in ("videos", "gifs", "images"):
                        for item in node_out.get(key) or []:
                            fname = item.get("filename", "")
                            fpath = OUTPUT_DIR / item.get("subfolder", "") / fname
                            if fname.lower().endswith(".mp4"):
                                video_path = fpath
                            elif fname.lower().endswith(".png"):
                                png_path = fpath
                if video_path or (png_path and status.get("completed", True)):
                    out_name = video_path.name if video_path else png_path.name
                    log_msg(f"[{label}] 完成 ({time.time()-t0:.1f}s) -> {out_name}")
                    return video_path, png_path


def resolve_input_image(slug: str, scene: dict, quality: str) -> str:
    idx = scene["idx"]
    if scene.get("input_mode") == "prev_last" and idx > 1:
        cand = prev_last_frame_name(slug, idx - 1, quality)
        if (INPUT_DIR / cand).exists():
            return cand
        # Fallback: extract from previous scene's latest video of same quality (or other quality)
        vids = find_scene_videos(slug, idx - 1)
        vname = vids.get(quality) or vids.get("high") or vids.get("low")
        if vname:
            return extract_last_frame(OUTPUT_DIR / vname, cand)
        raise FileNotFoundError(f"第 {idx} 幕設定沿用第 {idx-1} 幕尾幀，但第 {idx-1} 幕尚未生成影片")
    cimg = scene.get("custom_image", "").strip()
    if not cimg or not (INPUT_DIR / cimg).exists():
        raise FileNotFoundError(f"第 {idx} 幕尚未選擇有效的自訂首幀圖 ({cimg})")
    return cimg


def worker_loop() -> None:
    while True:
        task = JOB_QUEUE.get()
        try:
            with STATE_LOCK:
                RUNTIME_STATUS["busy"] = True
                RUNTIME_STATUS["last_error"] = None
                RUNTIME_STATUS["current_task"] = task["label"]
                if task["label"] in RUNTIME_STATUS["queued"]:
                    RUNTIME_STATUS["queued"].remove(task["label"])

            md_path = task["md_path"]
            proj = load_or_sync_project(md_path)
            slug = proj["slug"]
            quality = task["quality"]
            aspect = task.get("aspect", "landscape")
            scene_idx = task["idx"]
            scene = next(s for s in proj["scenes"] if s["idx"] == scene_idx)
            use_hmpussy = bool(scene.get("use_hmpussy", False))
            use_hmpenis = bool(scene.get("use_hmpenis", False))
            force_nsfw_global = bool(task.get("force_nsfw", False))
            use_pika_global = bool(task.get("use_pika", True))
            sc_steps = normalize_steps_mode(scene.get("steps_mode"))
            if sc_steps == "pika6":
                use_pika = True
            elif sc_steps == "full20":
                use_pika = False
            else:
                use_pika = use_pika_global
            use_nsfw, nsfw_auto, nsfw_reason = resolve_use_nsfw(scene, force_nsfw_global=force_nsfw_global)

            carry_video, carry_frames = resolve_carry_clip(slug, scene, quality)
            node_mode = scene.get("node_mode", "i2v")
            if carry_video and node_mode == "i2v":
                first_img = None
            elif node_mode == "ref2v" and carry_video:
                cimg = scene.get("custom_image", "").strip()
                first_img = cimg if (cimg and (INPUT_DIR / cimg).exists()) else None
            else:
                first_img = resolve_input_image(slug, scene, quality)

            wf = build_comfy_workflow(
                slug, scene, quality, first_img, aspect=aspect,
                use_hmpussy=use_hmpussy, use_hmpenis=use_hmpenis, use_nsfw=use_nsfw, use_pika=use_pika,
                carry_video=carry_video, carry_frames=carry_frames,
            )
            tags = [node_mode.upper()]
            pika_tag = "Pika6" if use_pika else "20步無Pika"
            if use_nsfw:
                tags.append(f"10Eros-Max+{pika_tag}:{nsfw_reason}")
            else:
                tags.append(pika_tag)
                if nsfw_auto and not has_nsfw_model():
                    tags.append("NSFW待下載")
            if carry_video:
                tags.append(f"Carry {carry_frames}f")
            if use_hmpussy and has_hmpussy_loras():
                tags.append(f"HMPussy:{normalize_lora_strength(scene.get('hmpussy_strength'), 0.35)}/{normalize_lora_strength(scene.get('vagassist_strength'), 0.3)}")
            if use_hmpenis and get_hmpenis_lora():
                tags.append(f"HMPenis:{normalize_lora_strength(scene.get('hmpenis_strength'), 0.35)}")
            mode_tag = f" [{'+'.join(tags)}]"
            wf_len = wf.get("7", {}).get("inputs", {}).get("length", BASE_FRAMES)
            if node_mode == "ref2v":
                refs_used = ([first_img] if first_img else []) + [r for r in scene.get("ref_images", []) if r and r != first_img]
                refs_used = refs_used[:4]
                src_desc = f"len={wf_len} | refs={refs_used}" + (f" | carry={carry_video}" if carry_video else " | carry=OFF")
            else:
                src_desc = f"len={wf_len} | " + (f"carry={carry_video}" if (carry_video and not first_img) else f"first_frame={first_img}" + (f" | carry={carry_video}" if carry_video else ""))
            log_msg(f"第 {scene_idx} 幕 ({quality}/{aspect}{mode_tag}) {src_desc}")
            out_video, raw_png = submit_comfy_and_wait(f"第{scene_idx}幕-{quality}", wf)

            last_png = prev_last_frame_name(slug, scene_idx, quality)
            if raw_png and raw_png.exists():
                import shutil
                shutil.copy2(raw_png, INPUT_DIR / last_png)
                log_msg(f"已從 VAEDecode 直接存成無損尾幀 -> {last_png}")
            else:
                extract_last_frame(out_video, last_png)
                log_msg(f"已擷取第 {scene_idx} 幕尾幀 -> {last_png}")
            w, h = resolve_dims(quality, aspect)
            enhance_single_frame(last_png, w, h)
            log_msg(f"已完成尾幀 RealESRGAN 修復 -> {last_png}")
        except Exception as exc:
            log_msg(f"錯誤：{exc}")
            with STATE_LOCK:
                RUNTIME_STATUS["last_error"] = str(exc)
        finally:
            with STATE_LOCK:
                RUNTIME_STATUS["busy"] = False
                RUNTIME_STATUS["current_task"] = None
            JOB_QUEUE.task_done()


threading.Thread(target=worker_loop, daemon=True).start()


def fmt_srt(sec: float) -> str:
    ms = int(round(max(0.0, sec) * 1000))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def get_duration(vpath: Path) -> float:
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(vpath)]
    ).decode().strip()
    return float(out)


def clean_zh_text(txt: str, cc: OpenCC) -> str:
    return cc.convert(txt.strip())


def _norm_zh(txt: str) -> str:
    return re.sub(r"[\s\W_]+", "", txt or "")


def align_asr_with_script(seg_items: list[tuple[float, float, str]], script_lines: list[str]) -> list[tuple[float, float, str]]:
    """Correct Whisper ASR homophones/typos using matching <d>[Chinese]</d> lines from the scene script."""
    if not seg_items or not script_lines:
        return seg_items

    if len(seg_items) == len(script_lines):
        out = []
        for (s_t, e_t, txt), scr in zip(seg_items, script_lines):
            ratio = difflib.SequenceMatcher(None, _norm_zh(txt), _norm_zh(scr)).ratio()
            out.append((s_t, e_t, scr if ratio >= 0.45 else txt))
        return out

    if len(script_lines) == 1:
        scr = script_lines[0]
        joined = "".join(t for _, _, t in seg_items)
        if difflib.SequenceMatcher(None, _norm_zh(joined), _norm_zh(scr)).ratio() >= 0.45:
            return [(seg_items[0][0], seg_items[-1][1], scr)]

    if len(seg_items) == 1 and len(script_lines) > 1:
        s_t, e_t, txt = seg_items[0]
        joined_scr = "".join(script_lines)
        if difflib.SequenceMatcher(None, _norm_zh(txt), _norm_zh(joined_scr)).ratio() >= 0.45:
            total_len = max(1, sum(len(_norm_zh(x)) or 1 for x in script_lines))
            cur = s_t
            out = []
            for idx, scr in enumerate(script_lines):
                w = (len(_norm_zh(scr)) or 1) / total_len
                nxt = e_t if idx == len(script_lines) - 1 else min(e_t, cur + (e_t - s_t) * w)
                out.append((cur, nxt, scr))
                cur = nxt
            return out

    # General monotonic best-match per ASR segment
    out = []
    min_j = 0
    for s_t, e_t, txt in seg_items:
        best_j, best_r = -1, 0.0
        nt = _norm_zh(txt)
        for j in range(min_j, len(script_lines)):
            r = difflib.SequenceMatcher(None, nt, _norm_zh(script_lines[j])).ratio()
            if r > best_r:
                best_r, best_j = r, j
        if best_j >= 0 and best_r >= 0.5:
            out.append((s_t, e_t, script_lines[best_j]))
            min_j = best_j + 1
        else:
            out.append((s_t, e_t, txt))
    return out


@app.route("/")
def index():
    return render_template(
        "index.html",
        scripts_dir=str(BRIDGE_DIR),
        default_tailscale_target=DEFAULT_TAILSCALE_TARGET,
        has_hmpussy=has_hmpussy_loras(),
        has_hmpenis=bool(get_hmpenis_lora()),
        has_nsfw_model=has_nsfw_model(),
        nsfw_model_name=NSFW_UNET_NAME,
    )


@app.route("/files/input/<path:filename>")
def serve_input(filename):
    return send_from_directory(str(INPUT_DIR), filename)


@app.route("/files/output/<path:filename>")
def serve_output(filename):
    return send_from_directory(str(OUTPUT_DIR), filename)


@app.route("/api/scripts", methods=["GET"])
def api_list_scripts():
    files = []
    for folder in (BRIDGE_DIR, OUTPUT_DIR):
        if folder.exists():
            for p in folder.glob("*.md"):
                files.append({"path": str(p), "name": p.name, "dir": folder.name, "mtime": p.stat().st_mtime})
    files.sort(key=lambda x: x["mtime"], reverse=True)
    inputs = sorted([p.name for p in INPUT_DIR.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")])
    audios = sorted([p.name for p in INPUT_DIR.iterdir() if p.suffix.lower() in (".mp3", ".wav", ".m4a", ".flac")])
    return jsonify({"scripts": files, "input_images": inputs, "input_audios": audios})


@app.route("/api/project/load", methods=["POST"])
def api_load_project():
    data = request.json or {}
    md_path = data.get("md_path", "")
    if not md_path or not Path(md_path).exists():
        return jsonify({"error": "找不到指定的 .md 腳本檔案"}), 404
    proj = load_or_sync_project(md_path)
    if not proj["scenes"]:
        return jsonify({
            "error": "腳本解析結果為 0 幕！請確認每幕標題為「## 第 N 幕」或「## SN」，且英文提示詞有包在 ```text ... ``` 或 ``` ... ``` 程式碼區塊內。"
        }), 400
    return jsonify(enrich_project(proj))


@app.route("/api/project/save", methods=["POST"])
def api_save_project():
    data = request.json or {}
    md_path = data.get("md_path", "")
    if not md_path:
        return jsonify({"error": "缺少 md_path"}), 400
    proj = load_or_sync_project(md_path)
    incoming_by_idx = {s["idx"]: s for s in data.get("scenes", [])}
    for sc in proj["scenes"]:
        inc = incoming_by_idx.get(sc["idx"])
        if inc:
            for k in ("prompt", "seed", "node_mode", "input_mode", "custom_image", "ref_images", "use_hmpussy", "use_hmpenis", "hmpussy_strength", "vagassist_strength", "hmpenis_strength", "carry_motion", "carry_frames", "nsfw_model", "steps_mode"):
                if k in inc:
                    if k == "nsfw_model":
                        sc[k] = normalize_nsfw_mode(inc[k])
                    elif k == "steps_mode":
                        sc[k] = normalize_steps_mode(inc[k])
                    elif k == "hmpussy_strength":
                        sc[k] = normalize_lora_strength(inc[k], 0.35)
                    elif k == "vagassist_strength":
                        sc[k] = normalize_lora_strength(inc[k], 0.3)
                    elif k == "hmpenis_strength":
                        sc[k] = normalize_lora_strength(inc[k], 0.35)
                    else:
                        sc[k] = inc[k]
    if "bgm_path" in data:
        proj["bgm_path"] = data["bgm_path"]
    save_project(proj)
    write_prompts_back_to_md(md_path, proj["scenes"])
    return jsonify(enrich_project(proj))


@app.route("/api/scene/insert", methods=["POST"])
def api_insert_scene():
    with STATE_LOCK:
        if RUNTIME_STATUS["busy"] or RUNTIME_STATUS["queued"]:
            return jsonify({"error": "目前有生成任務執行中，請先等待完成或取消後再插入幕次"}), 409
    data = request.json or {}
    md_path = data.get("md_path", "")
    after_idx = int(data.get("after_idx", 1))
    if not md_path or not Path(md_path).exists():
        return jsonify({"error": "找不到指定的 .md 腳本檔案"}), 404

    proj = load_or_sync_project(md_path)
    old_count = len(proj["scenes"])
    insert_idx = max(1, min(after_idx + 1, old_count + 1))
    prev_scene = next((s for s in proj["scenes"] if s["idx"] == insert_idx - 1), None)
    new_prompt = build_continuation_prompt(prev_scene)

    _save_undo_snapshot(proj["slug"], md_path, "insert", insert_idx, old_count)
    shift_scene_files(proj["slug"], insert_idx, old_count)
    insert_scene_in_md(md_path, insert_idx - 1, new_prompt)

    shifted_scenes = []
    for sc in proj["scenes"]:
        if sc["idx"] >= insert_idx:
            sc["idx"] += 1
        shifted_scenes.append(sc)
    new_scene_meta = {
        "idx": insert_idx,
        "title": f"第 {insert_idx} 幕（插入延續）",
        "prompt": new_prompt,
        "zh_translation": "延續上一幕最後一幀的動作自然接續發展。",
        "recommend_text": "建議：上傳／選擇自訂首幀（開場）" if insert_idx == 1 else f"建議：沿用第 {insert_idx - 1} 幕無損尾幀（延續上一幀動作）",
        "seed": 500100 + insert_idx,
        "node_mode": "i2v",
        "input_mode": "custom" if insert_idx == 1 else "prev_last",
        "custom_image": "",
        "ref_images": [],
        "use_hmpussy": bool(prev_scene.get("use_hmpussy", False)) if prev_scene else False,
        "use_hmpenis": bool(prev_scene.get("use_hmpenis", False)) if prev_scene else False,
        "hmpussy_strength": normalize_lora_strength(prev_scene.get("hmpussy_strength"), 0.35) if prev_scene else 0.35,
        "vagassist_strength": normalize_lora_strength(prev_scene.get("vagassist_strength"), 0.3) if prev_scene else 0.3,
        "hmpenis_strength": normalize_lora_strength(prev_scene.get("hmpenis_strength"), 0.35) if prev_scene else 0.35,
        "nsfw_model": normalize_nsfw_mode(prev_scene.get("nsfw_model")) if prev_scene else "auto",
        "steps_mode": normalize_steps_mode(prev_scene.get("steps_mode")) if prev_scene else "global",
        "carry_motion": False,
        "carry_frames": 22,
    }
    shifted_scenes.append(new_scene_meta)
    shifted_scenes.sort(key=lambda s: s["idx"])
    proj["scenes"] = shifted_scenes
    save_project(proj)

    updated = load_or_sync_project(md_path)
    log_msg(f"已於第 {insert_idx - 1} 幕後插入新幕次（第 {insert_idx} 幕），其餘幕次與檔案已自動順移")
    return jsonify(enrich_project(updated))


@app.route("/api/scene/delete", methods=["POST"])
def api_delete_scene():
    with STATE_LOCK:
        if RUNTIME_STATUS["busy"] or RUNTIME_STATUS["queued"]:
            return jsonify({"error": "目前有生成任務執行中，請先等待完成或取消後再刪除幕次"}), 409
    data = request.json or {}
    md_path = data.get("md_path", "")
    del_idx = int(data.get("idx", 0))
    if not md_path or not Path(md_path).exists():
        return jsonify({"error": "找不到指定的 .md 腳本檔案"}), 404

    proj = load_or_sync_project(md_path)
    old_count = len(proj["scenes"])
    if old_count <= 1:
        return jsonify({"error": "至少需保留 1 幕，無法刪除最後一幕"}), 400
    if not (1 <= del_idx <= old_count):
        return jsonify({"error": f"幕次編號超出範圍：{del_idx}"}), 400

    slug = proj["slug"]
    _save_undo_snapshot(slug, md_path, "delete", del_idx, old_count)
    moved = unshift_scene_files(slug, del_idx, old_count, WORK_DIR / f"{slug}_undo_files")
    # Update snapshot with moved file paths so undo restores deleted media too
    meta_path = WORK_DIR / f"{slug}_undo_meta.json"
    snap = json.loads(meta_path.read_text(encoding="utf-8"))
    snap["moved_files"] = moved
    meta_path.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")

    delete_scene_in_md(md_path, del_idx)
    remaining = []
    for sc in proj["scenes"]:
        if sc["idx"] == del_idx:
            continue
        if sc["idx"] > del_idx:
            sc["idx"] -= 1
        remaining.append(sc)
    proj["scenes"] = remaining
    save_project(proj)

    updated = load_or_sync_project(md_path)
    log_msg(f"已刪除第 {del_idx} 幕，後續幕次與檔案已自動遞補（可按「↩️ 復原幕次」還原）")
    return jsonify(enrich_project(updated))


@app.route("/api/scene/undo", methods=["POST"])
def api_undo_scene():
    with STATE_LOCK:
        if RUNTIME_STATUS["busy"] or RUNTIME_STATUS["queued"]:
            return jsonify({"error": "目前有生成任務執行中，請先等待完成或取消後再復原"}), 409
    data = request.json or {}
    md_path = data.get("md_path", "")
    if not md_path or not Path(md_path).exists():
        return jsonify({"error": "找不到指定的 .md 腳本檔案"}), 404

    slug = project_slug(md_path)
    meta_path = WORK_DIR / f"{slug}_undo_meta.json"
    if not meta_path.exists():
        return jsonify({"error": "沒有可復原的插入或刪除紀錄"}), 400

    snap = json.loads(meta_path.read_text(encoding="utf-8"))
    action = snap["action"]
    idx = int(snap["idx"])
    cur_proj = load_or_sync_project(md_path)
    cur_count = len(cur_proj["scenes"])

    if action == "insert":
        # Reverse the insert: move any newly generated files at `idx` to trash and shift > idx down -1
        unshift_scene_files(slug, idx, cur_count, WORK_DIR / f"{slug}_undo_files")
    elif action == "delete":
        # Reverse the delete: shift >= idx up +1 and restore deleted files from trash
        shift_scene_files(slug, idx, cur_count)
        for item in snap.get("moved_files", []):
            dst = Path(item["dst"])
            src = Path(item["src"])
            if dst.exists():
                src.parent.mkdir(parents=True, exist_ok=True)
                dst.rename(src)

    Path(md_path).write_text(snap["md_text"], encoding="utf-8")
    if snap.get("proj_json"):
        project_json_path(md_path).write_text(snap["proj_json"], encoding="utf-8")
    try:
        meta_path.unlink()
    except OSError:
        pass

    updated = load_or_sync_project(md_path)
    log_msg(f"已復原上一次{'插入' if action == 'insert' else '刪除'}幕次操作（第 {idx} 幕）")
    return jsonify(enrich_project(updated))


def enrich_project(proj: dict) -> dict:
    slug = proj["slug"]
    script_dialogues = []
    cur_sec = 0
    for sc in proj["scenes"]:
        idx = sc["idx"]
        vids = find_scene_videos(slug, idx)
        sc["videos"] = vids
        # Preview which input image will be used for low / high
        previews = {}
        for q in ("low", "high"):
            if sc.get("input_mode") == "prev_last" and idx > 1:
                cand = prev_last_frame_name(slug, idx - 1, q)
                previews[q] = cand if (INPUT_DIR / cand).exists() else None
            else:
                cimg = sc.get("custom_image", "")
                previews[q] = cimg if cimg and (INPUT_DIR / cimg).exists() else None
        sc["input_previews"] = previews

        d_lines = [d.strip() for d in re.findall(r"<d>\[Chinese\]\s*(.*?)</d>", sc.get("prompt", "")) if d.strip()]
        script_dialogues.append({
            "idx": idx,
            "time_range": f"{cur_sec // 60:02d}:{cur_sec % 60:02d} ~ {(cur_sec + 10) // 60:02d}:{(cur_sec + 10) % 60:02d}",
            "dialogues": d_lines,
        })
        cur_sec += 10

    proj["script_dialogues"] = script_dialogues
    srt_file = OUTPUT_DIR / f"{slug}.srt"
    proj["srt_text"] = srt_file.read_text(encoding="utf-8") if srt_file.exists() else ""
    proj["can_undo"] = (WORK_DIR / f"{slug}_undo_meta.json").exists()
    return proj


@app.route("/api/upload/image", methods=["POST"])
def api_upload_image():
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"error": "未收到檔案"}), 400
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", f.filename)
    dest = INPUT_DIR / safe
    f.save(str(dest))
    return jsonify({"filename": safe})


@app.route("/api/image/enhance", methods=["POST"])
def api_enhance_image():
    data = request.json or {}
    filename = data.get("filename", "").strip()
    quality = data.get("quality", "high")
    aspect = data.get("aspect", "landscape")
    w, h = resolve_dims(quality, aspect)
    if not filename:
        return jsonify({"error": "沒有可修復的圖片"}), 400
    try:
        enhance_single_frame(filename, w, h)
        log_msg(f"已手動修復提亮圖片 -> {filename}")
        return jsonify({"ok": True, "filename": filename})
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


@app.route("/api/scene/run", methods=["POST"])
def api_run_scenes():
    data = request.json or {}
    md_path = data.get("md_path", "")
    from_idx = int(data.get("from_idx", 1))
    to_idx = int(data.get("to_idx", from_idx))
    quality = data.get("quality", "low")
    aspect = data.get("aspect", "landscape")
    force_nsfw = bool(data.get("force_nsfw", False))
    use_pika = bool(data.get("use_pika", True))
    if quality not in ("low", "high"):
        return jsonify({"error": "quality 必須為 low 或 high"}), 400
    if aspect not in ("landscape", "portrait"):
        return jsonify({"error": "aspect 必須為 landscape 或 portrait"}), 400

    proj = load_or_sync_project(md_path)
    allow_ref_prev_last = bool(data.get("allow_ref_prev_last", False))
    target_scenes = [sc for sc in proj["scenes"] if from_idx <= sc["idx"] <= to_idx]
    if not allow_ref_prev_last:
        bad = [
            f"第 {sc['idx']} 幕"
            for sc in target_scenes
            if sc.get("node_mode") == "ref2v"
            and sc["idx"] > 1
            and sc.get("input_mode") == "prev_last"
            and not sc.get("carry_motion")
        ]
        if bad:
            return jsonify({
                "error": f"{', '.join(bad)} 目前設定為 Ref2V + prev_last 且未開啟 Motion+Audio Carry（容易誤塞尾幀並劣化畫質）。請先改為 input_mode='custom' 並開啟 carry_motion=true，或明確傳入 allow_ref_prev_last=true。"
            }), 400
    CANCEL_EVENT.clear()
    queued_labels = []
    for sc in target_scenes:
        label = f"第{sc['idx']}幕 ({quality}/{aspect}{' [NSFW強制]' if force_nsfw else ''}{'' if use_pika else ' [20步無Pika]'})"
        with STATE_LOCK:
            RUNTIME_STATUS["queued"].append(label)
        JOB_QUEUE.put({"md_path": md_path, "idx": sc["idx"], "quality": quality, "aspect": aspect, "force_nsfw": force_nsfw, "use_pika": use_pika, "label": label})
        queued_labels.append(label)
    return jsonify({"queued": queued_labels})


@app.route("/api/scene/cancel", methods=["POST"])
def api_cancel_scenes():
    CANCEL_EVENT.set()
    # Drain pending jobs from our queue
    while not JOB_QUEUE.empty():
        try:
            JOB_QUEUE.get_nowait()
            JOB_QUEUE.task_done()
        except queue.Empty:
            break
    with STATE_LOCK:
        RUNTIME_STATUS["queued"].clear()
    # Interrupt ComfyUI running job and clear ComfyUI pending queue
    for endpoint, body in [("/interrupt", {}), ("/queue", {"clear": True})]:
        try:
            req = urllib.request.Request(
                f"{COMFY_URL}{endpoint}",
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            urllib.request.urlopen(req, timeout=3).read()
        except Exception:
            pass
    log_msg("已停止並清除排隊任務")
    return jsonify({"ok": True})


@app.route("/api/status", methods=["GET"])
def api_status():
    md_path = request.args.get("md_path", "")
    with STATE_LOCK:
        st = {
            "busy": RUNTIME_STATUS["busy"],
            "current_task": RUNTIME_STATUS["current_task"],
            "queued": list(RUNTIME_STATUS["queued"]),
            "last_error": RUNTIME_STATUS["last_error"],
            "logs": list(RUNTIME_STATUS["logs"][-40:]),
        }
    if md_path and Path(md_path).exists():
        st["project"] = enrich_project(load_or_sync_project(md_path))
    return jsonify(st)


@app.route("/api/postprocess/merge", methods=["POST"])
def api_merge():
    data = request.json or {}
    md_path = data.get("md_path", "")
    prefer = data.get("prefer", "high")  # high or low
    proj = load_or_sync_project(md_path)
    slug = proj["slug"]

    clips = []
    for sc in proj["scenes"]:
        vids = find_scene_videos(slug, sc["idx"])
        chosen = vids["high"] or vids["low"] if prefer == "high" else vids["low"] or vids["high"]
        if not chosen:
            return jsonify({"error": f"第 {sc['idx']} 幕尚未生成任何影片"}), 400
        trim_head = normalize_carry_frames(sc.get("carry_frames", 22)) if (sc.get("carry_motion") and sc["idx"] > 1) else 0
        clips.append((OUTPUT_DIR / chosen, trim_head))

    merged_name = f"{slug}_merged_{prefer}.mp4"
    merged_path = OUTPUT_DIR / merged_name

    if any(t > 0 for _, t in clips):
        # Trim carried overlap frames cleanly on each carried segment before concatenating
        inputs = []
        filter_parts = []
        concat_refs = []
        for i, (cp, trim_head) in enumerate(clips):
            ss = trim_head / FPS if trim_head > 0 else 0.0
            inputs += ["-ss", f"{ss:.4f}", "-i", str(cp)]
            filter_parts.append(f"[{i}:v]setpts=PTS-STARTPTS[v{i}]")
            filter_parts.append(f"[{i}:a]asetpts=PTS-STARTPTS[a{i}]")
            concat_refs.append(f"[v{i}][a{i}]")
        filter_complex = ";".join(filter_parts) + f";{''.join(concat_refs)}concat=n={len(clips)}:v=1:a=1[vout][aout]"
        subprocess.run(
            [
                "ffmpeg", "-y", *inputs,
                "-filter_complex", filter_complex,
                "-map", "[vout]", "-map", "[aout]",
                "-c:v", "libx264", "-crf", "18", "-preset", "fast",
                "-c:a", "aac", "-b:a", "192k", "-ar", "32000", str(merged_path),
            ],
            check=True,
        )
    else:
        concat_txt = WORK_DIR / f"{slug}_concat.txt"
        concat_txt.write_text("\n".join(f"file '{c}'" for c, _ in clips) + "\n", encoding="utf-8")
        subprocess.run(
            [
                "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
                "-c:v", "libx264", "-crf", "18", "-preset", "fast",
                "-c:a", "aac", "-b:a", "192k", "-ar", "32000", str(merged_path),
            ],
            check=True,
        )
    proj["merged_video"] = merged_name
    save_project(proj)
    trimmed_note = f"（已自動裁切 {sum(1 for _, t in clips if t > 0)} 幕 Carry 重疊幀）" if any(t > 0 for _, t in clips) else ""
    log_msg(f"已完成合併 ({len(clips)} 幕){trimmed_note} -> {merged_name}")
    return jsonify({"merged_video": merged_name, "clip_count": len(clips)})


@app.route("/api/postprocess/asr", methods=["POST"])
def api_asr():
    data = request.json or {}
    md_path = data.get("md_path", "")
    prefer = data.get("prefer", "high")
    proj = load_or_sync_project(md_path)
    slug = proj["slug"]

    model = WhisperModel("small", device="cpu", compute_type="int8")
    cc = OpenCC("s2twp")
    hallucinations = ("點贊", "訂閱", "鈴鐺", "詞曲", "李宗盛", "字幕製作", "Zither", "Amara", "Ming")

    lines = []
    sidx = 1
    cur_t = 0.0
    for sc in proj["scenes"]:
        vids = find_scene_videos(slug, sc["idx"])
        chosen = vids["high"] or vids["low"] if prefer == "high" else vids["low"] or vids["high"]
        if not chosen:
            continue
        vp = OUTPUT_DIR / chosen
        trim_head = normalize_carry_frames(sc.get("carry_frames", 22)) if (sc.get("carry_motion") and sc["idx"] > 1) else 0
        ss = trim_head / FPS if trim_head > 0 else 0.0
        dur = max(0.0, get_duration(vp) - ss)
        wav = WORK_DIR / f"{slug}_s{sc['idx']:02d}.wav"
        wav_cmd = ["ffmpeg", "-y"]
        if ss > 0:
            wav_cmd += ["-ss", f"{ss:.4f}"]
        wav_cmd += ["-i", str(vp), "-vn", "-ac", "1", "-ar", "16000", str(wav)]
        subprocess.run(wav_cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        with wave.open(str(wav), "rb") as wvf:
            audio_np = np.frombuffer(wvf.readframes(wvf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0

        script_lines = [d.strip() for d in re.findall(r"<d>\[Chinese\]\s*(.*?)</d>", sc["prompt"]) if d.strip()]
        segments, _ = model.transcribe(
            audio_np, language="zh", vad_filter=True,
            vad_parameters=dict(threshold=0.25, min_silence_duration_ms=250),
            condition_on_previous_text=False, no_speech_threshold=0.6, log_prob_threshold=-1.0,
            initial_prompt="繁體中文對話",
        )
        seg_items = []
        for seg in segments:
            if getattr(seg, "no_speech_prob", 0.0) > 0.7:
                continue
            txt = clean_zh_text(seg.text, cc)
            if not txt or len(txt) > 80 or not re.sub(r"[\W_]+", "", txt) or any(h in txt for h in hallucinations):
                continue
            s_t = max(0.0, min(float(seg.start), dur - 0.2))
            e_t = max(0.0, min(float(seg.end), dur - 0.05))
            if e_t > s_t + 0.15:
                seg_items.append((s_t, e_t, txt))

        if seg_items and script_lines:
            seg_items = align_asr_with_script(seg_items, script_lines)
        elif not seg_items and script_lines:
            span = max(1.0, (dur - 1.0) / len(script_lines))
            for li, ltxt in enumerate(script_lines):
                s_t = 0.5 + li * span
                e_t = min(dur - 0.2, s_t + span - 0.1)
                if e_t > s_t + 0.1:
                    seg_items.append((s_t, e_t, ltxt))

        for s_t, e_t, txt in seg_items:
            lines.append(f"{sidx}\n{fmt_srt(cur_t + s_t)} --> {fmt_srt(cur_t + e_t)}\n{txt}\n")
            sidx += 1
        cur_t += dur

    srt_text = "\n".join(lines)
    srt_path = OUTPUT_DIR / f"{slug}.srt"
    srt_path.write_text(srt_text, encoding="utf-8")
    proj["srt_path"] = srt_path.name
    save_project(proj)
    log_msg(f"語音辨識完成 -> {srt_path.name} ({sidx-1} 條字幕)")
    return jsonify({"srt_text": srt_text, "srt_name": srt_path.name})


@app.route("/api/postprocess/save_srt", methods=["POST"])
def api_save_srt():
    data = request.json or {}
    md_path = data.get("md_path", "")
    srt_text = data.get("srt_text", "")
    proj = load_or_sync_project(md_path)
    slug = proj["slug"]
    srt_path = OUTPUT_DIR / f"{slug}.srt"
    srt_path.write_text(srt_text, encoding="utf-8")
    proj["srt_path"] = srt_path.name
    save_project(proj)
    log_msg(f"已儲存修改後的字幕 -> {srt_path.name}")
    return jsonify({"ok": True, "srt_name": srt_path.name})


@app.route("/api/postprocess/burn", methods=["POST"])
def api_burn():
    data = request.json or {}
    md_path = data.get("md_path", "")
    srt_text = data.get("srt_text", "")
    bgm_name = data.get("bgm_name", "").strip()
    proj = load_or_sync_project(md_path)
    slug = proj["slug"]

    merged_name = proj.get("merged_video")
    if not merged_name or not (OUTPUT_DIR / merged_name).exists():
        return jsonify({"error": "請先執行「合併段落」再壓制字幕"}), 400

    srt_path = OUTPUT_DIR / f"{slug}.srt"
    srt_path.write_text(srt_text, encoding="utf-8")
    final_name = f"{slug}_final_sub.mp4"
    final_path = OUTPUT_DIR / final_name

    vf = f"subtitles={srt_path}:force_style='FontName=Noto Sans CJK HK,FontSize=20,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=2,MarginV=24'"
    if bgm_name and (INPUT_DIR / bgm_name).exists():
        subprocess.run(
            [
                "ffmpeg", "-y", "-i", str(OUTPUT_DIR / merged_name), "-stream_loop", "-1", "-i", str(INPUT_DIR / bgm_name),
                "-filter_complex", "[1:a]volume=0.18[bgm];[0:a][bgm]amix=inputs=2:duration=first:dropout_transition=2[aout]",
                "-map", "0:v", "-map", "[aout]", "-vf", vf,
                "-c:v", "libx264", "-crf", "20", "-maxrate", "8M", "-bufsize", "16M", "-preset", "medium",
                "-c:a", "aac", "-b:a", "192k", str(final_path),
            ],
            check=True,
        )
    else:
        subprocess.run(
            [
                "ffmpeg", "-y", "-i", str(OUTPUT_DIR / merged_name), "-vf", vf,
                "-c:v", "libx264", "-crf", "20", "-maxrate", "8M", "-bufsize", "16M", "-preset", "medium",
                "-c:a", "copy", str(final_path),
            ],
            check=True,
        )
    proj["final_sub_video"] = final_name
    proj["srt_path"] = srt_path.name
    save_project(proj)
    log_msg(f"字幕壓制完成 -> {final_name}")
    return jsonify({"final_sub_video": final_name})


@app.route("/api/share/tailscale", methods=["POST"])
def api_tailscale():
    data = request.json or {}
    filename = data.get("filename", "")
    target = (data.get("target") or DEFAULT_TAILSCALE_TARGET).strip()
    if not target:
        return jsonify({"error": "請輸入 Tailscale 目標裝置名稱"}), 400
    fpath = OUTPUT_DIR / filename
    if not filename or not fpath.exists():
        return jsonify({"error": f"找不到影片檔案：{filename}"}), 404
    subprocess.run(["tailscale", "file", "cp", str(fpath), f"{target}:"], check=True)
    log_msg(f"已透過 Tailscale 傳送 {filename} 至 {target}")
    return jsonify({"ok": True, "filename": filename, "target": target})


if __name__ == "__main__":
    host = os.environ.get("H3_STUDIO_HOST", "127.0.0.1")
    port = int(os.environ.get("H3_STUDIO_PORT", "7860"))
    app.run(host=host, port=port, debug=False, threaded=True)

