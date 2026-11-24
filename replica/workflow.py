"""Continuous screen workflow; UI and tests inject callbacks, no Tk calls here."""
from __future__ import annotations

from pathlib import Path
import uuid

from .platform import capture_region, fill_and_submit, image_fingerprint, wait_for_new_page


def _wait_running(stop_event, run_gate):
    while not run_gate.wait(.1):
        if stop_event.is_set():
            raise InterruptedError('任务已停止')
    if stop_event.is_set():
        raise InterruptedError('任务已停止')


def screen_batch(service, platform_config, count, capture_dir, stop_event, run_gate, on_result, on_status, *, authorize=None):
    """Grade -> persist via acknowledged callback -> verify screen -> submit -> verify page.

    `on_result(result, image_path)` must save the record or raise. This prevents
    submission when persistence fails. Source screen identity is checked again
    after the model responds so a user switching students cannot fill stale scores.
    """
    platform_config.validate()
    if isinstance(count,bool) or not isinstance(count,int) or not 1<=count<=10000:
        raise ValueError('屏幕批改份数应为 1–10000 的整数')
    directory=Path(capture_dir)
    directory.mkdir(parents=True,exist_ok=True)
    for index in range(count):
        _wait_running(stop_event,run_gate)
        on_status(f'屏幕批改 {index+1}/{count} · 截图并请求评分')
        image=capture_region(platform_config.answer_region)
        identity=image_fingerprint(image)
        path=directory/f'screen-{uuid.uuid4().hex}.png'
        image.save(path,'PNG')
        result=service.grade(image_path=str(path),stop_event=stop_event)
        _wait_running(stop_event,run_gate)
        on_result(result,str(path))
        _wait_running(stop_event,run_gate)
        if image_fingerprint(capture_region(platform_config.answer_region))!=identity:
            raise RuntimeError('评分期间答题页面发生变化，当前分数已保存但未提交；请核对学生后再继续')
        on_status(f'屏幕批改 {index+1}/{count} · 填分并提交')
        if authorize is None:
            fill_and_submit(result['score'],platform_config,stop_event)
        else:
            fill_and_submit(result['score'],platform_config,stop_event,authorize=authorize)
        on_status(f'屏幕批改 {index+1}/{count} · 等待页面变化并稳定')
        wait_for_new_page(platform_config.answer_region,identity,stop_event,timeout=20)
        on_status(f'屏幕批改 {index+1}/{count} · 已观察到页面变化，目标平台是否收分仍需核对')
    return count
