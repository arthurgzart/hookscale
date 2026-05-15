"""
Gerador de Videos - Neuro Sense
=================================
Pipeline single-pass por combinacao HOOK x BODY x CTA.
  - Sem arquivos intermediarios .ts (elimina colisao de stems)
  - fps/resolucao unificados no mesmo grafo (sem judder nas transicoes)
  - Suporte a GPU: NVENC / QSV / AMF com fallback automatico para CPU

Uso:
  python gerar_videos.py                        # auto-detect GPU, 4 workers
  python gerar_videos.py --encoder nvenc        # forcas NVIDIA
  python gerar_videos.py --workers 6 --limit 5 # teste rapido
"""

import subprocess, sys, json, os, threading
from itertools import product
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

BASE = Path(__file__).parent.resolve()


# ── resolucao de paths e args via CLI ────────────────────────────────────────
def _resolve_paths():
    import argparse
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--hook");   ap.add_argument("--body");  ap.add_argument("--cta")
    ap.add_argument("--output")
    ap.add_argument("--preset",  default="fast")
    ap.add_argument("--encoder", default="auto",
                    choices=["auto", "nvenc", "qsv", "amf", "libx264"])
    ap.add_argument("--workers", type=int,   default=4)
    ap.add_argument("--limit",   type=int,   default=0)
    ap.add_argument("--width",   type=int,   default=1080)
    ap.add_argument("--height",  type=int,   default=1920)
    ap.add_argument("--fps",     type=float, default=30.0)
    known, _ = ap.parse_known_args()

    VIDEO_EXT = {".mp4", ".mov", ".avi", ".mkv", ".webm"}
    def videos(folder, fallback_glob):
        if folder:
            p = Path(folder)
            return sorted([f for f in p.iterdir() if f.suffix.lower() in VIDEO_EXT])
        return [BASE / g for g in fallback_glob]

    hooks  = videos(known.hook, [f"HOOK/H{i}.mp4" for i in range(2, 7)])
    bodies = videos(known.body, [f"BODY/B{i}.mp4" for i in range(2, 7)])
    ctas   = videos(known.cta,  [f"CTA/C{i}.mp4"  for i in range(2, 7)])
    out    = Path(known.output) if known.output else BASE / "OUTPUT_VIDEOS"
    return hooks, bodies, ctas, out, known


HOOKS, BODIES, CTAS, OUTPUT_DIR, ARGS = _resolve_paths()

_lock = threading.Lock()
def tprint(*a, **k):
    with _lock: print(*a, **k)


# ── ffprobe ──────────────────────────────────────────────────────────────────
def probe(fp: Path) -> dict:
    r = subprocess.run(
        ["ffprobe", "-v", "quiet", "-print_format", "json",
         "-show_streams", "-show_format", str(fp)],
        capture_output=True, text=True)
    return json.loads(r.stdout) if r.returncode == 0 else {}

def get_props(fp: Path):
    """Retorna (width, height, fps_str, has_audio, duration)."""
    d = probe(fp)
    streams = d.get("streams", [])
    dur = float(d.get("format", {}).get("duration", 0))
    w = h = fps = None
    audio = False
    for s in streams:
        if s.get("codec_type") == "video" and w is None:
            w, h, fps = s.get("width"), s.get("height"), s.get("r_frame_rate", "30/1")
        if s.get("codec_type") == "audio":
            audio = True
    return w, h, fps, audio, dur

def fps_f(s: str) -> float:
    try:
        n, d = s.split("/")
        return round(float(n) / float(d), 3)
    except Exception:
        return 30.0


# ── deteccao de GPU ──────────────────────────────────────────────────────────
_ENCODER_PARAMS: dict[str, list[str]] = {
    "h264_nvenc": ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq",
                   "-rc:v", "vbr", "-cq", "19", "-b:v", "0", "-pix_fmt", "yuv420p"],
    "h264_qsv":   ["-c:v", "h264_qsv",  "-preset", "medium",
                   "-global_quality", "20", "-look_ahead", "1"],
    "h264_amf":   ["-c:v", "h264_amf",  "-quality", "balanced",
                   "-rc", "cqp", "-qp_i", "19", "-qp_p", "21", "-pix_fmt", "yuv420p"],
}
_ENCODER_LABELS = {
    "h264_nvenc": "h264_nvenc (NVIDIA GPU)",
    "h264_qsv":   "h264_qsv (Intel QSV)",
    "h264_amf":   "h264_amf (AMD GPU)",
}
_PREF_TO_ENC = {"nvenc": "h264_nvenc", "qsv": "h264_qsv", "amf": "h264_amf"}

