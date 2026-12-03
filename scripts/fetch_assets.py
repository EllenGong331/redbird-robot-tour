#!/usr/bin/env python3
"""Fetch the pinned upstream map files without relicensing or vendoring them."""
import argparse
import hashlib
from pathlib import Path
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
MAP_COMMIT = 'd41dbeb742ce6fca964ef39da4ee96ce6cba6502'
ASSETS = {
    'public/maps/world.json': '70a546f30618ed375da51bdbce8ae9b98d0b85af6b435594905ae1fbaa94ce66',
    'public/maps/floor-west-f6.png': 'aa5b38840ab1fc37ae834948ebbd91ccf4ceb9f462688c1a8dc329535eea430d',
}


def fetch(root):
    for name, expected in ASSETS.items():
        target = root / 'maps/USTValley' / name
        if target.exists():
            if hashlib.sha256(target.read_bytes()).hexdigest() != expected:
                raise SystemExit(f'Refusing to overwrite modified asset: {target}')
            print('Verified:', name)
            continue
        url = f'https://raw.githubusercontent.com/JStone2934/USTValley/{MAP_COMMIT}/{name}'
        request = urllib.request.Request(url, headers={'User-Agent': 'redbird-robot-tour-setup'})
        with urllib.request.urlopen(request, timeout=90) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != expected:
            raise SystemExit(f'SHA-256 mismatch: {name}')
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as temporary:
            temporary.write(data)
            temp_path = Path(temporary.name)
        try:
            temp_path.replace(target)
        finally:
            temp_path.unlink(missing_ok=True)
        print('Downloaded and verified:', name)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT, help='Destination project root')
    args = parser.parse_args()
    fetch(args.root.resolve())
