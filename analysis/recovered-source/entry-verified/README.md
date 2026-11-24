# 原版启动入口恢复结果

本目录 main.py 按原版入口字节码逐句恢复，不是独立客户端的替代实现。

输入：analysis/extracted/main，1957 字节的原版入口 marshal 代码对象。
验证解释器：CPython 3.14.0。只使用 compile，不导入或执行恢复后的程序。

verification.json 记录 18 个字段全部相等，包括指令、常量、名称、变量、标志、异常表、行号表、栈大小、参数计数、闭包变量、代码名称与文件名；同时保存输入与恢复源码的 SHA256。

这证明本入口在上述编译结构上与原代码对象一致；不意味着原注释、空白形式或所有业务源码已恢复。入口依赖 customtkinter、config、single_instance、main_window、llm_ocr.providers 和 custom_dialog。缺少这些依赖时，此文件不能作为完整独立软件交付。

原版激活模块未修改。本目录不提供绕过原版激活的实现。
