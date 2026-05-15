"""
Interface grafica para gerar_videos.py
Permite selecionar qualquer pasta/arquivos sem alterar o codigo.
"""

import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import subprocess, sys, threading, queue, os
from pathlib import Path

BASE = Path(__file__).parent.resolve()


# ── Helpers ──────────────────────────────────────────────────────────────────
VIDEO_EXT = {".mp4", ".mov", ".avi", ".mkv", ".webm"}

def listar_videos(pasta: Path) -> list[Path]:
    if not pasta or not pasta.is_dir():
        return []
    return sorted([f for f in pasta.iterdir() if f.suffix.lower() in VIDEO_EXT])


# ── Janela principal ──────────────────────────────────────────────────────────
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Neuro Sense – Gerador de Videos")
        self.resizable(True, True)
        self.minsize(720, 580)
        self._build_ui()
        self._carregar_padroes()

    # ── Layout ────────────────────────────────────────────────────────────────
    def _build_ui(self):
        pad = dict(padx=10, pady=4)

        # ── Titulo do projeto ─────────────────────────────────────────────────
        frm_titulo = ttk.LabelFrame(self, text="Nome do projeto")
        frm_titulo.pack(fill="x", **pad)
        ttk.Label(frm_titulo, text="Titulo:").grid(row=0, column=0, sticky="w", padx=(6, 4), pady=4)
        self.var_titulo = tk.StringVar(value="VIDEO")
        ttk.Entry(frm_titulo, textvariable=self.var_titulo, width=50).grid(
            row=0, column=1, sticky="ew", padx=(0, 6), pady=4)
        ttk.Label(frm_titulo, text='  ex: "VDO MEDICA"  →  VDO MEDICA 001 - H2 B2 C2.mp4',
                  foreground="gray").grid(row=0, column=2, sticky="w", padx=(0, 8))
        frm_titulo.columnconfigure(1, weight=1)

        # ── Pastas ────────────────────────────────────────────────────────────
        frm_pastas = ttk.LabelFrame(self, text="Pastas de clips")
        frm_pastas.pack(fill="x", **pad)

        self.vars_pasta = {}
        self.lbl_contagem = {}
        for i, label in enumerate(["HOOK", "BODY", "CTA"]):
            v = tk.StringVar()
            self.vars_pasta[label] = v

            ttk.Label(frm_pastas, text=f"{label}:", width=6).grid(
                row=i, column=0, sticky="w", padx=(6, 2), pady=3)
            ent = ttk.Entry(frm_pastas, textvariable=v, width=52)
            ent.grid(row=i, column=1, sticky="ew", padx=2, pady=3)
            ent.bind("<FocusOut>", lambda e, l=label: self._atualizar_contagem(l))

            ttk.Button(frm_pastas, text="...",
                       command=lambda l=label: self._escolher_pasta(l)
                       ).grid(row=i, column=2, padx=(2, 6), pady=3)

            lbl = ttk.Label(frm_pastas, text="0 videos", foreground="gray")
            lbl.grid(row=i, column=3, padx=(0, 8))
            self.lbl_contagem[label] = lbl

        frm_pastas.columnconfigure(1, weight=1)

        # ── Saida ─────────────────────────────────────────────────────────────
        frm_saida = ttk.LabelFrame(self, text="Pasta de saida")
        frm_saida.pack(fill="x", **pad)

        self.var_saida = tk.StringVar()
        ttk.Entry(frm_saida, textvariable=self.var_saida, width=60).grid(
            row=0, column=0, sticky="ew", padx=(6, 2), pady=4)
        ttk.Button(frm_saida, text="...",
                   command=self._escolher_saida).grid(row=0, column=1, padx=(2, 6))
        frm_saida.columnconfigure(0, weight=1)

        # ── Opcoes ────────────────────────────────────────────────────────────
        frm_opt = ttk.LabelFrame(self, text="Opcoes")
        frm_opt.pack(fill="x", **pad)

        # workers
        ttk.Label(frm_opt, text="Workers:").grid(row=0, column=0, sticky="w", padx=(8, 4), pady=4)
        self.var_workers = tk.IntVar(value=4)
        sb_w = ttk.Spinbox(frm_opt, from_=1, to=32, textvariable=self.var_workers, width=5)
        sb_w.grid(row=0, column=1, sticky="w", pady=4)

        ttk.Label(frm_opt, text="  Encoder:").grid(row=0, column=2, sticky="w", padx=(16, 4))
        self.var_encoder = tk.StringVar(value="auto")
        cb_enc = ttk.Combobox(frm_opt, textvariable=self.var_encoder, width=10,
                               values=["auto", "nvenc", "qsv", "amf", "libx264"],
                               state="readonly")
        cb_enc.grid(row=0, column=3, sticky="w", pady=4)
        cb_enc.bind("<<ComboboxSelected>>", self._on_encoder_change)

        ttk.Label(frm_opt, text="  Preset (CPU):").grid(row=0, column=4, sticky="w", padx=(16, 4))
        self.var_preset = tk.StringVar(value="fast")
        self.cb_preset = ttk.Combobox(frm_opt, textvariable=self.var_preset, width=10,
                                      values=["ultrafast", "superfast", "veryfast", "faster",
                                              "fast", "medium", "slow"], state="disabled")
        self.cb_preset.grid(row=0, column=5, sticky="w", pady=4)

        # limit
        ttk.Label(frm_opt, text="  Limite (0 = todos):").grid(row=1, column=0, sticky="w",
                                                               padx=(8, 4), pady=4, columnspan=2)
        self.var_limit = tk.IntVar(value=0)
        ttk.Spinbox(frm_opt, from_=0, to=9999, textvariable=self.var_limit, width=6
                    ).grid(row=1, column=2, sticky="w", pady=4, padx=(0, 8))

        # ── Preview de combinacoes ────────────────────────────────────────────
        self.lbl_combo = ttk.Label(self, text="", foreground="#1a6e1a", font=("", 10, "bold"))
        self.lbl_combo.pack(anchor="w", padx=14, pady=(0, 2))

        # ── Botoes ────────────────────────────────────────────────────────────
        frm_btn = ttk.Frame(self)
        frm_btn.pack(fill="x", padx=10, pady=(2, 6))
        self.btn_run = ttk.Button(frm_btn, text="▶  Gerar Videos", command=self._iniciar)
        self.btn_run.pack(side="left", ipadx=12, ipady=4)
        self.btn_stop = ttk.Button(frm_btn, text="■  Parar", command=self._parar,
                                   state="disabled")
        self.btn_stop.pack(side="left", padx=(8, 0), ipadx=8, ipady=4)
        self.btn_limpar = ttk.Button(frm_btn, text="Limpar log", command=self._limpar_log)
        self.btn_limpar.pack(side="right", ipadx=8)

        # barra de progresso
        self.var_prog = tk.DoubleVar(value=0)
        self.prog = ttk.Progressbar(self, variable=self.var_prog, maximum=100)
        self.prog.pack(fill="x", padx=10, pady=(0, 4))
        self.lbl_status = ttk.Label(self, text="Pronto.", anchor="w")
        self.lbl_status.pack(fill="x", padx=12)

        # log
        frm_log = ttk.LabelFrame(self, text="Log")
        frm_log.pack(fill="both", expand=True, **pad)
        self.txt = tk.Text(frm_log, height=14, state="disabled",
                           font=("Consolas", 9), bg="#1e1e1e", fg="#d4d4d4",
                           insertbackground="white")
        scr = ttk.Scrollbar(frm_log, command=self.txt.yview)
        self.txt.configure(yscrollcommand=scr.set)
        scr.pack(side="right", fill="y")
        self.txt.pack(fill="both", expand=True, padx=2, pady=2)

        # tag de cor para OK / ERRO
        self.txt.tag_config("ok",   foreground="#6adf6a")
        self.txt.tag_config("erro", foreground="#ff6a6a")
        self.txt.tag_config("skip", foreground="#aaaaaa")
        self.txt.tag_config("info", foreground="#62b0e8")

        self._proc = None
        self._q: queue.Queue = queue.Queue()
        self._total = 0

    # ── Carregar paths padrão se existirem ───────────────────────────────────
    def _carregar_padroes(self):
        for label in ("HOOK", "BODY", "CTA"):
            p = BASE / label
            if p.is_dir():
                self.vars_pasta[label].set(str(p))
                self._atualizar_contagem(label)
        self.var_saida.set(str(BASE / "OUTPUT_VIDEOS"))
        self._atualizar_preview()

    # ── Encoder preset toggle ─────────────────────────────────────────────────
    def _on_encoder_change(self, *_):
        enc = self.var_encoder.get()
        self.cb_preset.config(state="readonly" if enc == "libx264" else "disabled")

    # ── Escolher pasta ────────────────────────────────────────────────────────
    def _escolher_pasta(self, label: str):
        d = filedialog.askdirectory(title=f"Selecione a pasta {label}",
                                    initialdir=self.vars_pasta[label].get() or str(BASE))
        if d:
            self.vars_pasta[label].set(d)
            self._atualizar_contagem(label)
            self._atualizar_preview()

    def _escolher_saida(self):
        d = filedialog.askdirectory(title="Pasta de saida",
                                    initialdir=self.var_saida.get() or str(BASE))
        if d:
            self.var_saida.set(d)

    # ── Contagem e preview ────────────────────────────────────────────────────
    def _atualizar_contagem(self, label: str):
        p = Path(self.vars_pasta[label].get())
        vids = listar_videos(p)
        n = len(vids)
        cor = "#1a6e1a" if n > 0 else "red"
        self.lbl_contagem[label].config(text=f"{n} video{'s' if n!=1 else ''}",
                                         foreground=cor)
        self._atualizar_preview()

    def _atualizar_preview(self):
        ns = [len(listar_videos(Path(self.vars_pasta[l].get()))) for l in ("HOOK","BODY","CTA")]
        total = ns[0] * ns[1] * ns[2]
        self.lbl_combo.config(
            text=f"  {ns[0]} HOOKs × {ns[1]} BODYs × {ns[2]} CTAs = {total} videos a gerar")
        self._total = total

    # ── Iniciar geracao ───────────────────────────────────────────────────────
    def _iniciar(self):
        for label in ("HOOK", "BODY", "CTA"):
            p = Path(self.vars_pasta[label].get())
            if not listar_videos(p):
                messagebox.showerror("Erro", f"Pasta {label} vazia ou invalida:\n{p}")
                return

        saida = self.var_saida.get().strip()
        if not saida:
            messagebox.showerror("Erro", "Defina a pasta de saida.")
            return

        script = BASE / "gerar_videos.py"
        if not script.exists():
            messagebox.showerror("Erro", f"Script nao encontrado:\n{script}")
            return

        workers = self.var_workers.get()
        preset  = self.var_preset.get()
        encoder = self.var_encoder.get()
        limit   = self.var_limit.get()
        titulo  = self.var_titulo.get().strip() or "VIDEO"

        cmd = [
            sys.executable, str(script),
            "--hook",    self.vars_pasta["HOOK"].get(),
            "--body",    self.vars_pasta["BODY"].get(),
            "--cta",     self.vars_pasta["CTA"].get(),
            "--output",  saida,
            "--workers", str(workers),
            "--encoder", encoder,
            "--preset",  preset,
            "--title",   titulo,
        ]
        if limit > 0:
            cmd += ["--limit", str(limit)]

        self.btn_run.config(state="disabled")
        self.btn_stop.config(state="normal")
        self.var_prog.set(0)
        self._log_clear()
        self._log(f"Iniciando: {' '.join(cmd)}\n", "info")

        self._proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1, encoding="utf-8", errors="replace")

        threading.Thread(target=self._ler_proc, daemon=True).start()
        self.after(100, self._flush_q)

    # ── Leitura do processo em thread separada ────────────────────────────────
    def _ler_proc(self):
        ok_count = 0
        try:
            for line in self._proc.stdout:
                line = line.rstrip("\n")
                self._q.put(("line", line))
                low = line.strip().lower()
                if low.startswith("ok") or "ok   " in low:
                    ok_count += 1
                    if self._total > 0:
                        self._q.put(("prog", min(100, ok_count / self._total * 100)))
        finally:
            self._proc.wait()
            self._q.put(("done", self._proc.returncode))

    def _flush_q(self):
        try:
            while True:
                kind, val = self._q.get_nowait()
                if kind == "line":
                    low = val.strip().lower()
                    if "erro" in low or "error" in low:
                        tag = "erro"
                    elif low.startswith("skip") or "ja existi" in low:
                        tag = "skip"
                    elif low.startswith("ok") or "[ok]" in low:
                        tag = "ok"
                    elif low.startswith("[info]") or low.startswith("[target]") or low.startswith("="):
                        tag = "info"
                    else:
                        tag = None
                    self._log(val + "\n", tag)
                elif kind == "prog":
                    self.var_prog.set(val)
                    self.lbl_status.config(text=f"Progresso: {val:.1f}%")
                elif kind == "done":
                    rc = val
                    self.var_prog.set(100 if rc == 0 else self.var_prog.get())
                    self.btn_run.config(state="normal")
                    self.btn_stop.config(state="disabled")
                    msg = "Concluido com sucesso!" if rc == 0 else f"Processo encerrado (codigo {rc})"
                    self.lbl_status.config(text=msg)
                    self._log(f"\n{'='*50}\n{msg}\n", "ok" if rc == 0 else "erro")
        except queue.Empty:
            pass
        if self._proc and self._proc.poll() is None:
            self.after(100, self._flush_q)

    # ── Parar ─────────────────────────────────────────────────────────────────
    def _parar(self):
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
        self.btn_stop.config(state="disabled")
        self.btn_run.config(state="normal")
        self.lbl_status.config(text="Processo interrompido.")

    # ── Log helpers ───────────────────────────────────────────────────────────
    def _log(self, text: str, tag=None):
        self.txt.config(state="normal")
        if tag:
            self.txt.insert("end", text, tag)
        else:
            self.txt.insert("end", text)
        self.txt.see("end")
        self.txt.config(state="disabled")

    def _log_clear(self):
        self.txt.config(state="normal")
        self.txt.delete("1.0", "end")
        self.txt.config(state="disabled")

    def _limpar_log(self):
        self._log_clear()


if __name__ == "__main__":
    app = App()
    app.mainloop()
