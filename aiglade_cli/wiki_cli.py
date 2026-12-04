"""aiglade wiki — 项目 wiki 的 CLI 薄适配。

所有命令都打本地 daemon 的 /projects/:id/wiki/*；CLI 不读数据库、不碰文件。
"""

from __future__ import annotations

import argparse
import sys
from urllib.parse import quote

from . import sh_client as client


def _common() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--project", help="项目 id / name / slug；不传用当前项目")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    return p


def _print_pages(pages: list[dict]) -> None:
    if not pages:
        print("没有页面")
        return
    print(f"{'slug':<28} {'type':<12} {'status':<10} {'rev':<4} title")
    for p in pages:
        print(f"{str(p.get('slug') or '')[:28]:<28} "
              f"{str(p.get('page_type') or '')[:12]:<12} "
              f"{str(p.get('status') or '')[:10]:<10} "
              f"{str(p.get('revision') or ''):<4} {p.get('title') or ''}")


def _print_hits(hits: list[dict]) -> None:
    if not hits:
        print("没有命中")
        return
    for h in hits:
        print(f"- {h.get('slug') or ''}  [{h.get('status') or ''}] "
              f"{h.get('title') or ''}")
        snippet = str(h.get("snippet") or "").strip()
        if snippet:
            print(f"  {snippet[:200]}")


def _read_body(args) -> str:
    if args.body is not None:
        return args.body
    if args.body_file:
        if args.body_file == "-":
            return sys.stdin.read()
        try:
            with open(args.body_file, encoding="utf-8") as fh:
                return fh.read()
        except (OSError, UnicodeError) as exc:
            raise client.DaemonError(f"读不到 --body-file：{exc}") from exc
    return ""


def cmd_projects(args) -> int:
    projects = client.list_projects()
    if args.json:
        client.print_json(projects)
        return 0
    for p in projects:
        print(f"{p.get('id') or ''}  {p.get('status') or '':<8} "
              f"{p.get('name') or ''}  [{p.get('project_type') or 'other'}]")
    return 0


def cmd_pages(args) -> int:
    pid = client.project_id(args.project)
    data = client.request("GET", f"/projects/{pid}/wiki/pages",
                          {"type": args.type, "status": args.status,
                           "limit": args.limit})
    if args.json:
        client.print_json(data)
    else:
        _print_pages(data.get("pages", []))
    return 0


def cmd_read(args) -> int:
    pid = client.project_id(args.project)
    data = client.request("GET", f"/projects/{pid}/wiki/pages/{quote(args.slug, safe='')}")
    if args.json:
        client.print_json(data)
        return 0
    page = data.get("page") or {}
    print(f"# {page.get('title') or ''}")
    print(f"{page.get('page_type') or ''} · {page.get('status') or ''} · "
          f"rev {page.get('revision') or ''} · {page.get('path') or ''}")
    print()
    print(page.get("body") or "")
    back = data.get("backlinks") or []
    out = data.get("outlinks") or []
    if out:
        print("\n出链: " + " · ".join(str(x.get("target") or "") for x in out))
    if back:
        print("反向链接: " + " · ".join(str(x.get("slug") or "") for x in back))
    return 0


def cmd_search(args) -> int:
    pid = client.project_id(args.project)
    data = client.request("GET", f"/projects/{pid}/wiki/search",
                          {"q": args.query, "limit": args.limit,
                           "include_draft": "1" if args.include_draft else None})
    if args.json:
        client.print_json(data)
    else:
        _print_hits(data.get("hits", []))
    return 0


def cmd_write(args) -> int:
    pid = client.project_id(args.project)
    # 只带用户显式给的字段；daemon 对 title/body/type/status/tags/sources 回退已有值（更新）或取默认值（新建）
    body = {"slug": args.slug}
    if args.title:
        body["title"] = args.title
    if args.type is not None:
        body["type"] = args.type
    if args.status is not None:
        body["status"] = args.status
    if args.body is not None or args.body_file:
        body["body"] = _read_body(args)
    if args.tags is not None:
        body["tags"] = [x.strip() for x in args.tags.split(",") if x.strip()]
    data = client.request("POST", f"/projects/{pid}/wiki/pages", body=body)
    if args.json:
        client.print_json(data)
    else:
        p = data.get("page") or {}
        print(f"✓ {p.get('slug') or ''} rev {p.get('revision') or ''} "
              f"[{p.get('status') or ''}]")
    return 0


def cmd_rebuild(args) -> int:
    pid = client.project_id(args.project)
    data = client.request("POST", f"/projects/{pid}/wiki/rebuild", body={})
    if args.json:
        client.print_json(data)
    else:
        print(f"✓ 重建完成：{data.get('pages', 0)} 页")
    return 0


def cmd_lint(args) -> int:
    pid = client.project_id(args.project)
    data = client.request("GET", f"/projects/{pid}/wiki/lint")
    if args.json:
        client.print_json(data)
        return 0
    counts = data.get("counts") or {}
    print(f"lint: {counts.get('total',0)} 项（error {counts.get('error',0)} / warn {counts.get('warn',0)}）")
    for issue in data.get("issues", []):
        print(f"- [{issue.get('severity','')}] {issue.get('kind','')} · {issue.get('slug','')} — {issue.get('message','')}")
    return 0