def _test_encoder(enc: str) -> bool:
    # 256x256 — minimo aceito por NVENC e outros encoders hardware
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error",
           "-f", "lavfi", "-i", "nullsrc=s=256x256:d=0.1",
           "-c:v", enc, "-f", "null", "-"]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=10)
        return r.returncode == 0
    except Exception:
        return False

def detectar_encoder(preferencia: str, preset_cpu: str) -> tuple[str, list[str]]:
    """Detecta o melhor encoder disponivel. Retorna (label, params_ffmpeg)."""
    cpu_params = ["-c:v", "libx264", "-preset", preset_cpu,
                  "-crf", "19", "-pix_fmt", "yuv420p"]

    if preferencia == "libx264":
        return "libx264 (CPU)", cpu_params

    try:
        r = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"],
                           capture_output=True, text=True, timeout=10)
        encoders_txt = r.stdout + r.stderr
    except Exception:
        return "libx264 (CPU - ffmpeg falhou)", cpu_params

    # ordem de preferencia: nvenc > qsv > amf (ou o que o usuario pediu)
    if preferencia == "auto":
        candidatos = ["h264_nvenc", "h264_qsv", "h264_amf"]
    else:
        candidatos = [_PREF_TO_ENC.get(preferencia, "")]

    for enc in candidatos:
        if enc and enc in encoders_txt and _test_encoder(enc):
            return _ENCODER_LABELS[enc], _ENCODER_PARAMS[enc]

    if preferencia != "auto":
        print(f"[AVISO] Encoder {preferencia} indisponivel, usando libx264 (CPU).")
    return "libx264 (CPU)", cpu_params


# ── pipeline single-pass (hook + body + cta → mp4 final) ────────────────────
def gerar_video(hook: Path, body: Path, cta: Path,
                out: Path, enc_params: list[str],
                tw: int, th: int, fps_val: float,
                com_audio: bool) -> tuple[bool, str]:
    """Concatena 3 clips com filter_complex numa unica passada de encode."""
    if tw % 2: tw += 1
    if th % 2: th += 1

    vf = (f"scale={tw}:{th}:force_original_aspect_ratio=decrease:flags=bicubic,"
          f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:color=black,"
          f"setsar=1,fps={fps_val},format=yuv420p")
    af = "aresample=44100,aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo"

    if com_audio:
        fc = (f"[0:v]{vf}[v0];[1:v]{vf}[v1];[2:v]{vf}[v2];"
              f"[0:a]{af}[a0];[1:a]{af}[a1];[2:a]{af}[a2];"
              f"[v0][a0][v1][a1][v2][a2]concat=n=3:v=1:a=1[v][a]")
        maps = ["-map", "[v]", "-map", "[a]", *enc_params,
                "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2"]
    else:
        fc = (f"[0:v]{vf}[v0];[1:v]{vf}[v1];[2:v]{vf}[v2];"
              f"[v0][v1][v2]concat=n=3:v=1:a=0[v]")
        maps = ["-map", "[v]", *enc_params]

    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
           "-i", str(hook), "-i", str(body), "-i", str(cta),
           "-filter_complex", fc, *maps,
           "-movflags", "+faststart", str(out)]

    r = subprocess.run(cmd, capture_output=True, text=True)
    return r.returncode == 0, r.stderr


# ── checks ────────────────────────────────────────────────────────────────────
def check_ffmpeg():
    try:
        subprocess.run(["ffmpeg", "-version"], capture_output=True, check=True)
        return True
    except Exception:
        return False

def check_files(lst, label):
    miss = [f for f in lst if not f.exists()]
    if miss:
        print(f"\n[ERRO] {label} nao encontrado(s):")
        for f in miss: print(f"   {f}")
        return False
    return True


