"""Pack only public static files. Staging changes require an external driver."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

PUBLIC = {'.html', '.js', '.mjs', '.css', '.json', '.geojson', '.svg', '.ico',
          '.png', '.jpg', '.jpeg', '.webp', '.avif', '.woff', '.woff2', '.txt'}

def require(ok, message):
    if not ok:
        raise ValueError(message)

def build(out):
    files = [Path('index.html')]
    for root in (Path('assets'), Path('releases')):
        require(root.is_dir() and not root.is_symlink(), f'缺少可发布目录 {root}')
        for path in sorted(root.rglob('*')):
            require(not path.is_symlink(), f'不能打包软链接 {path}')
            require(all(not part.startswith('.') for part in path.parts), f'不能打包隐藏路径 {path}')
            if not path.is_dir():
                files.append(path)
    for path in files:
        require(path.is_file() and not path.is_symlink() and path.suffix.lower() in PUBLIC,
                f'缺少入口或存在非公开资源 {path}')
    manifests = list(Path('releases').glob('*/manifest.json'))
    require(manifests, '缺少版本清单')
    for path in manifests:
        data = json.loads(path.read_text(encoding='utf-8'))
        require(data.get('releaseId') == path.parent.name, '版本与路径不一致')
        covered = {p['name'] for p in data['periods'] if p['status'] == 'covered'}
        require({'商朝','西周'} <= covered, '商朝与西周必须同时存在')
    with zipfile.ZipFile(out, 'x', zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            entry = zipfile.ZipInfo(path.as_posix(),date_time=(1980,1,1,0,0,0))
            archive.writestr(entry, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    print('artifact',sha256(out.read_bytes()).hexdigest(),len(files),'files')

def stage(action):
    require(os.getenv('HARNESS_ENVIRONMENT') == 'staging','仅支持独立预发布环境')
    driver = Path(os.environ.get('HISTORY_STAGING_DRIVER',''))
    require(driver.is_absolute() and driver.is_file() and os.access(driver, os.X_OK)
            and not driver.resolve().is_relative_to(Path.cwd().resolve()),
            '需要由外部受保护的流水线提供 HISTORY_STAGING_DRIVER')
    require(os.environ.get('HARNESS_RELEASE_ID') and os.environ.get('HARNESS_DIGEST'), '缺少候选版本')
    if action != 'rollback':
        require(sha256(Path(os.environ['HARNESS_ARTIFACT']).read_bytes()).hexdigest() ==
                os.environ['HARNESS_DIGEST'], '候选版本已变化')
    return subprocess.run([str(driver),action], check=False).returncode

if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['build','deploy','verify','observe','rollback'])
    action=parser.parse_args().action
    try:
        if action == 'build':
            build(Path(os.environ['HARNESS_ARTIFACT']))
        else:
            sys.exit(stage(action))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f'BLOCKED {action} — {exc}',file=sys.stderr)
        sys.exit(2)
