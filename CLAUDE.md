# Hookscale — Gerador de Vídeos HOOK × BODY × CTA

Ferramenta de produção de criativos para Reels/TikTok. Combina clips de HOOK, BODY e CTA em produto cartesiano (5×5×5 = 125 vídeos) via ffmpeg, com detecção automática de GPU.

## Stack

- Python 3.10+ — sem dependências externas além da stdlib
- ffmpeg + ffprobe devem estar no PATH
- GUI: Tkinter (inclusa no Python)
- Encode: NVENC (NVIDIA) > QSV (Intel) > AMF (AMD) > libx264 (CPU fallback, auto-detectado)

## Como rodar

### GUI (recomendado)
```
python zaza_hookscale.py
```

### CLI direto
```
python gerar_videos.py \
  --hook   "caminho/HOOK" \
  --body   "caminho/BODY" \
  --cta    "caminho/CTA" \
  --output "caminho/OUTPUT" \
  --workers 4 \
  --encoder auto \
  --limit 5        # opcional: teste rapido
```

## Estrutura

```
hookscale/
  gerar_videos.py      # worker CLI — pipeline ffmpeg
  zaza_hookscale.py    # GUI Tkinter que spawna o worker
  CLAUDE.md
  .gitignore

# Fora do repo (pastas de clips e output — nunca versionar)
<projeto>/HOOK/        # clips de entrada
<projeto>/BODY/
<projeto>/CTA/
<projeto>/OUTPUT_*/    # vídeos gerados
```

## Arquitetura

### Pipeline (gerar_videos.py)

**Duas fases** para N hooks × M bodies × K ctas:

**Fase 1** — normaliza cada clip uma única vez para MPEG-TS temporário (N+M+K encodes):
```
ffmpeg -i SRC -filter_complex "[0:v]scale,fps,format[v];[0:a]aresample[a]" \
  -map [v] -map [a] -c:v h264_nvenc ... -c:a aac -f mpegts CATEGORIA_IDX.ts
```

**Fase 2** — N×M×K concats por stream copy (sem reencode, quase instantâneo):
```
ffmpeg -f concat -safe 0 -i list.txt -c copy -movflags +faststart OUT.mp4
```

Vantagem: para 27 vídeos, encoda 9 clips em vez de 27 completos. Para 125, encoda 15 em vez de 125. Ganho cresce com o número de combinações.

Os `.ts` temporários ficam em `OUTPUT_DIR/_tmp_norm/` durante a execução e são **apagados automaticamente** ao terminar (use `--keep-temp` para manter, útil em debug).

### Detecção de GPU (detectar_encoder)

1. `ffmpeg -encoders` → lista candidatos disponíveis
2. Teste real de encode (256×256) para cada candidato — 64×64 é rejeitado pelo NVENC
3. Ordem: NVENC → QSV → AMF → libx264

### GUI (zaza_hookscale.py)

Spawna `gerar_videos.py` via `subprocess.Popen`. Lê stdout linha a linha em thread separada, enfileira em `queue.Queue`, flush na thread principal via `after(100, _flush_q)`. Progresso contado por linhas `OK`.

## Parâmetros importantes

| Flag | Default | Notas |
|------|---------|-------|
| `--encoder` | `auto` | auto / nvenc / qsv / amf / libx264 |
| `--workers` | `4` | threads paralelas de encode |
| `--preset` | `fast` | só usado quando encoder=libx264 |
| `--width/height` | `1080/1920` | target fixo (clips sempre 1080×1920) |
| `--fps` | `30.0` | target fixo |
| `--limit` | `0` | 0 = todos; útil para testes |
| `--keep-temp` | off | mantém `_tmp_norm/` após terminar (debug) |

## Formato alvo

**1080×1920 @ 30fps** (Reels/TikTok vertical). Os clips de input sempre estão neste formato — não há lógica de scale/pad ativa em condições normais.

## O que NÃO fazer

- Não usar o design de duas fases com cache persistente entre execuções — o bug histórico era exatamente esse: `.ts` obsoletos de execuções anteriores sendo reusados (stems coincidentes). O design atual usa pasta temp nova a cada execução (`_tmp_norm/`), sem cache cross-run.
- Não usar frame < 256×256 no teste de encoder — NVENC rejeita frames pequenos
- Não versionar clips de vídeo (mp4/ts) — arquivos gigantes, excluídos no .gitignore
- Não commitar pastas OUTPUT_*, _normalized, _logs, _lists

## Tarefas comuns

**Adicionar um novo encoder (ex: AV1 NVENC):**
1. Adicionar entrada em `_ENCODER_PARAMS` em `gerar_videos.py`
2. Adicionar em `_ENCODER_LABELS`
3. Incluir na lista `candidatos` em `detectar_encoder()`
4. Adicionar na lista `choices` do `--encoder` no argparse
5. Adicionar na combobox da GUI em `zaza_hookscale.py`

**Mudar resolução/fps alvo:**
- CLI: `--width`, `--height`, `--fps`
- Para tornar permanente, mudar defaults no `argparse` em `_resolve_paths()`
