"""把 details.js 拆成按 ID 的小文件，内容哈希命名，前端按需加载。

用法（在 fetch_drive_links.py 之后运行）：
    python tools/split_details.py

输出：
    data/details/index.js          window.SSOST_DETAIL_FILES = {"1405":"a3f2b1c9", ...}
    data/details/{id}.{hash}.js    window.SSOST_DETAIL_ONE = {"1405": {...}}

设计要点：
- 文件名带内容哈希：详情内容变了 → 哈希变 → 新文件名 → 浏览器自动取新内容，破缓存。
- 每次运行先删除旧的 {id}.{hash}.js，再写新的，避免残留旧文件。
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
    # 清理上一轮生成的带哈希小文件（保留 index.js 与其他文件）
    removed = 0
    for p in OUT_DIR.iterdir():
        if p.is_file() and OLD_PATTERN.match(p.name):
            p.unlink()
            removed += 1

    mapping: dict[str, str] = {}
    total_bytes = 0
    for pid, detail in details.items():
        pid = str(pid)
        if not pid:
            continue
        payload = dumps({pid: detail})
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:8]
        name = f"{pid}.{digest}.js"
        (OUT_DIR / name).write_text(ONE_PREFIX + payload + ";\n", encoding="utf-8")
        mapping[pid] = digest
        total_bytes += len((ONE_PREFIX + payload + ";\n").encode("utf-8"))

    (OUT_DIR / "index.js").write_text(
        INDEX_PREFIX + dumps(mapping) + ";\n", encoding="utf-8"
    )
    index_bytes = len((INDEX_PREFIX + dumps(mapping) + ";\n").encode("utf-8"))

    print(f"拆分完成：{len(mapping)} 张专辑 → {len(mapping)} 个小文件")
    print(f"  清理旧文件 {removed} 个")
    print(f"  小文件总计 {total_bytes / 1024:.1f} KB，单张平均 {total_bytes / max(len(mapping), 1) / 1024:.2f} KB")
    print(f"  索引 index.js {index_bytes / 1024:.1f} KB（gzip 后更小）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
