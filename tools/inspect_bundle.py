"""Read PyInstaller CArchive without executing any bundled code."""
import hashlib, json, pathlib, struct, sys, zlib

source = pathlib.Path(sys.argv[1])
root = pathlib.Path(__file__).resolve().parents[1] / 'analysis'
root.mkdir(exist_ok=True)
data = source.read_bytes()
cookie = data.rfind(b'MEI\x0c\x0b\x0a\x0b\x0e')
magic, size, toc_offset, toc_size, version, lib = struct.unpack('!8sIIII64s', data[cookie:cookie+88])
base = cookie + 88 - size
offset = base + toc_offset
entries = []
while offset < base + toc_offset + toc_size:
    entry_size, pos, packed, unpacked, compressed, kind = struct.unpack('!IIIIBc', data[offset:offset+18])
    name = data[offset+18:offset+entry_size].split(b'\0')[0].decode('utf8', 'replace')
    entries.append(dict(name=name, offset=base+pos, packed=packed, unpacked=unpacked, compressed=compressed, kind=kind.decode()))
    offset += entry_size
metadata = dict(source=str(source), sha256=hashlib.sha256(data).hexdigest(), size=len(data), python=version, library=lib.split(b'\0')[0].decode(), entries=entries)
(root/'manifest.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding='utf8')
for entry in entries:
    name = entry['name']
    # Extract code archive and readable application resources, never execute them.
    selected = entry['kind'] in ('s', 'm', 'M', 'z') or name.lower().endswith(('.json','.html','.css','.js','.txt','.yaml','.yml','.ini','.qss','.png','.ico'))
    if not selected:
        continue
    dest = (root/'extracted'/name).resolve()
    if not dest.is_relative_to((root/'extracted').resolve()):
        raise ValueError('Unsafe archive path')
    payload = data[entry['offset']:entry['offset']+entry['packed']]
    if entry['compressed']:
        payload = zlib.decompress(payload)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(payload)
print(json.dumps({k:v for k,v in metadata.items() if k!='entries'},ensure_ascii=False,indent=2))
print('ENTRY COUNT',len(entries))
for entry in entries:
    if entry['kind'] in ('s','z') or not any(x in entry['name'].lower() for x in ('pyside','pyqt','numpy','pillow','pil/','libcrypto','libssl')):
        print(entry['kind'],entry['unpacked'],entry['name'])
