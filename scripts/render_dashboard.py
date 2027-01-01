"""Build both dashboard pages from one frozen run. The CLI is read-only."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
FRONT = Path("work/frontend/usd-liquidity-monitor")
FIELDS = {
    "DASHBOARD_DATA": "dashboard",
    "ANALYSIS_DATA": "analysis",
    "INVESTMENT_FACTS": "investment_facts",
    "RESEARCH_REVIEW": "research_review",
    "DAILY_BRIEF": "daily_brief",
}


def _js(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False).replace("<", "\\u003c")


def build_pages(run: Path) -> dict[Path, bytes]:
    """Read the archived template, chart library, application and published bundle only."""
    bundle = json.loads((run / "bundle.json").read_text(encoding="utf-8"))
    if bundle["run_id"] != run.name or bundle["analysis"]["meta"].get("status") != "published":
        raise ValueError("看板与运行编号不一致或分析尚未通过校验")
    front = run / FRONT
    template = (front / "index.html").read_text(encoding="utf-8")
    css = (front / "styles.css").read_text(encoding="utf-8")
    scripts = {name: (front / name).read_text(encoding="utf-8") for name in ("chart.min.js", "app.js")}
    if not all(text.strip() for text in (css, *scripts.values())):
        raise ValueError("看板缺少样式或脚本")

    def embed(html, pattern, replacement, name):
        result, count = re.subn(pattern, lambda _: replacement, html)
        if count != 1:
            raise ValueError(f"看板模板需要且只能包含一个 {name} 入口，实际有 {count} 个")
        return result

    def script_tag(name):
        return r"""<script\s+src=["'](?:\./)?""" + re.escape(name) + r"""(?:\?[^"']*)?["']\s*>\s*</script>"""

    page = embed(template, r"""<link[^>]+href=["'](?:\./)?styles\.css(?:\?[^"']*)?["'][^>]*>""",
                 "<style>" + css + "</style>", "styles.css")
    for name, source in scripts.items():
        page = embed(page, script_tag(name), "<script>" + source.replace("</script", r"<\/script") + "</script>", name)

    # The server adds local-only GEX when it serves current_bundle.json.
    # The portable copy contains only the whitelisted fields of the public bundle.
    run_id = "window.DASHBOARD_RUN_ID=" + _js(bundle["run_id"]) + ";"
    data = run_id + "window.STANDALONE_REPORT=true;" + "".join(
        f"window.{name}={_js(bundle[key])};" for name, key in FIELDS.items()
    )

    def html(payload):
        return embed(page, script_tag("data.js"), "<script>" + payload + "</script>", "data.js").encode("utf-8")

    return {FRONT / "data.js": data.encode("utf-8"),
            Path("dashboard.html"): html(data),
            Path("dashboard.local.html"): html(run_id)}


def render_dashboard(run: Path) -> None:
    """Only the pipeline writes pages, before it seals the run."""
    if (run / "manifest.json").exists():
        raise ValueError("不得改写已归档的看板")
    for path, content in build_pages(run).items():
        (run / path).write_bytes(content)


def verify_current(output: Path) -> str:
    pointer = json.loads((output / "current.json").read_text(encoding="utf-8"))
    run = output / pointer["directory"]
    manifest = (run / "manifest.json").read_bytes()
    if run.name != pointer["run_id"] or hashlib.sha256(manifest).hexdigest() != pointer["manifest_sha256"]:
        raise ValueError("当前运行和归档清单不一致")
    metadata = json.loads(manifest)
    if metadata["run_id"] != run.name:
        raise ValueError("归档清单与运行编号不一致")
    files = metadata["files"]
    for path in [Path("bundle.json"), *(FRONT / name for name in ("index.html", "styles.css", "app.js", "chart.min.js"))]:
        if hashlib.sha256((run / path).read_bytes()).hexdigest() != files[str(path)]:
            raise ValueError(f"看板输入与发布清单不一致：{path}")
    for path, expected in build_pages(run).items():
        if expected != (run / path).read_bytes() or hashlib.sha256(expected).hexdigest() != files[str(path)]:
            raise ValueError(f"看板重建结果与发布文件或清单不一致：{path}")
    return run.name


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="只读重建并核对当前发布的两份看板及其数据")
    parser.add_argument("--check", required=True, action="store_true")
    parser.parse_args()
    print("看板可逐字节重建，发布哈希核对通过", verify_current(ROOT / "output"))
