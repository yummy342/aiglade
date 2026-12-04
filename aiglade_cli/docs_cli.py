"""aiglade docs — 文档登记册与资料完备的 CLI 薄适配。

所有命令都打本地 daemon 的 /projects/:id/docs 与 /completeness；CLI 不读数据库。
"""

from __future__ import annotations

import argparse
import json
import sys
from urllib.parse import quote

from . import sh_client as client


def _common() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--project", help="项目 id / name / slug；不传用当前项目")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    return p


def cmd_list(args) -> int:
    pid = client.project_id(args.project)
    data = client.request("GET", f"/projects/{pid}/docs",
                          {"status": args.status, "type": args.type, "q": args.q})
    if args.json:
        client.print_json(data)
        return 0
    docs = data.get("docs", [])
    if not docs:
        print("没有文档")
        return 0
    print(f"{'编号':<20} {'类型':<12} {'版本':<4} {'状态':<10} 标题")
    for d in docs:
        print(f"{str(d.get('doc_no') or '-')[:20]:<20} "
              f"{str(d.get('doc_type') or '')[:12]:<12} "
              f"{str(d.get('revision') or ''):<4} "
              f"{str(d.get('status') or '')[:10]:<10} {d.get('title') or ''}")
    return 0


def cmd_register(args) -> int:
    pid = client.project_id(args.project)
    sources = []
    if args.sources:
        try:
            sources = json.loads(args.sources)
        except ValueError as exc:
            raise client.DaemonError(f"--sources 不是合法 JSON：{exc}") from exc
    body = {"path": args.path, "sources": sources}
    if args.type is not None:
        body["doc_type"] = args.type
    if args.title:
        body["title"] = args.title
    if args.status is not None:
        body["status"] = args.status
    data = client.request("POST", f"/projects/{pid}/docs", body=body)
    if args.json:
        client.print_json(data)
    else:
        d = data.get("doc") or {}
        print(f"✓ {d.get('doc_no') or ''} rev {d.get('revision') or ''} "
              f"[{d.get('status') or ''}]")
    return 0


def cmd_versions(args) -> int:
    pid = client.project_id(args.project)
    data = client.request("GET", f"/projects/{pid}/docs/{quote(args.id, safe='')}/versions")
    if args.json:
        client.print_json(data)
        return 0
    for v in data.get("versions", []):
        print(f"rev {v.get('revision') or ''}  {v.get('status') or ''}  "
              f"{v.get('change_note') or ''}  {v.get('created_at') or ''}")
    return 0


def cmd_set_status(args) -> int:
    pid = client.project_id(args.project)
    data = client.request("PATCH", f"/projects/{pid}/docs/{quote(args.id, safe='')}",
                          body={"status": args.status})
    if args.json:
        client.print_json(data)
    else:
        d = data.get("doc") or {}
        print(f"✓ {d.get('doc_no') or ''} → {d.get('status') or ''}")
    return 0


def cmd_completeness(args) -> int:
    pid = client.project_id(args.project)
    data = client.request("GET", f"/projects/{pid}/completeness")
    if args.json:
        client.print_json(data)
        return 0
    print(f"资料完备：{data.get('score', 0)}%  ({data.get('project_type','')})")
    if data.get("note"):
        print(data["note"])
    for item in data.get("items", []):
        print(f"- {item.get('label') or '':<12} {item.get('status') or '':<10} "
              f"{round(float(item.get('score') or 0) * 100):>3}%  "
              f"{item.get('doc_no') or ''} {item.get('title') or ''}")
    return 0


def cmd_templates(args) -> int:
    pid = client.project_id(args.project)
    types = [x.strip() for x in (args.types or "").split(",") if x.strip()]
    data = client.request("POST", f"/projects/{pid}/completeness/templates",
                          body={"doc_types": types})
    if args.json:
        client.print_json(data)
    else:
        created = data.get("created", [])
        print(f"✓ 生成 {len(created)} 份模板")
        for c in created:
            print(f"- {c.get('doc_type') or ''} → {c.get('doc_no') or ''} / "
                  f"{c.get('page_slug') or ''}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    common = _common()
    parser = argparse.ArgumentParser(prog="aiglade docs", description="文档登记册与资料完备")
    sub = parser.add_subparsers(dest="sub", required=True)

    p = sub.add_parser("list", parents=[common], help="列出文档")
    p.add_argument("--status")
    p.add_argument("--type")
    p.add_argument("--q")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("register", parents=[common], help="登记/更新文档")
    p.add_argument("--path", required=True)
    p.add_argument("--type")
    p.add_argument("--title")
    p.add_argument("--status")
    p.add_argument("--sources", help="JSON 数组，例如 '[{\"type\":\"session\",\"id\":\"s1\"}]'")
    p.set_defaults(func=cmd_register)

    p = sub.add_parser("versions", parents=[common], help="版本历史")
    p.add_argument("id")
    p.set_defaults(func=cmd_versions)

    p = sub.add_parser("set-status", parents=[common], help="改状态")
    p.add_argument("id")
    p.add_argument("--status", required=True,
                   choices=["draft", "review", "approved", "superseded", "archived"])
    p.set_defaults(func=cmd_set_status)

    p = sub.add_parser("completeness", parents=[common], help="资料完备度")
    p.set_defaults(func=cmd_completeness)

    p = sub.add_parser("templates", parents=[common], help="为缺失文档生成模板")
    p.add_argument("--types", help="逗号分隔，例如 requirement,design；不传生成全部缺失")
    p.set_defaults(func=cmd_templates)

    return parser


def main(argv: list[str]) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except client.DaemonError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
