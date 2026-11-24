"""
秒阅 SnapRead — 程序入口
直接运行此文件即可启动应用
"""

import sys
import traceback

try:
    import customtkinter as ctk
    import config
    import single_instance
    from main_window import MainWindow


    ctk.set_appearance_mode(config.APPEARANCE_MODE)
    ctk.set_default_color_theme(config.COLOR_THEME)


    if __name__ == "__main__":

        if not single_instance.check_single_instance():
            sys.exit(0)




        try:
            from llm_ocr import providers as _providers
            _providers.reconcile_builtin_models()
        except Exception:
            pass

        app = MainWindow()
        app.mainloop()

except Exception:


    err_msg = traceback.format_exc()
    try:
        import os
        import config as _cfg
        _log_dir = _cfg.get_user_data_dir()
        with open(os.path.join(_log_dir, "error.log"), "a", encoding="utf-8") as f:
            f.write(f"\n[启动失败]\n{err_msg}")
    except Exception:
        pass

    import custom_dialog as mb
    mb.showerror("启动失败", f"程序启动时发生错误：\n\n{err_msg}")
