#!/usr/bin/env python3
"""Build a credential-free, relocatable Ubuntu x86_64 release and archives."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import zipfile

ROOT=Path(__file__).resolve().parents[1]
IGNORED={'.git','node_modules','__pycache__','.venv','.packaging-venv','runtime','outputs','.DS_Store'}


def ignored(directory,names):
    return [n for n in names if n in IGNORED or n.startswith('.env') or n.endswith(('.pyc','.log'))]


def release_files(stage):
    return sorted(p for p in stage.rglob('*') if p.is_file()
                  and not any(part in IGNORED for part in p.relative_to(stage).parts)
                  and not p.name.endswith('.pyc'))


def assemble(stage):
    if stage.exists():raise SystemExit('目标目录已存在，避免覆盖；请选择新的 --output，或只运行 --archive-only。')
    stage.mkdir(parents=True)
    for pattern in ['*.py','*.sh','requirements*.txt']:
        for path in ROOT.glob(pattern):shutil.copy2(path,stage/path.name)
    if (ROOT/'.gitignore').exists():shutil.copy2(ROOT/'.gitignore',stage/'.gitignore')
    shutil.copy2(ROOT/'README.md',stage/'README_开发说明.md')
    shutil.copy2(ROOT/'docs/MIGRATION.md',stage/'README.md')
    shutil.copy2(ROOT/'docs/THIRD_PARTY_NOTICES.md',stage/'THIRD_PARTY_NOTICES.md')
    for name in ['robot','models','exhibits','routes','platform','maps','vendor','scripts','docs']:
        source=ROOT/name
        if source.exists():shutil.copytree(source,stage/name,ignore=ignored,symlinks=False)
    # Vendor the complete Three.js distribution, including its own source/license.
    if not (stage/'platform/vendor/three').exists():
        shutil.copytree((ROOT/'maps/USTValley/node_modules/three').resolve(),stage/'platform/vendor/three')
    # Do not copy a virtual environment: its executable paths refer to the old machine.
    shutil.copytree(Path(sys.base_prefix).resolve(),stage/'python-runtime',symlinks=True,
                    ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    shutil.copy2(ROOT/'docs/PYTHON_STANDALONE_LICENSES.txt',stage/'python-runtime/PYTHON_STANDALONE_LICENSES.txt')
    metadata={'release':'redbird-tour-linux-x86_64','python':sys.version.split()[0],
              'target':'Ubuntu desktop 22.04/24.04+, Linux x86_64',
              'map_repository':'https://github.com/JStone2934/USTValley',
              'chat_demo_repository':'https://github.com/deepseek-ai/chat-demo',
              'robot_repository':'https://github.com/Astribot-Dev/astribot_descriptions',
              'excludes':['API Key','recordings','camera images','conversation logs','original virtual environment']}
    for name,path in [('map_commit',ROOT/'maps/USTValley'),('chat_demo_commit',ROOT/'vendor/chat-demo')]:
        metadata[name]=subprocess.check_output(['git','-C',str(path),'rev-parse','HEAD'],text=True).strip()
    (stage/'BUILD_INFO.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2)+'\n')
    env=stage/'.packaging-venv'
    python=stage/'python-runtime/bin/python3.13'
    subprocess.run([str(python),'-I','-m','venv',str(env)],check=True)
    subprocess.run([str(env/'bin/python'),'-I','-m','pip','download','--only-binary=:all:',
                    '--dest',str(stage/'wheelhouse'),'-r',str(stage/'requirements-lock.txt')],check=True)
    for script in stage.glob('*.sh'):script.chmod(0o755)
    print('已收集源码、地图、机器人、运行时和离线依赖：',stage,flush=True)


def archive(stage):
    manifest=stage/'SHA256SUMS.txt'
    entries=[]
    for path in release_files(stage):
        if path==manifest:continue
        entries.append(hashlib.sha256(path.read_bytes()).hexdigest()+'  '+path.relative_to(stage).as_posix())
    manifest.write_text('\n'.join(entries)+'\n')
    paths=release_files(stage)
    tarpath=stage.with_suffix('.tar.gz');zippath=stage.with_suffix('.zip')
    with tarfile.open(tarpath,'w:gz',compresslevel=5,dereference=False) as output:
        for path in paths:output.add(path,arcname=str(Path(stage.name)/path.relative_to(stage)),recursive=False)
    with zipfile.ZipFile(zippath,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=5) as output:
        for path in paths:output.write(path,str(Path(stage.name)/path.relative_to(stage)))
    checks=[]
    for path in [tarpath,zippath]:
        digest=hashlib.sha256(path.read_bytes()).hexdigest()
        checks.append(digest+'  '+path.name)
        print(path,'size:',round(path.stat().st_size/1024**2,1),'MiB',flush=True)
    (stage.parent/'ARCHIVE_SHA256SUMS.txt').write_text('\n'.join(checks)+'\n')


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--archive-only',action='store_true');parser.add_argument('--assemble-only',action='store_true')
    args=parser.parse_args();destination=args.output.resolve()
    if not args.archive_only:assemble(destination)
    if not args.assemble_only:archive(destination)
