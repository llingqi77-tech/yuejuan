"""Local operator launcher; server secrets never live beside the buyer executable."""
import os
from pathlib import Path
import subprocess
import sys
import tkinter as tk
from tkinter import messagebox,ttk
import webbrowser
import json
from urllib.parse import urlsplit
import requests
from license_server.cli import initialize
from license_server.settings import Settings


def main():
    state=Path(os.environ.get('LOCALAPPDATA',str(Path.home())))/'AIGradingSeller'
    environment_file=(Path(sys.executable).parent if getattr(sys,'frozen',False) else Path(__file__).parent)/'seller_environment.json'
    if environment_file.exists():
        state=Path(json.loads(environment_file.read_text(encoding='utf8'))['state_directory']).resolve()
    settings_path=state/'server-settings.json'
    root=tk.Tk();root.title('卖家控制台 · 本机开发环境');root.geometry('660x460')
    body=ttk.Frame(root,padding=24);body.pack(fill='both',expand=True)
    status=tk.StringVar(value='本机授权服务 · 尚未检查')
    ttk.Label(body,text='卖家授权管理',font=('Microsoft YaHei UI',20,'bold')).pack(anchor='w')
    ttk.Label(body,text='此控制台用于本机演练；买家远程激活需先部署 HTTPS 授权服务器。',wraplength=600).pack(anchor='w',pady=10)
    ttk.Label(body,textvariable=status,wraplength=600).pack(anchor='w',pady=10)
    ttk.Label(body,text='管理员账号').pack(anchor='w');username=tk.StringVar(value='seller');ttk.Entry(body,textvariable=username).pack(fill='x')
    ttk.Label(body,text='首次初始化密码（至少12字符；已有配置无需输入）').pack(anchor='w',pady=(10,0))
    password=tk.StringVar();ttk.Entry(body,textvariable=password,show='●').pack(fill='x')
    process=None
    def setup():
        try:
            initialize(state,username.get().strip(),password.get())
            password.set('');status.set('初始化完成，密钥已保存在本机。请启动服务。')
        except Exception as exc: messagebox.showerror('初始化',str(exc),parent=root)
    def start():
        nonlocal process
        try:
            cfg=Settings.from_file(settings_path)
            if cfg.production: raise ValueError('此控制台只启动本机演练服务；正式配置请按部署说明操作')
            try:
                with requests.Session() as session:
                    session.trust_env=False
                    reply=session.get(cfg.public_origin+'/health',timeout=1)
                    if reply.status_code==200:
                        status.set('本机服务已在运行：'+cfg.public_origin);return
            except requests.RequestException: pass
            if getattr(sys,'frozen',False):
                command=[str(Path(sys.executable).parent/'授权服务.exe')]
            else:
                command=[sys.executable,'-m','license_server']
            command+=['serve','--settings',str(settings_path)]
            command+=['--port',str(urlsplit(cfg.public_origin).port or 8765)]
            log=state/'server.log'
            with log.open('a',encoding='utf8') as handle:
                process=subprocess.Popen(command,cwd=str(Path(__file__).resolve().parents[1]),
                    stdout=handle,stderr=handle,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            status.set('服务启动中：'+cfg.public_origin+'；若打不开后台，请查看本机 server.log。')
        except Exception as exc: messagebox.showerror('启动服务',str(exc),parent=root)
    def open_admin():
        try: webbrowser.open(Settings.from_file(settings_path).public_origin+'/admin/login')
        except Exception as exc: messagebox.showerror('打开后台',str(exc),parent=root)
    def open_state():
        state.mkdir(parents=True,exist_ok=True);os.startfile(state)
    row=ttk.Frame(body);row.pack(fill='x',pady=20)
    for text,command in [('首次初始化',setup),('启动服务',start),('打开卖家后台',open_admin),('打开本机数据目录',open_state)]:
        ttk.Button(row,text=text,command=command).pack(side='left',padx=(0,6))
    ttk.Label(body,text='关闭控制台不会关闭授权服务。初始化不会覆盖已有密钥或重置买家授权。\n备份 server-settings.json 与数据库；不要把它们发给买家。',wraplength=600).pack(anchor='w')
    if '--smoke' in sys.argv:
        root.after(400,root.destroy)
    root.mainloop()


if __name__=='__main__': main()
