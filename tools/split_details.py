"""把 details.js 拆成按 ID 的小文件，内容哈希命名，前端按需加载。

用法（在 fetch_posts.py / split_payload.py / fetch_drive_links.py 重建 details.js 之后运行）：
    python tools/split_details.py

输出：
    data/details/index.js          window.SSOST_DETAIL_FILES = {"1405":"a3f2b1c9", ...}
    data/details/{id}.{hash}.js    window.SSOST_DETAIL_ONE = {"1405": {...}}

设计要点：
- 文件名带内容哈希：详情内容变了 → 哈希变 → 新文件名 → 浏览器自动取新内容，破缓存。
- 每次运行先写完全部新文件与索引 index.js，全部成功后再删除不在新索引里的旧
  {id}.{hash}.js；中途失败时旧文件与旧索引仍完整可用，不会留下半套数据。
- details.js 原文件不动，作为加载失败时的兜底。
- 幂等：内容没变时新文件名与旧文件名相同，git 不会产生差异。
"""

import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DETAILS_PATH = ROOT / "data" / "details.js"
OUT_DIR = ROOT / "data" / "details"
PREFIX = "window.SSOST_DETAILS="
INDEX_PREFIX = "window.SSOST_DETAIL_FILES="
ONE_PREFIX = "window.SSOST_DETAIL_ONE="
OLD_PATTERN = re.compile(r"^\d+\.[0-9a-f]{8}\.js$")


def dumps(obj: dict) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def main() -> int:
    if not DETAILS_PATH.exists():
        print("details.js 不存在，跳过拆分")
        return 1

    raw = DETAILS_PATH.read_text(encoding="utf-8")
    if not raw.startswith(PREFIX):
        print("details.js 格式异常（缺少前缀），跳过拆分")
        return 1
    try:
        details = json.loads(raw[len(PREFIX):].rstrip().rstrip(";"))
    except json.JSONDecodeError as exc:
        print(f"details.js 解析失败：{exc}，跳过拆分")
        return 1

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # 先把新文件全部写完、再写索引：旧索引此刻仍指向旧文件，中途失败不会坏站
    mapping: dict[str, str] = {}
    total_bytes = 0
    written: set[str] = set()
    for pid, detail in details.items():
        pid = str(pid)
        if not pid:
            continue
        payload = dumps({pid: detail})
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:8]
        name = f"{pid}.{digest}.js"
        content = ONE_PREFIX + payload + ";\n"
        (OUT_DIR / name).write_text(content, encoding="utf-8", newline="\n")
        written.add(name)
        mapping[pid] = digest
        total_bytes += len(content.encode("utf-8"))

    index_content = INDEX_PREFIX + dumps(mapping) + ";\n"
    (OUT_DIR / "index.js").write_text(index_content, encoding="utf-8", newline="\n")
    index_bytes = len(index_content.encode("utf-8"))

    # 新文件与索引都已就绪，再清理上一轮遗留、且不在本次索引里的旧哈希小文件
    stale = [
        p for p in OUT_DIR.iterdir()
        if p.is_file() and OLD_PATTERN.match(p.name) and p.name not in written
    ]
    removed = 0
    for p in stale:
        p.unlink()
        removed += 1

    print(f"拆分完成：{len(mapping)} 张专辑 → {len(mapping)} 个小文件")
    print(f"  清理旧文件 {removed} 个")
    print(f"  小文件总计 {total_bytes / 1024:.1f} KB，单张平均 {total_bytes / max(len(mapping), 1) / 1024:.2f} KB")
    print(f"  索引 index.js {index_bytes / 1024:.1f} KB（gzip 后更小）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
