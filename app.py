"""
app.py

Interface grafica simples (Tkinter) para a equipe atualizar a base
DE PARA de clientes, sem precisar mexer em codigo ou SAP.

Duas abas: Merck e Sigma. Cada uma segue o mesmo fluxo:
1. Usuario seleciona os arquivos de entrada.
2. Usuario escolhe a pasta de destino.
3. Ao clicar em "Atualizar DE PARA", o pipeline roda e os arquivos
   atualizados sao salvos com sufixo de data/hora.
4. Um resumo aparece na tela.

Merck: 4 arquivos de entrada (CAR, KNA1, DE PARA Clientes, DE PARA Grupo Clientes)
       -> 2 arquivos de saida.
Sigma: 3 arquivos de entrada (CAR, KNA1 Sigma, DE PARA Clientes Sigma)
       -> 1 arquivo de saida (sem DE PARA Grupo Clientes).

Como rodar:
    python app.py

Como gerar um executavel standalone:
    pip install pyinstaller
    pyinstaller AtualizarDeParaClientes.spec
"""

from __future__ import annotations

import threading
import traceback
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from core.de_para_core import DeParaCoreError, run_pipeline, run_pipeline_sigma


APP_TITLE = "Atualizar DE PARA de Clientes"
APP_VERSION = "1.2"


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()

        self.title(f"{APP_TITLE} — v{APP_VERSION}")
        self.geometry("760x660")
        self.minsize(680, 580)

        # Merck file paths
        self.car_path = tk.StringVar()
        self.kna1_path = tk.StringVar()
        self.depara_path = tk.StringVar()
        self.grupo_path = tk.StringVar()

        # Sigma file paths
        self.sigma_car_path = tk.StringVar()
        self.sigma_kna1_path = tk.StringVar()
        self.sigma_depara_path = tk.StringVar()

        # Shared
        self.output_dir = tk.StringVar(value=str(Path.home() / "Desktop"))
        self.status_var = tk.StringVar(value="Pronto.")
        self._is_running = False
        self._active_tab = 0

        self._build_ui()

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        pad = {"padx": 10, "pady": 6}

        header = ttk.Frame(self)
        header.pack(fill="x", **pad)
        ttk.Label(
            header,
            text="Atualizar DE PARA de Clientes",
            font=("Segoe UI", 14, "bold"),
        ).pack(anchor="w")
        ttk.Label(
            header,
            text=(
                "Identifica clientes novos no CAR, enriquece com a KNA1 e "
                "atualiza o DE PARA. Escolha a empresa na aba correspondente."
            ),
            foreground="#555555",
        ).pack(anchor="w")

        # Notebook com abas Merck / Sigma
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="x", **pad)

        merck_tab = ttk.Frame(self.notebook)
        self.notebook.add(merck_tab, text="   Merck   ")
        self._build_file_inputs(merck_tab, [
            ("CAR (FBL5N):", self.car_path),
            ("KNA1 (cadastro de clientes):", self.kna1_path),
            ("DE PARA Clientes atual:", self.depara_path),
            ("DE PARA Grupo Clientes atual:", self.grupo_path),
        ])

        sigma_tab = ttk.Frame(self.notebook)
        self.notebook.add(sigma_tab, text="   Sigma   ")
        self._build_file_inputs(sigma_tab, [
            ("CAR (FBL5N):", self.sigma_car_path),
            ("KNA1 Sigma:", self.sigma_kna1_path),
            ("DE PARA Clientes Sigma atual:", self.sigma_depara_path),
        ])

        output_frame = ttk.LabelFrame(self, text="Pasta de destino")
        output_frame.pack(fill="x", **pad)
        ttk.Entry(output_frame, textvariable=self.output_dir).grid(
            row=0, column=0, sticky="ew", padx=(10, 6), pady=8
        )
        ttk.Button(
            output_frame, text="Escolher pasta...", command=self._pick_output_dir
        ).grid(row=0, column=1, padx=(0, 10), pady=8)
        output_frame.columnconfigure(0, weight=1)

        action_frame = ttk.Frame(self)
        action_frame.pack(fill="x", **pad)
        self.run_button = ttk.Button(
            action_frame,
            text="Atualizar DE PARA",
            command=self._on_run_clicked,
        )
        self.run_button.pack(side="left")

        self.progress = ttk.Progressbar(action_frame, mode="indeterminate")
        self.progress.pack(side="left", fill="x", expand=True, padx=(10, 0))

        log_frame = ttk.LabelFrame(self, text="Andamento")
        log_frame.pack(fill="both", expand=True, **pad)

        self.log_text = tk.Text(log_frame, height=12, state="disabled", wrap="word")
        log_scroll = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=8)
        log_scroll.pack(side="left", fill="y", pady=8, padx=(0, 8))

        status_bar = ttk.Label(self, textvariable=self.status_var, relief="sunken", anchor="w")
        status_bar.pack(fill="x", side="bottom")

    def _build_file_inputs(
        self,
        parent: ttk.Frame,
        rows: list[tuple[str, tk.StringVar]],
    ) -> None:
        lf = ttk.LabelFrame(parent, text="Arquivos de entrada")
        lf.pack(fill="x", padx=4, pady=6)
        for row_idx, (label, variable) in enumerate(rows):
            self._build_file_row(lf, row_idx, label, variable)
        lf.columnconfigure(1, weight=1)

    def _build_file_row(
        self,
        parent: ttk.LabelFrame,
        row: int,
        label: str,
        variable: tk.StringVar,
    ) -> None:
        filetypes = [("Excel", "*.xlsx *.xls")]
        ttk.Label(parent, text=label, width=30, anchor="w").grid(
            row=row, column=0, sticky="w", padx=(10, 4), pady=6
        )
        ttk.Entry(parent, textvariable=variable).grid(
            row=row, column=1, sticky="ew", padx=4, pady=6
        )
        ttk.Button(
            parent,
            text="Selecionar...",
            command=lambda v=variable: self._pick_file(v, filetypes),
        ).grid(row=row, column=2, sticky="e", padx=(4, 10), pady=6)

    # ------------------------------------------------------------------
    # Acoes de UI
    # ------------------------------------------------------------------

    def _pick_file(self, variable: tk.StringVar, filetypes: list[tuple[str, str]]) -> None:
        path = filedialog.askopenfilename(title="Selecione o arquivo", filetypes=filetypes)
        if path:
            variable.set(path)

    def _pick_output_dir(self) -> None:
        path = filedialog.askdirectory(title="Selecione a pasta de destino")
        if path:
            self.output_dir.set(path)

    def _append_log(self, msg: str) -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        line = f"[{timestamp}] {msg}\n"

        def _do_append():
            self.log_text.configure(state="normal")
            self.log_text.insert("end", line)
            self.log_text.see("end")
            self.log_text.configure(state="disabled")

        # Garante thread-safety: a logica roda em outra thread
        self.after(0, _do_append)

    def _set_status(self, msg: str) -> None:
        self.after(0, lambda: self.status_var.set(msg))

    def _validate_inputs(self) -> str | None:
        if self._active_tab == 0:  # Merck
            required = {
                "CAR": self.car_path.get(),
                "KNA1": self.kna1_path.get(),
                "DE PARA Clientes": self.depara_path.get(),
                "DE PARA Grupo Clientes": self.grupo_path.get(),
            }
        else:  # Sigma
            required = {
                "CAR": self.sigma_car_path.get(),
                "KNA1 Sigma": self.sigma_kna1_path.get(),
                "DE PARA Clientes Sigma": self.sigma_depara_path.get(),
            }

        missing = [name for name, value in required.items() if not value.strip()]
        if missing:
            return "Selecione os arquivos: " + ", ".join(missing)

        for name, value in required.items():
            if not Path(value).exists():
                return f"Arquivo de '{name}' nao encontrado: {value}"

        if not self.output_dir.get().strip():
            return "Selecione a pasta de destino."

        return None

    def _on_run_clicked(self) -> None:
        if self._is_running:
            return

        self._active_tab = self.notebook.index(self.notebook.select())

        error = self._validate_inputs()
        if error:
            messagebox.showwarning("Verifique os campos", error)
            return

        self._is_running = True
        self.run_button.state(["disabled"])
        self.progress.start(12)
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")
        self._set_status("Processando...")

        thread = threading.Thread(target=self._run_pipeline_thread, daemon=True)
        thread.start()

    def _run_pipeline_thread(self) -> None:
        try:
            if self._active_tab == 0:  # Merck
                result = run_pipeline(
                    car_path=self.car_path.get(),
                    kna1_path=self.kna1_path.get(),
                    depara_path=self.depara_path.get(),
                    grupo_path=self.grupo_path.get(),
                    log=self._append_log,
                )
            else:  # Sigma
                result = run_pipeline_sigma(
                    car_path=self.sigma_car_path.get(),
                    kna1_path=self.sigma_kna1_path.get(),
                    depara_path=self.sigma_depara_path.get(),
                    log=self._append_log,
                )

            if result.qtd_novos == 0:
                self.after(0, lambda: self._on_success(result, saved_paths=None))
                return

            output_dir = Path(self.output_dir.get())
            output_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y-%m-%d_%H%M")

            if self._active_tab == 0:  # Merck
                depara_out = output_dir / f"DE_PARA_Clientes_{stamp}.xlsx"
                grupo_out = output_dir / f"DE_PARA_Grupo_Clientes_{stamp}.xlsx"
                result.depara_atualizado.to_excel(depara_out, index=False)
                result.grupo_atualizado.to_excel(grupo_out, index=False)
                self._append_log(f"Arquivo salvo: {depara_out.name}")
                self._append_log(f"Arquivo salvo: {grupo_out.name}")
                saved = (depara_out, grupo_out)
            else:  # Sigma
                depara_out = output_dir / f"DE_PARA_Clientes_SIAL_{stamp}.xlsx"
                result.depara_atualizado.to_excel(depara_out, index=False)
                self._append_log(f"Arquivo salvo: {depara_out.name}")
                saved = (depara_out,)

            self.after(0, lambda: self._on_success(result, saved_paths=saved))

        except DeParaCoreError as error:
            msg = str(error)
            self.after(0, lambda: self._on_error(msg))
        except Exception:  # noqa: BLE001
            self.after(0, lambda: self._on_error(traceback.format_exc()))

    def _on_success(self, result, saved_paths) -> None:
        self.progress.stop()
        self.run_button.state(["!disabled"])
        self._is_running = False
        self._set_status(f"Concluido. {result.qtd_novos} cliente(s) novo(s).")

        if result.qtd_novos == 0:
            messagebox.showinfo(
                "Concluido", "Nenhum cliente novo encontrado. Nenhum arquivo foi gerado."
            )
            return

        avisos_txt = ""
        if result.avisos:
            avisos_txt = (
                f"\n\n{len(result.avisos)} aviso(s) — confira o log na tela para detalhes."
            )

        files_txt = "\n".join(p.name for p in saved_paths)
        messagebox.showinfo(
            "Concluido",
            f"{result.qtd_novos} cliente(s) novo(s) adicionado(s).\n\n"
            f"Salvos em:\n{files_txt}"
            f"{avisos_txt}",
        )

    def _on_error(self, error_msg: str) -> None:
        self.progress.stop()
        self.run_button.state(["!disabled"])
        self._is_running = False
        self._set_status("Erro durante o processamento.")
        self._append_log(f"ERRO: {error_msg}")
        messagebox.showerror("Erro", error_msg)


def main() -> None:
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()