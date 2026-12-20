"""Prepare a verified, offline Windows payload after dotnet restore."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

base = Path(__file__).resolve().parent
build = base / 'build'
cache = Path(os.environ.get('CUTNOTE_CACHE', build / 'cache'))
cache.mkdir(exist_ok=True, parents=True)
build.mkdir(exist_ok=True)
stage = build / 'stage'
if stage.exists():
    if stage.is_symlink() or stage.resolve().parent != build.resolve():
        raise SystemExit("Unexpected staging location")
    shutil.rmtree(stage)
stage.mkdir()
runtime = stage / 'python'
media = stage / 'media'
media.mkdir()
def digest(f):
    with f.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()

def fetch(name, url, expected=None):
    path = cache / name
    if not path.exists():
        subprocess.run(['curl.exe', '-fLsS', '--retry', '2', url, '-o', str(path)], check=True)
    if expected and digest(path) != expected:
        raise SystemExit(f"Incorrect SHA-256 for {name}")
    return path

python = fetch('python.zip', 'https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip',
               '52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964')
ff = fetch('ffmpeg.zip', 'https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip',
           'b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd')
boot = fetch('WebView2Setup.exe', 'https://go.microsoft.com/fwlink/p/?LinkId=2124703')
subprocess.run([shutil.which('pwsh.exe') or 'powershell.exe','-NoProfile','-NonInteractive','-Command',
    "$s=Get-AuthenticodeSignature -LiteralPath $env:CUTNOTE_SETUP; "
    "if($s.Status -ne 'Valid' -or $s.SignerCertificate.GetNameInfo('SimpleName',$false) -ne 'Microsoft Corporation'){exit 1}"],
    check=True, env={**os.environ,'CUTNOTE_SETUP':str(boot)})
shutil.copy(boot, stage)
with zipfile.ZipFile(python) as z:
    z.extractall(runtime)
(runtime / 'python314._pth').write_text('python314.zip\n.\npackages\n', encoding='ascii')
with zipfile.ZipFile(ff) as z:
    for name in ['bin/ffmpeg.exe','bin/ffprobe.exe','LICENSE','README.txt']:
        with z.open('ffmpeg-9.1-essentials_build/'+name) as src, (media/Path(name).name).open('wb') as dst:
            shutil.copyfileobj(src, dst)
# Only Windows binary wheels whose hashes are in this build's lock file.
subprocess.run([sys.executable, '-m', 'pip', 'download', '--disable-pip-version-check',
    '--only-binary=:all:', '--platform','win_amd64','--abi','cp314','--python-version','3.14',
    '--require-hashes','--no-deps','-d',str(cache),'-r',str(base/'requirements.txt')],check=True)
expected = {s.split('sha256:')[1] for s in (base/'requirements.txt').read_text().splitlines() if s.strip()}
for wheel in cache.glob('*.whl'):
    checksum = digest(wheel)
    if checksum in expected:
        with zipfile.ZipFile(wheel) as z:
            z.extractall(runtime/'packages')
        expected.remove(checksum)
if expected:
    raise SystemExit("Missing locked wheels")
shutil.copytree(base/'app', stage/'app', ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
shutil.copytree(base.parent/'engine', stage/'app'/'engine', ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
for name in ['LICENSE','NOTICE.md']:
    shutil.copy(base.parent/name,stage/'app')
nuget = Path(os.environ.get('NUGET_PACKAGES', Path.home()/'.nuget'/'packages'))
web = nuget/'microsoft.web.webview2'/'1.0.4402.50'
for name in ['LICENSE.txt','NOTICE.txt']:
    shutil.copy(web/name,stage/('WebView2-'+name))
sdk = Path(shutil.which('dotnet')).parent
for name in ['LICENSE.txt','ThirdPartyNotices.txt']:
    shutil.copy(sdk/name,stage/('dotnet-'+name))
shutil.copy(base/'README.md',stage/'Windows.md')
files = {}
with zipfile.ZipFile(build/'payload.zip','w',zipfile.ZIP_DEFLATED,compresslevel=5) as z:
    for path in sorted(stage.rglob('*')):
        if path.is_file():
            rel = path.relative_to(stage).as_posix()
            if path.suffix.lower() in {'.mp4','.mov','.mkv','.log','.env','.pem','.key'}:
                raise SystemExit(f"Unexpected file {rel}")
            files[rel] = digest(path)
            z.write(path, rel)
(build/'files.json').write_bytes(json.dumps(files,sort_keys=True).encode())
print(f"Prepared {len(files)} files.")