def cmd_inbox(args) -> int:
    pid = client.project_id(args.project)
    data = client.request("GET", f"/projects/{pid}/wiki/inbox",
                          {"status": args.status or "pending"})
    if args.json:
        client.print_json(data)
        return 0
    cands = data.get("candidates", [])
    if not cands:
        print("没有待审候选")
        return 0
    for c in cands:
        print(f"- {c.get('id') or ''}  [{c.get('kind') or ''}] "
              f"{c.get('title') or ''}  置信度 "
              f"{round(float(c.get('confidence') or 0) * 100)}%")
    return 0


def cmd_inbox_add(args) -> int:
    pid = client.project_id(args.project)
    body = {
        "kind": args.kind,
        "title": args.title,
        "body": _read_body(args),
        "confidence": args.confidence,
        "target_slug": args.target,
    }
    data = client.request("POST", f"/projects/{pid}/wiki/inbox", body=body)
    if args.json:
        client.print_json(data)
    else:
        c = data.get("candidate") or {}
        print(f"✓ 候选 {c.get('id') or ''} 已写入 inbox")
    return 0


def _inbox_action(args, action: str, body: dict) -> int:
    pid = client.project_id(args.project)
    data = client.request("POST", f"/projects/{pid}/wiki/inbox/{quote(args.id, safe='')}/{action}",
                          body=body)
    if args.json:
        client.print_json(data)
    else:
        print(f"✓ {action} {args.id}")
    return 0


def cmd_inbox_confirm(args) -> int:
    body = {"status": args.status} if args.status else {}
    return _inbox_action(args, "confirm", body)


def cmd_inbox_reject(args) -> int:
    return _inbox_action(args, "reject", {"reason": args.reason or ""})


def cmd_inbox_merge(args) -> int:
    return _inbox_action(args, "merge", {"target_slug": args.target})


def build_parser() -> argparse.ArgumentParser:
    common = _common()
    parser = argparse.ArgumentParser(prog="aiglade wiki", description="项目 wiki")
    sub = parser.add_subparsers(dest="sub", required=True)

    p = sub.add_parser("projects", parents=[common], help="列出项目")
    p.set_defaults(func=cmd_projects)

    p = sub.add_parser("pages", parents=[common], help="列出页面")
    p.add_argument("--type")
    p.add_argument("--status")
    p.add_argument("--limit", type=int, default=500)
    p.set_defaults(func=cmd_pages)

    p = sub.add_parser("read", parents=[common], help="读一页")
    p.add_argument("slug")
    p.set_defaults(func=cmd_read)

    p = sub.add_parser("search", parents=[common], help="全文搜索")
    p.add_argument("query")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--include-draft", action="store_true")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("write", parents=[common], help="新建/更新页面")
    p.add_argument("slug")
    p.add_argument("--title")
    p.add_argument("--type")
    p.add_argument("--status")
    p.add_argument("--body")
    p.add_argument("--body-file", help="正文文件；- 表示 stdin")
    p.add_argument("--tags")
    p.set_defaults(func=cmd_write)

    p = sub.add_parser("rebuild", parents=[common], help="以文件重建索引")
    p.set_defaults(func=cmd_rebuild)

    p = sub.add_parser("lint", parents=[common], help="死链/孤儿/无来源/过期/重复")
    p.set_defaults(func=cmd_lint)

    p = sub.add_parser("inbox", parents=[common], help="列出审核候选")
    p.add_argument("--status", default="pending")
    p.set_defaults(func=cmd_inbox)

    p = sub.add_parser("inbox-add", parents=[common], help="写一条候选到 inbox")
    p.add_argument("--title", required=True)
    p.add_argument("--kind", default="note")
    p.add_argument("--confidence", type=float, default=0)
    p.add_argument("--target", help="建议目标页 slug")
    body_group = p.add_mutually_exclusive_group(required=True)
    body_group.add_argument("--body")
    body_group.add_argument("--body-file")
    p.set_defaults(func=cmd_inbox_add)

    p = sub.add_parser("inbox-confirm", parents=[common], help="确认候选（写页面）")
    p.add_argument("id")
    p.add_argument("--status", choices=["draft", "review", "approved"])
    p.set_defaults(func=cmd_inbox_confirm)

    p = sub.add_parser("inbox-reject", parents=[common], help="拒绝候选")
    p.add_argument("id")
    p.add_argument("--reason")
    p.set_defaults(func=cmd_inbox_reject)

    p = sub.add_parser("inbox-merge", parents=[common], help="合并到已有页面")
    p.add_argument("id")
    p.add_argument("--target", required=True, help="目标页 slug")
    p.set_defaults(func=cmd_inbox_merge)

    return parser


def main(argv: list[str]) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except client.DaemonError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
