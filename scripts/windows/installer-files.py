"""Generate NSIS includes for this build. Only registered program files are uninstalled."""
import os
import sys
import zipfile
from pathlib import Path

stage = Path(sys.argv[1]).resolve(strict=True)
package = stage / 'package'
site = package / 'runtime/Lib/site-packages'
assert (package / 'Edith.exe').is_file() and (package / 'runtime/python.exe').is_file()
size = longest = count = 0
folders = []
with zipfile.ZipFile(stage/'payload.zip', 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=4) as archive, \
     (stage/'remove.nsh').open('w', encoding='utf-8-sig') as rem:
    for base, children, files in os.walk(package):
        d = Path(base)
        children[:] = sorted(c for c in children if c != '__pycache__'
                             and not (d == site and c == 'bin'))
        assert d.resolve(strict=True).is_relative_to(package)
        folder = '\\' + str(d.relative_to(package)).replace('$','$$') if d != package else ''
        folders.append(folder)
        for f in sorted(files):
            p = d/f
            if p.suffix.lower() in {'.pyc', '.pyo', '.pdb'}:
                continue
            if p.is_symlink() or p.suffix.lower() in {'.gguf','.safetensors','.db','.sqlite','.sqlite3'}:
                raise RuntimeError(p)
            if f in {'.env','google-desktop-client.json','google-desktop-account.json'}:
                raise RuntimeError(p)
            if f == 'direct_url.json' and 'file:' in p.read_text(encoding='utf8'):
                raise RuntimeError(p)
            rel = str(p.relative_to(package))
            longest = max(longest,len(rel))
            size += p.stat().st_size
            count += 1
            quoted = rel.replace('$','$$')
            archive.write(p, rel)
            if count % 10000 == 0:
                print(count, 'files packed', flush=True)
            if rel != 'Edith.exe':
                print('Delete "$INSTDIR\\' + quoted + '"', file=rem)
    for folder in reversed(folders):
        if folder:
            print(f'RMDir "$INSTDIR{folder}"', file=rem)
(stage/'sizes.nsh').write_text(f'!define INSTALLED_KIB {(size+1023)//1024}\n!define MAX_DEST {min(115,256-longest)}\n',encoding='ascii')
print(count, size, longest)