# ── MAIN ──────────────────────────────────────────────────────────────────────
def main():
    args = sys.argv[1:]
    limit   = ARGS.limit
    workers = ARGS.workers
    preset  = ARGS.preset
    encoder = ARGS.encoder
    tw      = ARGS.width
    th      = ARGS.height
    fps_val = ARGS.fps

    if "--fast" in args:
        preset = "ultrafast"

    print("=" * 65)
    print("  NEURO SENSE - GERADOR DE VIDEOS")
    print(f"  workers={workers}  encoder={encoder}  preset(cpu)={preset}")
    if limit: print(f"  *** TESTE: primeiras {limit} combinacoes ***")
    print("=" * 65)

    if not check_ffmpeg():
        print("\n[ERRO] FFmpeg nao encontrado!"); sys.exit(1)
    print("\n[OK] FFmpeg encontrado.")

    print("\n[INFO] Detectando encoder de video...")
    enc_label, enc_params = detectar_encoder(encoder, preset)
    print(f"[INFO] Encoder selecionado: {enc_label}")

    if not (check_files(HOOKS, "HOOK") and
            check_files(BODIES, "BODY") and
            check_files(CTAS, "CTA")):
        sys.exit(1)

    print("\n[INFO] Inspecionando fontes...")
    todos = ([("HOOK", f) for f in HOOKS] +
             [("BODY", f) for f in BODIES] +
             [("CTA",  f) for f in CTAS])

    dur_cache: dict[Path, float] = {}
    com_audio = True
    for lbl, f in todos:
        w, h, fp, au, dur = get_props(f)
        dur_cache[f] = dur
        if not au:
            com_audio = False
        print(f"  {lbl:<5} {f.name:<12} {str(w)+'x'+str(h):>12}  "
              f"{fps_f(fp):>6.2f}fps  {'audio' if au else 'sem audio'}  {dur:.1f}s")

    print(f"\n[TARGET] {tw}x{th}  fps={fps_val}  audio={'sim' if com_audio else 'nao'}")

    OUTPUT_DIR.mkdir(exist_ok=True)
    LOG_DIR = OUTPUT_DIR / "_logs"; LOG_DIR.mkdir(exist_ok=True)

    hook_ids = [f.stem for f in HOOKS]
    body_ids = [f.stem for f in BODIES]
    cta_ids  = [f.stem for f in CTAS]

    combinacoes = list(product(
        zip(hook_ids, HOOKS),
        zip(body_ids, BODIES),
        zip(cta_ids,  CTAS),
    ))
    if limit:
        combinacoes = combinacoes[:limit]
    total = len(combinacoes)

    print(f"\n{'='*65}")
    print(f"  {total} videos  ({workers} em paralelo)  encoder: {enc_label}")
    print(f"{'='*65}\n")

    def job(idx, hi, hook, bi, body, ci, cta):
        nome = f"video_{idx:03d}__H{hi}_B{bi}_C{ci}.mp4"
        out  = OUTPUT_DIR / nome
        dur_esp = dur_cache[hook] + dur_cache[body] + dur_cache[cta]

        if out.exists() and out.stat().st_size > 10_000:
            _, _, _, _, d = get_props(out)
            if abs(d - dur_esp) <= 0.5:
                tprint(f"  SKIP  {idx:03d}/{total}  {nome}  ({d:.1f}s)")
                return "skip", nome, None
            out.unlink()

        ok, stderr = gerar_video(hook, body, cta, out, enc_params,
                                 tw, th, fps_val, com_audio)
        if ok:
            _, _, _, _, d = get_props(out)
            tprint(f"  OK    {idx:03d}/{total}  {nome}  ({d:.1f}s)")
            return "ok", nome, None
        tprint(f"  ERRO  {idx:03d}/{total}  {nome}")
        return "erro", nome, stderr

    sucesso = 0; skips = 0; falhas = []

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {
            ex.submit(job, idx, hi, hook, bi, body, ci, cta): (idx, hi, bi, ci)
            for idx, ((hi, hook), (bi, body), (ci, cta)) in enumerate(combinacoes, 1)
        }
        for fut in as_completed(futs):
            idx, hi, bi, ci = futs[fut]
            try:
                status, nome, stderr = fut.result()
                if status == "ok":
                    sucesso += 1
                elif status == "skip":
                    sucesso += 1; skips += 1
                else:
                    lp = LOG_DIR / f"video_{idx:03d}__H{hi}_B{bi}_C{ci}.log"
                    if stderr:
                        lp.write_text(stderr, encoding="utf-8", errors="replace")
                        if len(falhas) <= 3:
                            tprint(f"         {stderr[-250:]}")
                    falhas.append((idx, nome, lp if stderr else None))
            except Exception as e:
                tprint(f"  EXC {idx}: {e}")
                falhas.append((idx, "?", None))

    print(f"\n{'='*65}")
    print(f"  CONCLUIDO: {sucesso}/{total} ok  "
          f"({skips} ja existiam, {sucesso - skips} novos)")
    if falhas:
        print(f"  {len(falhas)} ERROS:")
        for i, nome, lp in falhas:
            print(f"    [{i:03d}] {nome}" + (f"  -> {lp.name}" if lp else ""))
    print(f"  Saida: {OUTPUT_DIR}")
    print("=" * 65)


if __name__ == "__main__":
    main()
