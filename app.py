import threading
import tkinter as tk
from tkinter import filedialog, messagebox
import queue
import sys
import traceback
import os
from pathlib import Path

# Si vamos en exe (PyInstaller), el base es la carpeta del exe
if getattr(sys, "frozen", False):
    base_dir = Path(sys.executable).parent
else:
    base_dir = Path(__file__).resolve().parent

# Forzar a Playwright a usar navegadores desde carpeta local (junto al exe)
os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(base_dir / "ms-playwright")

from bot_core import run_bot


class QueueWriter:
    """Redirige prints a una cola para mostrarlos en la UI."""
    def __init__(self, q: queue.Queue):
        self.q = q

    def write(self, msg: str):
        if msg and msg.strip():
            self.q.put(msg)

    def flush(self):
        pass


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Alta Socios (Playwright) - ADICAE")
        self.geometry("900x560")

        self.log_queue = queue.Queue()
        self.worker_thread = None

        # Estado
        self.csv_path_var = tk.StringVar(value="")
        self.start_from_var = tk.StringVar(value="1")
        self.manual_mode_var = tk.BooleanVar(value=True)  # True => tú guardas

        # --- Fila 1: CSV ---
        row1 = tk.Frame(self)
        row1.pack(fill="x", padx=10, pady=(10, 6))

        tk.Label(row1, text="CSV:").pack(side="left")
        self.csv_entry = tk.Entry(row1, textvariable=self.csv_path_var, width=90)
        self.csv_entry.pack(side="left", padx=8)
        tk.Button(row1, text="Seleccionar…", command=self.select_csv).pack(side="left")

        # --- Fila 2: opciones ---
        row2 = tk.Frame(self)
        row2.pack(fill="x", padx=10, pady=(0, 8))

        tk.Label(row2, text="Empezar desde (START_FROM):").pack(side="left")
        self.start_entry = tk.Entry(row2, textvariable=self.start_from_var, width=6)
        self.start_entry.pack(side="left", padx=8)

        tk.Checkbutton(
            row2,
            text="Modo manual (yo pulso Guardar)",
            variable=self.manual_mode_var
        ).pack(side="left", padx=10)

        self.start_btn = tk.Button(row2, text="Iniciar", command=self.start)
        self.start_btn.pack(side="left", padx=10)

        tk.Button(row2, text="Limpiar log", command=self.clear_log).pack(side="left")

        # --- Log ---
        self.text = tk.Text(self, wrap="word")
        self.text.pack(fill="both", expand=True, padx=10, pady=10)
        self._log("Selecciona un CSV, configura opciones y pulsa Iniciar.\n")

        self.after(100, self.flush_log_queue)

        # Cierre seguro
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def on_close(self):
        if self.worker_thread and self.worker_thread.is_alive():
            if not messagebox.askyesno("Salir", "El bot está en ejecución. ¿Quieres cerrar igualmente?"):
                return
        self.destroy()

    def select_csv(self):
        path = filedialog.askopenfilename(
            title="Selecciona el CSV",
            filetypes=[("CSV", "*.csv"), ("Todos", "*.*")]
        )
        if path:
            self.csv_path_var.set(path)

    def clear_log(self):
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")

    def _log(self, msg: str):
        self.text.configure(state="normal")
        self.text.insert("end", msg)
        self.text.see("end")
        self.text.configure(state="disabled")

    def flush_log_queue(self):
        try:
            while True:
                msg = self.log_queue.get_nowait()
                self._log(msg + ("" if msg.endswith("\n") else "\n"))
        except queue.Empty:
            pass
        self.after(100, self.flush_log_queue)

    def start(self):
        csv_path = self.csv_path_var.get().strip()
        if not csv_path:
            messagebox.showerror("Falta CSV", "Selecciona un archivo CSV antes de iniciar.")
            return

        try:
            start_from = int(self.start_from_var.get().strip() or "1")
            if start_from < 1:
                raise ValueError
        except ValueError:
            messagebox.showerror("START_FROM inválido", "Introduce un número entero >= 1.")
            return

        dry_run = bool(self.manual_mode_var.get())  # manual => no pulsa guardar

        self.start_btn.configure(state="disabled")
        self._log("\n--- INICIO ---\n")
        self._log(f"CSV: {csv_path}\n")
        self._log(f"START_FROM: {start_from}\n")
        self._log(f"MODO: {'MANUAL (tú guardas)' if dry_run else 'AUTOMÁTICO (bot guarda)'}\n\n")

        self.worker_thread = threading.Thread(
            target=self.worker,
            args=(csv_path, start_from, dry_run),
            daemon=True
        )
        self.worker_thread.start()

    def worker(self, csv_path: str, start_from: int, dry_run: bool):
        old_out, old_err = sys.stdout, sys.stderr
        sys.stdout = QueueWriter(self.log_queue)
        sys.stderr = QueueWriter(self.log_queue)

        try:
            run_bot(csv_path=csv_path, start_from=start_from, dry_run=dry_run)
            self.log_queue.put("\n--- FIN OK ---\n")
        except Exception:
            self.log_queue.put("\n--- ERROR ---\n")
            self.log_queue.put(traceback.format_exc())
        finally:
            sys.stdout, sys.stderr = old_out, old_err
            self.after(0, lambda: self.start_btn.configure(state="normal"))


if __name__ == "__main__":
    App().mainloop()