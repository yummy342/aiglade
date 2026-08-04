"""Agent Frontmatter 批量迁移 — 为 263 个 Agent 添加工具/项目/隐私声明
用法: python migrate_agents.py [--dry-run] [--dir ~/.claude/agents]
"""

import sys, re, os
from pathlib import Path

# ── 分类 → 默认配置 ──
CATEGORY_DEFAULTS = {
    "engineering": {
        "tools": "Bash, Read, Write, Mermaid, Search",
        "project": "rd-cli",
        "privacy": "redacted",
    },
    "academic": {
        "tools": "Search, Mermaid, Read, Write",
        "project": "rd-cli",
        "privacy": "redacted",
    },
    "marketing": {
        "tools": "Search, search_leads, send_email, optimize_geo, Read, Write",
        "project": "leads",
        "privacy": "redacted",
    },
    "sales": {
        "tools": "search_leads, send_email, Read",
        "project": "leads",
        "privacy": "redacted",
    },
    "product": {
        "tools": "Read, Write, Search, Mermaid",
        "project": "rd-cli",
        "privacy": "redacted",
    },
    "design": {
        "tools": "Read, Write, Mermaid",
        "project": "rd-cli",
        "privacy": "redacted",
    },
    "testing": {
        "tools": "Bash, Read, Write",
        "project": "rd-cli",
        "privacy": "redacted",
    },
    "security": {
        "tools": "Bash, Read, Write",
        "project": "rd-cli",
        "privacy": "local",
    },
    "strategy": {
        "tools": "Read, Write, Search",
        "project": "rd-cli",
        "privacy": "redacted",
    },
    "project": {
        "tools": "Read, Write, Search",
        "project": "rd-cli",
        "privacy": "redacted",
    },
    "game": {
        "tools": "Read, Write, Mermaid, Bash",
        "project": "rd-cli",
        "privacy": "redacted",
    },
    "finance": {
        "tools": "Read, Write, Search",
        "project": "rd-cli",
        "privacy": "local",
    },
    "healthcare": {
        "tools": "Search, Read, Write",
        "project": "rd-cli",
        "privacy": "local",
    },
    "legal": {
        "tools": "Read, Write, Search",
        "project": "rd-cli",
        "privacy": "local",
    },
    "general": {
        "tools": "Read, Write, Search",
        "project": "rd-cli",
        "privacy": "redacted",
    },
}

_FM_RE = re.compile(r'^---\s*\n(.*?)\n---\s*\n?', re.DOTALL)
_OLD_CATEGORIES = {
    "academic", "design", "engineering", "finance", "game",
    "healthcare", "legal", "marketing", "product", "project",
    "sales", "security", "strategy", "testing",
}


def guess_category(filename: str) -> str:
    name = filename.lower()
    cats = list(_OLD_CATEGORIES)
    for c in cats:
        if name.startswith(c) or c in name:
            return c
    return "general"


def parse_frontmatter(content: str) -> tuple[dict, str]:
    m = _FM_RE.match(content)
    if not m:
        return {}, content
    fm_text = m.group(1)
    body = content[m.end():]
    fm = {}
    for line in fm_text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        kv = re.match(r'^([A-Za-z_][A-Za-z0-9_-]*)\s*:\s*(.*)', line)
        if not kv:
            continue
        key, raw = kv.group(1), kv.group(2).strip()
        if not raw:
            continue
        if (raw.startswith('"') and raw.endswith('"')) or (raw.startswith("'") and raw.endswith("'")):
            raw = raw[1:-1]
        fm[key] = raw
    return fm, body


def build_frontmatter(name: str, existing_fm: dict, category: str) -> str:
    defaults = CATEGORY_DEFAULTS.get(category, CATEGORY_DEFAULTS["general"])
    fm = {}

    # Preserve existing fields
    fm["name"] = existing_fm.get("name", name)
    fm["description"] = existing_fm.get("description", "")
    if existing_fm.get("color"): fm["color"] = existing_fm["color"]
    if existing_fm.get("emoji"): fm["emoji"] = existing_fm["emoji"]
    if existing_fm.get("vibe"): fm["vibe"] = existing_fm["vibe"]

    # Add new fields (only if not already present)
    fm["tools"] = existing_fm.get("tools", defaults["tools"])
    fm["project"] = existing_fm.get("project", defaults["project"])
    fm["privacy"] = existing_fm.get("privacy", defaults["privacy"])
    fm["model"] = existing_fm.get("model", "auto")

    # Build YAML
    lines = ["---"]
    for key in ["name", "description", "color", "emoji", "vibe", "tools", "project", "privacy", "model"]:
        if key in fm and fm[key]:
            val = fm[key]
            if isinstance(val, list):
                val = ", ".join(val)
            lines.append(f"{key}: {val}")
    lines.append("---\n")
    return "\n".join(lines)


def migrate_file(filepath: Path, dry_run: bool = False) -> tuple[str, bool]:
    """Migrate a single agent file. Returns (name, modified)."""
    name = filepath.stem
    raw = filepath.read_text(encoding="utf-8")
    existing_fm, body = parse_frontmatter(raw)
    category = guess_category(filepath.stem)

    # Check if migration needed
    needs_migration = (
        "tools" not in existing_fm or
        "project" not in existing_fm or
        "privacy" not in existing_fm
    )

    if not needs_migration:
        return name, False

    new_fm = build_frontmatter(name, existing_fm, category)
    new_content = new_fm + "\n" + body

    if not dry_run:
        # Backup original
        backup = filepath.with_suffix(".md.bak")
        if not backup.exists():
            filepath.rename(backup)
            filepath.write_text(new_content, encoding="utf-8")
        else:
            filepath.write_text(new_content, encoding="utf-8")

    return name, True


def main():
    dry_run = "--dry-run" in sys.argv
    agents_dir = None
    for i, arg in enumerate(sys.argv):
        if arg == "--dir" and i + 1 < len(sys.argv):
            agents_dir = sys.argv[i + 1]

    if agents_dir:
        d = Path(agents_dir)
    else:
        d = Path.home() / ".claude" / "agents"

    if not d.exists():
        print(f"目录不存在: {d}")
        sys.exit(1)

    files = sorted(d.glob("*.md"))
    print(f"扫描 {len(files)} 个 Agent 文件...")
    if dry_run:
        print("(DRY RUN — 不实际修改文件)\n")

    migrated = 0
    skipped = 0
    details = []

    for f in files:
        try:
            name, mod = migrate_file(f, dry_run=dry_run)
            cat = guess_category(f.stem)
            if mod:
                migrated += 1
                defaults = CATEGORY_DEFAULTS.get(cat, {})
                details.append(f"  ✅ {name} ({cat}) → tools={defaults.get('tools','?')}, project={defaults.get('project','?')}")
            else:
                skipped += 1
        except Exception as e:
            print(f"  ❌ {f.stem}: {e}", file=sys.stderr)

    print(f"\n迁移完成: {migrated} 个已更新, {skipped} 个已跳过 (已有完整 frontmatter)")
    if details:
        print(f"\n更新详情:")
        for d in details[:15]:
            print(d)
        if len(details) > 15:
            print(f"  ... 和其他 {len(details) - 15} 个")

    if dry_run:
        print(f"\n⚠️ 这是 DRY RUN。使用 python migrate_agents.py 实际执行迁移。")


if __name__ == "__main__":
    main()
