import os, re

for root, dirs, fnames in os.walk('.'):
    for fname in fnames:
        if not fname.endswith('.py'):
            continue
        fpath = os.path.join(root, fname)
        try:
            with open(fpath, 'r') as f:
                content = f.read()
        except Exception:
            continue
        uses = set()
        if re.search(r'\bDict\[', content):
            uses.add('Dict')
        if re.search(r'\bList\[', content):
            uses.add('List')
        if re.search(r'\bTuple\[', content):
            uses.add('Tuple')
        if re.search(r'\bOptional\[', content):
            uses.add('Optional')
        if not uses:
            continue
        imported = set()
        for m in re.finditer(r'from typing import (.+)', content):
            for name in m.group(1).split(','):
                imported.add(name.strip())
        missing = uses - imported
        if missing:
            print(f'{fpath}: missing {sorted(missing)} (imported: {sorted(imported) if imported else "none"})')
