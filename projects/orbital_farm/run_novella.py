"""《轨道第 7 生态舱》一键中长篇试跑（Architect → Writer → Curator → Editor）。

运行：
    uv run python projects/orbital_farm/run_novella.py --chapters 1
    uv run python projects/orbital_farm/run_novella.py
    uv run python projects/orbital_farm/run_novella.py --dry-run   # 不调用模型，预览 Architect Prompt
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from engine.config import settings
from engine.novella.pipeline import run_novella
from engine.novella.prompts import build_architect_prompt
from projects.orbital_farm.setting import load_setting

OUTPUT_ROOT = PROJECT_ROOT / "output"


def _create_run_dir() -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    name = f"orbital_farm_{stamp}"
    suffix = 1
    while (OUTPUT_ROOT / name).exists():
        name = f"orbital_farm_{stamp}-{suffix}"
        suffix += 1
    run_dir = OUTPUT_ROOT / name
    run_dir.mkdir(parents=True)
    return run_dir


async def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="轨道第7生态舱 · 轻量中长篇试跑")
    parser.add_argument("--chapters", type=int, default=None, help="覆盖设定中的章节数（例如 1 只试写首章）")
    parser.add_argument("--words-per-chapter", type=int, default=None, help="覆盖每章目标字数")
    parser.add_argument("--max-revisions", type=int, default=1, help="Editor 打回后的最大重写次数")
    parser.add_argument("--output", type=str, default=None, help="输出目录（默认 output/orbital_farm_时间戳）")
    parser.add_argument("--dry-run", action="store_true", help="不调用模型，只打印 Architect Prompt 预览")
    args = parser.parse_args()

    setting = load_setting()
    chapters = args.chapters or setting.total_chapters
    words = args.words_per_chapter or setting.words_per_chapter

    if args.dry_run:
        print(build_architect_prompt(setting, total_chapters=chapters, words_per_chapter=words))
        return

    if not settings.has_model_credentials:
        raise SystemExit("未配置模型 API key（DEEPSEEK_API_KEY / NOVEL_API_KEY）")

    out_dir = Path(args.output) if args.output else _create_run_dir()
    print(
        f"开始试跑《{setting.title}》：{chapters} 章 × 约 {words} 字，模型 {settings.model_name}",
        flush=True,
    )

    def progress(message: str) -> None:
        print(message, flush=True)

    result = await run_novella(
        setting,
        output_dir=out_dir,
        chapters=chapters,
        words_per_chapter=words,
        config=settings,
        max_revisions=args.max_revisions,
        progress=progress,
    )

    print()
    print(f"完成：《{result.title}》 共 {len(result.chapters)} 章 / {result.meta['total_chars']} 字")
    for artifact in result.chapters:
        print(
            f"  第{artifact.chapter_no}章《{artifact.title}》 "
            f"{artifact.word_count} 字，稿次 {artifact.attempts}，"
            f"记忆 {len(artifact.memory.facts)} 条，"
            f"Editor={'通过' if artifact.review.passed else '带问题保留'}"
        )
    print(f"产物目录：{result.output_dir}")


if __name__ == "__main__":
    asyncio.run(main())
