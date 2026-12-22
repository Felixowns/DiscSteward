"""Review window for sorting a movie rip: check or fix every name, then apply."""
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from .autosort import leave_alone
from .desktop import open_file
from .jellyfin import FOLDERS, apply_plan, length, make_plan, rip_groups

FILM = 'The film'


class MovieWindow(tk.Toplevel):
    def __init__(self, parent, folder, library, ffprobe, records=()):
        super().__init__(parent)
        self.title('Sort a movie rip for Jellyfin'); self.geometry('1120x620')
        self.folder, self.library, self.plan, self.rows = folder, library, None, []
        self.events = queue.Queue()
        self.film, self.year, self.status = tk.StringVar(), tk.StringVar(), tk.StringVar(
            value='Measuring the files and looking up the film…')
        top = ttk.Frame(self, padding=12); top.pack(fill='x')
        ttk.Label(top, text='Title:').pack(side='left')
        ttk.Entry(top, textvariable=self.film, width=50).pack(side='left', padx=8)
        ttk.Label(top, text='Year:').pack(side='left')
        ttk.Entry(top, textvariable=self.year, width=6).pack(side='left', padx=8)
        self.apply_button = ttk.Button(top, text='Move into library', command=self.apply, state='disabled')
        self.apply_button.pack(side='right')
        ttk.Label(self, textvariable=self.status, wraplength=1080, padding=(12, 0)).pack(fill='x')
        holder = ttk.Frame(self, padding=12); holder.pack(fill='both', expand=True)
        canvas = tk.Canvas(holder, highlightthickness=0)
        bar = ttk.Scrollbar(holder, orient='vertical', command=canvas.yview)
        bar.pack(side='right', fill='y'); canvas.pack(side='left', fill='both', expand=True)
        canvas.configure(yscrollcommand=bar.set)
        self.table = ttk.Frame(canvas); canvas.create_window((0, 0), window=self.table, anchor='nw')
        self.table.bind('<Configure>', lambda _: canvas.configure(scrollregion=canvas.bbox('all')))

        def work():
            try:
                files = [f for group in rip_groups(folder).values() for f in group] or sorted(folder.glob('*.mkv'))
                leave_alone(folder, '', files)  # The watcher must not move files under this review.
                self.events.put(make_plan(folder, files, ffprobe, records, folder.name))
            except Exception as error: self.events.put(error)
        threading.Thread(target=work, daemon=True).start()
        self.after(100, self.poll)

    def poll(self):
        try: result = self.events.get_nowait()
        except queue.Empty: self.after(100, self.poll); return
        if isinstance(result, Exception): self.status.set(f'Could not read this folder: {result}'); return
        self.plan = result
        self.film.set(result.title); self.year.set(result.year or '')
        self.status.set(' '.join(result.problems) or
                        f'Identified: {result.evidence}. Check the names, then move them into the library.')
        for column, text in enumerate(('File', 'Length', 'Goes in', 'Name')):
            ttk.Label(self.table, text=text).grid(row=0, column=column, sticky='w', padx=4)
        for number, rip in enumerate(sorted(result.rips, key=lambda r: r.number), 1):
            kind, name = tk.StringVar(value=rip.folder or FILM), tk.StringVar(value=rip.name)
            ttk.Label(self.table, text=rip.path.name).grid(row=number, column=0, sticky='w', padx=4, pady=2)
            ttk.Label(self.table, text=length(rip.seconds)).grid(row=number, column=1, sticky='w', padx=4)
            ttk.Combobox(self.table, textvariable=kind, values=[FILM] + FOLDERS, state='readonly',
                         width=18).grid(row=number, column=2, padx=4)
            ttk.Entry(self.table, textvariable=name, width=44).grid(row=number, column=3, padx=4)
            ttk.Button(self.table, text='Play', command=lambda p=rip.path: open_file(p)).grid(row=number, column=4)
            self.rows.append((rip, kind, name))
        self.apply_button.config(state='normal' if self.rows else 'disabled')

    def apply(self):
        if not self.library.get().strip():
            messagebox.showerror('Library folder needed', 'Choose the Jellyfin movie library folder on the main page first.',
                                 parent=self); return
        for rip, kind, name in self.rows:
            rip.folder = '' if kind.get() == FILM else kind.get(); rip.name = name.get()
        self.plan.title = self.film.get().strip()
        self.plan.year = int(self.year.get()) if self.year.get().strip().isdigit() else None
        try: moves = apply_plan(self.plan, self.library.get().strip())
        except (OSError, ValueError) as error: messagebox.showerror('Nothing was moved', str(error), parent=self); return
        messagebox.showinfo('Sorted', f'Moved {len(moves)} files into "{self.plan.folder_name}".', parent=self)
        self.destroy()
