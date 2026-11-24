"""Double-click entry point for the independently implemented desktop app."""
import pathlib
import sys
import traceback

sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent))
if __name__=='__main__':
    try:
        from replica.app import main
        main()
    except Exception:
        if '--smoke' in sys.argv:
            sys.exit(1)
        import tkinter as tk
        from tkinter import messagebox
        root=tk.Tk(); root.withdraw()
        messagebox.showerror('启动失败',traceback.format_exc())
        root.destroy()
