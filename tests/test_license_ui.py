"""Actual hidden Tk widgets: no model requests, screen input or user settings."""
import gc
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace
import unittest

from replica.app import App
from replica.core import AppStore


class LicenseUITests(unittest.TestCase):
    def test_machine_code_remains_visible_after_dialog_callback_returns(self):
        with tempfile.TemporaryDirectory() as directory:
            root=tk.Tk();root.withdraw()
            app=App(root,AppStore(Path(directory)),smoke=True,
                    license_client=SimpleNamespace(machine_code='A'*64))
            try:
                app.open_license();root.update_idletasks();gc.collect()
                def descendants(widget):
                    for child in widget.winfo_children():
                        yield child
                        yield from descendants(child)
                machine_fields=[w for w in descendants(app.license_window)
                                if isinstance(w,ttk.Entry) and str(w.cget('state'))=='readonly']
                self.assertEqual(len(machine_fields),1)
                self.assertEqual(machine_fields[0].get(),'A'*64)
            finally:
                app.close()


if __name__=='__main__': unittest.main()
