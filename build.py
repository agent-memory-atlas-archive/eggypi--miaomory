# /// script
# requires-python = ">=3.10"
# dependencies = ["beautifulsoup4>=4.12,<5", "markdown-it-py>=4,<5", "pillow>=11,<14"]
# ///
"""Build the project reader from a local checkout of eggypi/miaomory."""
import argparse
import html
from pathlib import Path
import shutil
from string import Template
from urllib.parse import urlparse

from bs4 import BeautifulSoup
from markdown_it import MarkdownIt
from PIL import Image

HERE = Path(__file__).resolve().parent
REPO = "https://github.com/eggypi/miaomory"
BASE = "https://eggypi.github.io/miaomory"
DEMO = f"{REPO}/blob/main/examples/cross-host-recall.ipynb"
IDS = ["personal-assistants", "miaomory", "context", "memory-design", "outlook", "references"]
LANGUAGES = {
    "zh": dict(lang="zh-Hans", locale="zh_CN", home="index.html", otherpage="en.html", othername="English",
               otherlang="en", navigation="导航", skip_label="跳到正文", contents_label="文章目录", demo_label="看实测代码与输出",
               install_label="安装 Miaomory", source_label="GitHub 原文", install=f"{REPO}#安装",
               description="Miaomory 设计笔记。了解 Codex 和 Claude Code 怎么共用本地记忆，怎么找到一条偏好的原话，以及作者如何评测检索效果。",
               sections=["个人助理的记忆", "Miaomory 的评测", "模型能记住什么", "记忆系统的设计", "继续探索", "参考资料"]),
    "en": dict(lang="en", locale="en_US", home="en.html", otherpage="index.html", othername="中文",
               otherlang="zh-Hans", navigation="Navigation", skip_label="Skip to article", contents_label="Contents",
               demo_label="Read the demo", install_label="Install Miaomory", source_label="Original on GitHub",
               install=f"{REPO}/blob/main/README.en.md#install",
               description="How Miaomory shares local memory between Codex and Claude Code, traces a preference back to its source, and evaluates recall on LongMemEval.",
               sections=["Personal assistants", "Miaomory's evaluation", "What a model remembers", "Memory design", "Looking ahead", "References"]),
}


def render(docs, out, language):
    config = LANGUAGES[language]
    filename = "ARTICLE.md" if language == "zh" else "ARTICLE.en.md"
    source = (docs / filename).read_text(encoding="utf-8")
    title, byline, body = source.split("\n\n", 2)
    title = title.removeprefix("# ").strip()
    headline, _, subtitle = title.partition("：" if language == "zh" else ":")
    credit = byline.split("　|　", 1)[1].removesuffix("</sub>").strip()
    tree = BeautifulSoup(MarkdownIt("commonmark", {"html": True}).render(body), "html.parser")
    headings = tree.find_all("h2")
    if len(headings) != len(IDS):
        raise ValueError(f"{filename}: review navigation after section changes")
    for heading, section in zip(headings, IDS):
        heading["id"] = section

    for link in tree.find_all("a", href=True):
        href = link["href"]
        if urlparse(href).scheme in ("https", "http") or href.startswith("#"):
            continue
        target = (docs / href).resolve()
        relative = target.relative_to(docs.parent).as_posix()
        if not target.is_file():
            raise FileNotFoundError(target)
        link["href"] = f"{REPO}/blob/main/{relative}"

    for img in tree.find_all("img"):
        source_file = (docs / img["src"]).resolve()
        path = source_file.relative_to(docs / "assets" / "article").with_suffix(".webp")
        rel = Path("assets", "article", path)
        dest = out / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(source_file) as original:
            original.thumbnail((1800, 1800), Image.Resampling.LANCZOS)
            original.save(dest, quality=93, method=5)
            img["width"], img["height"] = map(str, original.size)
        img["src"], img["loading"], img["decoding"] = rel.as_posix(), "lazy", "async"
        if img.find_parent("a") is None:
            link = tree.new_tag("a", href=rel.as_posix(), attrs={"class":"figure"})
            img.wrap(link)

    toc = "<ul>" + "".join(f'<li><a href="#{key}">{html.escape(label)}</a></li>'
                            for key, label in zip(IDS, config["sections"])) + "</ul>"
    values = dict(config, title=title, headline=headline.strip(), subtitle=subtitle.strip(), credit=credit,
                  repo=REPO, demo=DEMO, source=f"{REPO}/blob/main/docs/{filename}", base=BASE,
                  canonical=BASE + ("/" if language == "zh" else "/en.html"))
    values = {key: html.escape(value, quote=True) for key,value in values.items() if isinstance(value, str)}
    video_demo = (HERE / f"recall-video.{language}.html").read_text(encoding="utf-8")
    rendered = Template((HERE / "reader.html").read_text()).substitute(values, article=str(tree), toc=toc, video_demo=video_demo)
    (out / config["home"]).write_text(rendered, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository", type=Path)
    args = parser.parse_args()
    docs = args.repository.resolve() / "docs"
    out = HERE / "docs"
    (out / "assets").mkdir(parents=True, exist_ok=True)
    # The sharing image is the same approved branding asset as the GitHub repository card.
    if not (out / "assets/share.jpg").is_file():
        raise FileNotFoundError("Place the repository sharing card in docs/assets/share.jpg.")
    shutil.copyfile(docs / "assets/miaomory-wordmark.svg", out / "assets/wordmark.svg")
    with Image.open(docs / "assets/miaomory-logo.png") as logo:
        logo.thumbnail((400,400), Image.Resampling.LANCZOS)
        logo.save(out / "assets/mascot.webp", quality=90)
    shutil.copyfile(HERE / "reader.css", out / "reader.css")
    for language in LANGUAGES:
        render(docs, out, language)
    (out / ".nojekyll").touch()
