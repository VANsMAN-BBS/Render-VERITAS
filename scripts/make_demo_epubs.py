"""Create two synthetic EPUBs for the end-to-end demonstration.

The generated books are test data only. They contain no copyrighted text and
do not represent a real translation or a real audit finding.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from tests.epub_factory import DocumentSpec, write_epub, xhtml  # noqa: E402


def make_demo_epubs(output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    source_path = output_dir / "demo_source.epub"
    target_path = output_dir / "demo_target.epub"
    source_docs = [
        DocumentSpec(
            "s1",
            "Text/ch1.xhtml",
            "Chapter One: The Lantern",
            xhtml(
                "Chapter One: The Lantern",
                "<section><h1>Chapter One: The Lantern</h1>"
                "<p>Mara carried the lantern to the old bridge and counted 17 steps.</p>"
                "<p>She promised to return before dawn.</p>"
                "</section>",
            ),
        ),
        DocumentSpec(
            "s2",
            "Text/ch2.xhtml",
            "Chapter Two: The River",
            xhtml(
                "Chapter Two: The River",
                "<section><h1>Chapter Two: The River</h1>"
                "<p>The river was quiet, but the ferryman remembered the storm of 1842."
                '<a href="#note1" epub:type="noteref">1</a></p>'
                "<figure><img src=\"Images/river.png\" alt=\"A river at night\"/>"
                "<figcaption>Illustration: the river at night.</figcaption></figure>"
                '<aside epub:type="footnote" id="note1"><p>Local records give the year as 1842.</p></aside>'
                "</section>",
            ),
        ),
    ]
    target_docs = [
        DocumentSpec(
            "t1",
            "Text/ch1.xhtml",
            "第一章：灯笼",
            xhtml(
                "第一章：灯笼",
                "<section><h1>第一章：灯笼</h1>"
                "<p>玛拉提着灯笼走上旧桥，数了 17 级台阶。</p>"
                "<p>她答应天亮前回来。</p>"
                "</section>",
                language="zh",
            ),
        ),
        DocumentSpec(
            "t2",
            "Text/ch2.xhtml",
            "第二章：河流",
            xhtml(
                "第二章：河流",
                "<section><h1>第二章：河流</h1>"
                "<p>河面很安静，但摆渡人记得 1842 年的风暴。"
                '<a href="#note1" epub:type="noteref">1</a></p>'
                '<figure><img src="Images/river.png" alt="夜晚的河流"/>'
                "<figcaption>插图：夜晚的河流。</figcaption></figure>"
                '<aside epub:type="footnote" id="note1"><p>地方档案记载的年份是 1842 年。</p></aside>'
                "</section>",
                language="zh",
            ),
        ),
    ]
    write_epub(
        source_path,
        title="The Lantern",
        language="en",
        authors=["Demo Author"],
        publisher="Demo Press",
        documents=source_docs,
    )
    write_epub(
        target_path,
        title="灯笼",
        language="zh",
        authors=["Demo Translator"],
        publisher="Demo Press",
        documents=target_docs,
    )
    return source_path, target_path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default=str(ROOT / "workspace" / "demo_epubs"))
    args = parser.parse_args()
    source, target = make_demo_epubs(Path(args.output))
    print(source)
    print(target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
