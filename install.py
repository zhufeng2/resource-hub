#!/usr/bin/env python3
"""Install the optional MCP workflow instructions; credentials stay on the service."""
import argparse
from datetime import datetime
import os
from pathlib import Path
import shutil
import tempfile

NAMES = ('resource-hub',)


def main():
    default = Path(os.environ.get('CODEX_HOME', str(Path.home() / '.codex'))) / 'skills'
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--skills-dir', type=Path, default=default,
                        help='Skill directory (default: $CODEX_HOME/skills or ~/.codex/skills)')
    parser.add_argument('--update', action='store_true', help='Back up existing skills before updating')
    args = parser.parse_args()
    source = Path(__file__).resolve().parent / 'skills'
    destination = args.skills_dir.expanduser().resolve()
    for name in NAMES:
        src = (source / name).resolve()
        if not (src / 'SKILL.md').is_file():
            parser.error(f'Missing source skill: {name}')
        target = destination / name
        if target.is_symlink():
            parser.error(f'Refusing to replace symlink: {target}')
        resolved_target = target.resolve()
        if resolved_target == src or src in resolved_target.parents or resolved_target in src.parents:
            parser.error(f'Destination overlaps source skill directory: {target}')
        if target.exists() and not args.update:
            parser.error(f'{target} exists. Use --update to back it up and update.')
        if target.exists() and not target.is_dir():
            parser.error(f'Target is not a directory: {target}')
    destination.mkdir(parents=True, exist_ok=True)
    backup = None
    existing = [name for name in NAMES if (destination / name).exists()]
    if existing:
        parent = destination.parent / 'skill-backups'
        parent.mkdir(parents=True, exist_ok=True)
        backup = Path(tempfile.mkdtemp(prefix=datetime.now().strftime('%Y%m%d-%H%M%S-'), dir=parent))
        for name in existing:
            shutil.copytree(destination / name, backup / name)
        print(f'Backup: {backup}')
    ignore = shutil.ignore_patterns('__pycache__', '*.pyc', '.DS_Store', '.cache',
        'node_modules', '.env*', 'credentials.json', 'config.json', '*.sqlite*', '*.db', '*.mcp.key')
    for name in NAMES:
        target = destination / name
        stage_root = Path(tempfile.mkdtemp(prefix=f'.{name}-stage-', dir=destination))
        staged = stage_root / name
        previous = None
        swapped = False
        try:
            shutil.copytree(source / name, staged, ignore=ignore)
            if target.exists():
                previous = destination / f'.{name}-previous-{stage_root.name}'
                target.rename(previous)
            try:
                staged.rename(target)
                swapped = True
            except Exception:
                if previous and previous.exists() and not target.exists():
                    previous.rename(target)
                raise
        finally:
            shutil.rmtree(stage_root, ignore_errors=True)
            if swapped and previous and previous.exists():
                shutil.rmtree(previous, ignore_errors=True)
        print(f'Installed: {destination / name}')
    print('Open a new chat to load the skill. Connect Resource Hub MCP; bind Quark in your website profile.')


if __name__ == '__main__':
    main()
