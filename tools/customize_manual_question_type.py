"""Patch only the PyInstaller entry script, retaining every other stored member."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import marshal
import pathlib
import struct
import sys
import types
import unittest
import zlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'restored/秒阅AI阅卷V2.11-原版运行包/秒阅AI阅卷V2.11.exe'
DESTINATION = ROOT / 'customized/秒阅AI阅卷V2.11-手动题型版/秒阅AI阅卷V2.11.exe'
EXPECTED_SHA = '2fdab1ffbd0d38e6bc81b9ad4b4cbaf7c85f11ae48ee416019dc7c6c28b2eb7f'
MAGIC = b'MEI\x0c\x0b\x0a\x0b\x0e'

PATCH = '''
def _install_manual_question_type(window_module):
    cls = window_module.MainWindow
    if getattr(cls, '_manual_question_type_installed', False):
        return
    original_load = cls._load_tab1_params

    def manual_dropdown(self):
        # The entry remains editable; no history or subject suggestions are shown.
        self.question_type_option.configure(values=[])

    def load_manual(self):
        original_load(self)
        self.question_type_option.configure(values=[])
        self.question_type_option.set('')

    cls._update_question_type_dropdown = manual_dropdown
    cls._load_tab1_params = load_manual
    cls._manual_question_type_installed = True

if __name__ == '__main__':
    import main_window
    _install_manual_question_type(main_window)
    import marshal
    exec(marshal.loads(ORIGINAL_MAIN_BYTES), globals(), globals())
'''


def read_archive(data):
    cookie_at = data.rfind(MAGIC)
    if cookie_at < 0 or cookie_at + 88 != len(data):
        raise ValueError('Unsupported archive layout; source must remain untouched.')
    cookie = struct.unpack('!8sIIII64s', data[cookie_at:])
    _, package_size, toc_offset, toc_size, version, library = cookie
    base = len(data) - package_size
    position = base + toc_offset
    entries = []
    while position < base + toc_offset + toc_size:
        length, offset, packed, unpacked, compressed, kind = struct.unpack('!IIIIBc', data[position:position+18])
        raw_name = data[position+18:position+length]
        name = raw_name.split(b'\0')[0].decode('utf8')
        entries.append(dict(name=name, offset=offset, packed=packed, unpacked=unpacked,
                            compressed=compressed, kind=kind, length=length, raw_name=raw_name))
        position += length
    if position != cookie_at:
        raise ValueError('Archive table is not complete.')
    return base, cookie, entries


def compile_patch(original_main):
    if sys.version_info[:2] != (3, 14) or importlib.util.MAGIC_NUMBER != b'\x2b\x0e\x0d\x0a':
        raise RuntimeError('Use the matching official CPython 3.14 build interpreter.')
    # Keep original entry semantics (activation, providers, logging) as their original code object.
    text = PATCH.replace('ORIGINAL_MAIN_BYTES', repr(original_main))
    return compile(text, 'manual_question_type_bootstrap.py', 'exec')


def customize():
    data = SOURCE.read_bytes()
    if hashlib.sha256(data).hexdigest() != EXPECTED_SHA:
        raise ValueError('Original runtime identity changed; refusing to patch.')
    base, cookie, entries = read_archive(data)
    main = next(e for e in entries if e['name'] == 'main' and e['kind'] == b's')
    original_packed = data[base+main['offset']:base+main['offset']+main['packed']]
    original_main = zlib.decompress(original_packed) if main['compressed'] else original_packed
    compiled = marshal.dumps(compile_patch(original_main))
    replacement = zlib.compress(compiled, 9) if main['compressed'] else compiled
    delta = len(replacement) - main['packed']
    _, package_size, toc_offset, toc_size, version, library = cookie
    start, end = base+main['offset'], base+main['offset']+main['packed']
    payload = data[base:start] + replacement + data[end:base+toc_offset]
    table = bytearray()
    for entry in entries:
        offset = entry['offset'] + (delta if entry['offset'] >= main['offset']+main['packed'] else 0)
        packed, unpacked = entry['packed'], entry['unpacked']
        if entry['name'] == 'main':
            packed, unpacked = len(replacement), len(compiled)
        table.extend(struct.pack('!IIIIBc', entry['length'], offset, packed, unpacked,
                                 entry['compressed'], entry['kind']))
        table.extend(entry['raw_name'])
    if len(table) != toc_size:
        raise ValueError('Unexpected archive table change.')
    patched = data[:base] + payload + table + struct.pack('!8sIIII64s', MAGIC,
                package_size+delta, toc_offset+delta, toc_size, version, library)
    after_base, after_cookie, after_entries = read_archive(patched)
    changes = []
    for before, after in zip(entries, after_entries, strict=True):
        assert before['name'] == after['name']
        left = data[base+before['offset']:base+before['offset']+before['packed']]
        right = patched[after_base+after['offset']:after_base+after['offset']+after['packed']]
        if left != right:
            changes.append(before['name'])
    assert changes == ['main'], changes
    assert patched[:base] == data[:base]
    DESTINATION.parent.mkdir(parents=True, exist_ok=True)
    if DESTINATION.exists() and DESTINATION.read_bytes() != patched:
        raise FileExistsError('Customized destination already exists with other bytes.')
    DESTINATION.write_bytes(patched)
    report = dict(original=str(SOURCE), customized=str(DESTINATION), original_sha256=EXPECTED_SHA,
        customized_sha256=hashlib.sha256(patched).hexdigest(), original_bytes=len(data),
        customized_bytes=len(patched), python='3.14', changed_members=changes,
        unchanged_members=len(entries)-1, bootloader_prefix_identical=True,
        original_main_preserved_inside_bootstrap=True,
        behavior='Startup question type empty; editable; no presets/history; subject changes preserve manual text.')
    audit=ROOT/'analysis/manual-question-type'
    audit.mkdir(exist_ok=True)
    (audit/'patch-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(report,ensure_ascii=False,indent=2))


class ManualQuestionTypeTests(unittest.TestCase):
    def fresh_class(self):
        class Entry:
            def __init__(self): self.value='old'; self.values=['preset']
            def configure(self, **kwargs): self.values=kwargs['values']
            def set(self, text): self.value=text
        class Window:
            def __init__(self): self.question_type_option=Entry()
            def _load_tab1_params(self):
                self.other_settings='restored'
                self._update_question_type_dropdown()
                self.question_type_option.set('old saved question')
            def _update_question_type_dropdown(self):
                self.question_type_option.configure(values=['preset','history'])
        namespace={'__name__':'patch_tests'}
        exec(compile(PATCH,'patch-test','exec'),namespace)
        namespace['_install_manual_question_type'](types.SimpleNamespace(MainWindow=Window))
        return Window

    def test_startup_is_empty_and_has_no_presets(self):
        w=self.fresh_class()();w._load_tab1_params()
        self.assertEqual(w.question_type_option.value,'')
        self.assertEqual(w.question_type_option.values,[])
        self.assertEqual(w.other_settings,'restored')

    def test_subject_refresh_preserves_manual_text(self):
        w=self.fresh_class()();w.question_type_option.set('自定义题型')
        w._update_question_type_dropdown()
        self.assertEqual(w.question_type_option.value,'自定义题型')
        self.assertEqual(w.question_type_option.values,[])


if __name__=='__main__':
    if '--test' in sys.argv:
        unittest.main(argv=[sys.argv[0]],verbosity=2)
    else:
        customize()
