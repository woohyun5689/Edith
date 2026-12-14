"""Prepare an isolated, relocatable x64 release. Inputs are created by build-release.ps1."""
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile
import json

repo = Path(__file__).resolve().parents[2]
stage = Path(sys.argv[1]).resolve(strict=True)
python = stage / 'tools/python/cpython-3.12.13-windows-x86_64-none'
package = stage / 'package'
runtime = package / 'runtime'
site = runtime / 'Lib/site-packages'
assert site.is_dir() and python.is_dir() and not stage.is_relative_to(repo)
assert not (runtime / 'python.exe').exists(), 'Use a fresh staging directory'
for name in ['DLLs', 'Lib', 'tcl']:
    shutil.copytree(python / name, runtime / name, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns('site-packages', '__pycache__', '*.pyc', '*.pdb'))
for name in ['python.exe', 'pythonw.exe', 'python3.dll', 'python312.dll',
             'vcruntime140.dll', 'vcruntime140_1.dll', 'LICENSE.txt']:
    shutil.copy2(python / name, runtime / name)
(runtime / 'python312._pth').write_text(
    "Lib\nDLLs\n.\nLib\\site-packages\n..\\src\nimport site\n", encoding='ascii')
wheel, = (stage / 'tools/wheels').glob('openjarvis_rust-*-cp312-cp312-win_amd64.whl')
with zipfile.ZipFile(wheel) as z:
    assert all((site / name).resolve().is_relative_to(site) for name in z.namelist())
    z.extractall(site)
version = json.loads((repo / 'frontend/src-tauri/tauri.conf.json').read_text(encoding='utf8'))['version']
info = site / f'OpenJarvis-{version}.dist-info'
info.mkdir()
(info / 'METADATA').write_text(
    f'Metadata-Version: 2.1\nName: OpenJarvis\nVersion: {version}\nLicense: Apache-2.0\n', encoding='ascii')
(info / 'WHEEL').write_text(
    'Wheel-Version: 1.0\nGenerator: Edith\nRoot-Is-Purelib: true\nTag: py3-none-any\n', encoding='ascii')
paths = subprocess.check_output(['git', 'ls-files', '-z', '--', 'src/openjarvis', 'pyproject.toml',
                                 'LICENSE'], cwd=repo).decode('utf8').split('\0')
for name in filter(None, paths):
    src = repo / name
    assert src.resolve().is_relative_to(repo) and src.is_file() and not src.is_symlink()
    target = package / name
    target.parent.mkdir(exist_ok=True, parents=True)
    shutil.copyfile(src, target)
shutil.copy2(stage / 'tools/runtime.txt', package / 'dependencies.txt')
print('Runtime ready', version, 'files from Git', len(paths)-1)
