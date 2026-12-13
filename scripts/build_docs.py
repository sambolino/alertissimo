"""Build Alertissimo's static HTML documentation from Markdown.

The Markdown files stay the single source. This script renders every document
listed in ``docs/build.yaml`` into ``docs/html`` with one shared template and
stylesheet, a contents sidebar, build-time code highlighting (Pygments, with a
small lexer for the Alertissimo DSL), callout boxes and Mermaid diagrams.
Generated pages are committed, need no server and make no network requests.

Usage::

    python scripts/build_docs.py            # write docs/html
    python scripts/build_docs.py --check    # exit 1 if committed HTML is stale

Authoring conventions understood by the builder:

* fenced code blocks with a language: ``dsl``, ``yaml``, ``json``, ``python``,
  ``bash`` and any other Pygments language; ``mermaid`` blocks become diagrams;
* callouts written as a blockquote whose first words are bold:
  ``> **Note**``, ``> **Limitation**`` or ``> **For astronomers**`` (the last
  renders as a collapsible box). Markdown merges blockquotes separated only by
  blank lines, so an unlabelled quoted paragraph continues the callout above
  it; put ordinary text between a callout and a plain quote;
* relative links to other built documents are rewritten to their pages; links
  to other repository files point at the repository on GitHub.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import posixpath
import re
import sys
import xml.etree.ElementTree as etree
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import markdown
import yaml
from markdown.extensions import Extension
from markdown.extensions.toc import slugify_unicode
from markdown.preprocessors import Preprocessor
from markdown.treeprocessors import Treeprocessor
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexer import RegexLexer, bygroups, words
from pygments.lexers import TextLexer, get_lexer_by_name
from pygments.token import (
    Comment, Keyword, Name, Number, Operator, Punctuation, String, Text, Whitespace,
)
from pygments.util import ClassNotFound

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "docs" / "build.yaml"
GENERATED_SUFFIXES = (".html", ".css")
CALLOUTS = {"note": "Note", "limitation": "Limitation", "for astronomers": "For astronomers"}


class BuildError(Exception):
    """A configuration or input problem that stops the build."""


class AlertissimoDslLexer(RegexLexer):
    """Highlighting for Alertissimo DSL programs (display only, not a parser)."""

    name = "Alertissimo DSL"
    aliases = ["dsl", "alertissimo"]
    flags = re.IGNORECASE | re.MULTILINE

    keywords = (
        "objects", "object", "alerts", "alert", "from", "via", "within", "where", "filter",
        "with", "confirm", "by", "latest", "first", "last", "inside", "using", "match", "on",
        "order", "ranked", "and", "or", "not", "in", "for", "any", "every", "exists", "count",
        "asc", "desc",
    )

    tokens = {
        "root": [
            (r"\s+", Whitespace),
            (r"#.*$", Comment.Single),
            (r'"(?:\\.|[^"\\])*"', String.Double),
            (r"'(?:\\.|[^'\\])*'", String.Single),
            (r"\{[A-Za-z][A-Za-z0-9_-]*\}", Name.Variable),
            (r"([A-Za-z_][A-Za-z0-9_]*)(@[A-Za-z0-9_-]+(?::[A-Za-z0-9_-]+)?)",
             bygroups(Name.Builtin, Name.Decorator)),
            (words(("true", "false"), prefix=r"\b", suffix=r"\b"), Keyword.Constant),
            (words(keywords, prefix=r"\b", suffix=r"\b"), Keyword),
            (r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:min|s|h|d|w|deg|arcmin|arcsec)\b", Number),
            (r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", Number),
            (r"<=|>=|!=|=|<|>", Operator),
            (r"[()\[\],:]", Punctuation),
            (r"[A-Za-z_][A-Za-z0-9_.\-]*", Name),
            (r".", Text),
        ],
    }


@dataclass(frozen=True)
class Document:
    source: str
    output: str
    title: str
    group: str
    summary: str


@dataclass(frozen=True)
class Config:
    site_title: str
    repository_url: str
    output: Path
    theme: Path
    mermaid_file: str
    mermaid_sha256: str
    documents: tuple[Document, ...]


def load_config(path: Path) -> Config:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise BuildError(f"configuration not found: {path}") from exc
    if not isinstance(raw, dict):
        raise BuildError(f"{path}: expected a mapping")
    required = ("site_title", "repository_url", "output", "theme", "mermaid", "documents")
    missing = [key for key in required if key not in raw]
    if missing:
        raise BuildError(f"{path}: missing keys {', '.join(missing)}")
    mermaid = raw["mermaid"]
    if not isinstance(mermaid, dict) or set(mermaid) != {"file", "sha256"}:
        raise BuildError(f"{path}: mermaid needs exactly 'file' and 'sha256'")
    documents = []
    seen_sources, seen_outputs = set(), set()
    for index, entry in enumerate(raw["documents"] or ()):
        if not isinstance(entry, dict):
            raise BuildError(f"{path}: document {index} must be a mapping")
        unknown = set(entry) - {"source", "output", "title", "group", "summary"}
        if unknown:
            raise BuildError(f"{path}: document {index} has unknown keys {sorted(unknown)}")
        for key in ("source", "output", "title", "group"):
            if not isinstance(entry.get(key), str) or not entry[key].strip():
                raise BuildError(f"{path}: document {index} needs a non-empty {key!r}")
        source, output = entry["source"], entry["output"]
        if not (ROOT / source).is_file():
            raise BuildError(f"{path}: document source not found: {source}")
        if not output.endswith(".html") or "/" in output or output == "index.html":
            raise BuildError(f"{path}: output must be a plain .html file name other than index.html: {output}")
        if source in seen_sources or output in seen_outputs:
            raise BuildError(f"{path}: duplicate document {source} -> {output}")
        seen_sources.add(source)
        seen_outputs.add(output)
        documents.append(Document(source, output, entry["title"], entry["group"], entry.get("summary", "")))
    repository_url = raw["repository_url"]
    if not repository_url.endswith("/"):
        repository_url += "/"
    return Config(
        site_title=raw["site_title"],
        repository_url=repository_url,
        output=ROOT / raw["output"],
        theme=ROOT / raw["theme"],
        mermaid_file=mermaid["file"],
        mermaid_sha256=mermaid["sha256"],
        documents=tuple(documents),
    )


# --- Markdown extensions -------------------------------------------------------------------

FENCE_OPEN = re.compile(r"^(?P<indent>[ \t]*)(?P<fence>`{3,}|~{3,})[ \t]*(?P<info>[^`\n]*)$")


def render_code(source: str, language: str) -> str:
    language = language.strip().lower()
    if language == "mermaid":
        return f'<pre class="mermaid">{html.escape(source)}</pre>'
    if language in AlertissimoDslLexer.aliases:
        lexer = AlertissimoDslLexer()
    else:
        try:
            lexer = get_lexer_by_name(language) if language else TextLexer()
        except ClassNotFound:
            lexer = TextLexer()
    body = highlight(source, lexer, HtmlFormatter(cssclass="highlight", wrapcode=True))
    label = html.escape(language or "text")
    return f'<div class="code-block" data-lang="{label}">{body}</div>'


class FencePreprocessor(Preprocessor):
    """Replace fenced code blocks with highlighted HTML before Markdown parsing."""

    def __init__(self, md, state):
        super().__init__(md)
        self.state = state

    def run(self, lines):
        result, index = [], 0
        while index < len(lines):
            opened = FENCE_OPEN.match(lines[index])
            if not opened:
                result.append(lines[index])
                index += 1
                continue
            indent, fence = opened["indent"], opened["fence"]
            language = (opened["info"].split() or [""])[0]
            closing = re.compile(rf"^[ \t]*{re.escape(fence[0])}{{{len(fence)},}}[ \t]*$")
            body, index = [], index + 1
            while index < len(lines) and not closing.match(lines[index]):
                line = lines[index]
                body.append(line[len(indent):] if line.startswith(indent) else line.lstrip())
                index += 1
            index += 1  # skip the closing fence (or run past the end of an unclosed one)
            if language.lower() == "mermaid":
                self.state["mermaid"] = True
            placeholder = self.md.htmlStash.store(render_code("\n".join(body) + "\n", language))
            result.extend(["", indent + placeholder, ""])
        return result


class StructureTreeprocessor(Treeprocessor):
    """Callouts, scrollable tables and link rewriting on the parsed document."""

    def __init__(self, md, rewrite_link):
        super().__init__(md)
        self.rewrite_link = rewrite_link

    def run(self, root):
        # Callouts first: they move children into new boxes, so tables are wrapped afterwards.
        self._replace(root, "blockquote", self._callouts)
        self._replace(root, "table", self._wrap_table)
        for anchor in root.iter("a"):
            href = anchor.get("href")
            if href:
                anchor.set("href", self.rewrite_link(href))

    @staticmethod
    def _replace(root, tag, transform):
        for parent in list(root.iter()):
            for child in list(parent):
                if child.tag != tag:
                    continue
                replacements = transform(child)
                if replacements == [child]:
                    continue
                position = list(parent).index(child)
                parent.remove(child)
                for offset, element in enumerate(replacements):
                    parent.insert(position + offset, element)

    @staticmethod
    def _wrap_table(table):
        wrapper = etree.Element("div", {"class": "table-wrap"})
        wrapper.append(table)
        return [wrapper]

    @staticmethod
    def _callout_kind(element):
        """Return the callout kind if ``element`` is a paragraph opening with a bold callout label."""
        if element.tag != "p" or (element.text or "").strip() or not len(element):
            return None
        strong = element[0]
        if strong.tag != "strong" or len(strong):
            return None
        kind = (strong.text or "").strip().rstrip(":").strip().lower()
        return kind if kind in CALLOUTS else None

    @classmethod
    def _callouts(cls, quote):
        """Split a blockquote into callouts at each labelled paragraph.

        Markdown merges consecutive blockquotes separated by a blank line, so one
        blockquote may hold several callouts. A blockquote that doesn't open with a
        label stays a plain blockquote.
        """
        children = list(quote)
        if not children or cls._callout_kind(children[0]) is None:
            return [quote]
        segments = []
        for child in children:
            kind = cls._callout_kind(child)
            if kind is not None:
                segments.append((kind, [child]))
            else:
                segments[-1][1].append(child)
        callouts = []
        for kind, members in segments:
            first = members[0]
            strong = first[0]
            first.text = (strong.tail or "").lstrip(" :—-")
            first.remove(strong)
            if not first.text.strip() and not len(first):
                members = members[1:]
            css = kind.replace(" ", "-")
            if kind == "for astronomers":
                box = etree.Element("details", {"class": f"callout {css}"})
                heading = etree.SubElement(box, "summary")
            else:
                box = etree.Element("aside", {"class": f"callout {css}"})
                heading = etree.SubElement(box, "p", {"class": "callout-title"})
            heading.text = CALLOUTS[kind]
            for member in members:
                box.append(member)
            callouts.append(box)
        return callouts


class DocsExtension(Extension):
    def __init__(self, state, rewrite_link):
        super().__init__()
        self.state = state
        self.rewrite_link = rewrite_link

    def extendMarkdown(self, md):
        md.preprocessors.register(FencePreprocessor(md, self.state), "alertissimo_fences", 25)
        md.treeprocessors.register(StructureTreeprocessor(md, self.rewrite_link), "alertissimo_structure", 5)


# --- Page assembly -------------------------------------------------------------------------

def link_rewriter(config: Config, document: Document | None):
    by_source = {doc.source: doc.output for doc in config.documents}
    source_dir = posixpath.dirname(document.source) if document else ""

    def rewrite(href: str) -> str:
        parts = urlsplit(href)
        if parts.scheme or parts.netloc or href.startswith("#") or not parts.path:
            return href
        target = posixpath.normpath(posixpath.join(source_dir, parts.path))
        fragment = f"#{parts.fragment}" if parts.fragment else ""
        if target in by_source:
            return by_source[target] + fragment
        if target.startswith("..") or not (ROOT / target).exists():
            return href
        return config.repository_url + target + fragment

    return rewrite


def render_markdown(text: str, config: Config, document: Document | None) -> tuple[str, str, bool]:
    state = {"mermaid": False}
    md = markdown.Markdown(
        extensions=[
            DocsExtension(state, link_rewriter(config, document)),
            "tables", "sane_lists", "attr_list", "def_list",
            "toc",
        ],
        extension_configs={"toc": {"slugify": slugify_unicode, "toc_depth": "2-3", "permalink": "#",
                                   "permalink_title": "Link to this section"}},
        output_format="html",
    )
    body = md.convert(text)
    return body, md.toc, state["mermaid"]


def navigation(config: Config, current: str) -> str:
    groups: dict[str, list[Document]] = {}
    for doc in config.documents:
        groups.setdefault(doc.group, []).append(doc)
    parts = [f'<p class="nav-home"><a href="index.html"{_current(current == "index.html")}>All documents</a></p>']
    for group, docs in groups.items():
        parts.append(f'<p class="nav-group">{html.escape(group)}</p><ul>')
        for doc in docs:
            parts.append(f'<li><a href="{doc.output}"{_current(current == doc.output)}>{html.escape(doc.title)}</a></li>')
        parts.append("</ul>")
    return "\n".join(parts)


def _current(flag: bool) -> str:
    return ' aria-current="page"' if flag else ""


def fill(template: str, values: dict[str, str]) -> str:
    def replace(match):
        key = match.group(1)
        if key not in values:
            raise BuildError(f"template placeholder without a value: {key}")
        return values[key]
    return re.sub(r"\{\{\s*([a-z_]+)\s*\}\}", replace, template)


def page(config: Config, template: str, *, title: str, output: str, body: str, toc: str,
         uses_mermaid: bool, source: str | None) -> str:
    scripts = ""
    if uses_mermaid:
        scripts = (
            f'<script src="{config.mermaid_file}"></script>\n'
            "<script>mermaid.initialize({startOnLoad: true, securityLevel: 'strict', "
            "theme: window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'default'});</script>"
        )
    if source:
        footer = (f'Generated from <a href="{config.repository_url}{source}"><code>{html.escape(source)}</code></a> '
                  'by <code>scripts/build_docs.py</code>. Edit the Markdown, not this page.')
    else:
        footer = 'Generated by <code>scripts/build_docs.py</code> from <code>docs/build.yaml</code>.'
    toc_block = f'<p class="toc-title">On this page</p>\n{toc}' if toc.strip() and "<li>" in toc else ""
    return fill(template, {
        "title": html.escape(title),
        "site_title": html.escape(config.site_title),
        "nav": navigation(config, output),
        "toc": toc_block,
        "content": body,
        "footer": footer,
        "scripts": scripts,
    })


def index_body(config: Config) -> str:
    groups: dict[str, list[Document]] = {}
    for doc in config.documents:
        groups.setdefault(doc.group, []).append(doc)
    parts = [f"<h1>{html.escape(config.site_title)}</h1>",
             "<p>Static pages generated from the Markdown sources in the repository.</p>"]
    for group, docs in groups.items():
        parts.append(f'<h2 id="{slugify_unicode(group, "-")}">{html.escape(group)}</h2>\n<dl class="doc-list">')
        for doc in docs:
            parts.append(f'<dt><a href="{doc.output}">{html.escape(doc.title)}</a></dt>')
            parts.append(f"<dd>{html.escape(doc.summary)}</dd>" if doc.summary else "<dd></dd>")
        parts.append("</dl>")
    return "\n".join(parts)


def pygments_css() -> str:
    light = HtmlFormatter(style="default").get_style_defs(".highlight")
    dark = HtmlFormatter(style="github-dark").get_style_defs(".highlight")
    dark = "\n".join("  " + line for line in dark.splitlines())
    return ("/* Generated by scripts/build_docs.py from Pygments styles; do not edit. */\n"
            f"{light}\n@media (prefers-color-scheme: dark) {{\n{dark}\n}}\n")


def build(config: Config, *, source_overrides: dict[str, str] | None = None) -> dict[str, str]:
    """Return every generated file, keyed by its path relative to the output directory."""
    template = (config.theme / "page.html").read_text(encoding="utf-8")
    outputs = {
        "assets/style.css": (config.theme / "style.css").read_text(encoding="utf-8"),
        "assets/pygments.css": pygments_css(),
        "index.html": page(config, template, title=config.site_title, output="index.html",
                           body=index_body(config), toc="", uses_mermaid=False, source=None),
    }
    for doc in config.documents:
        text = (source_overrides or {}).get(doc.source)
        if text is None:
            text = (ROOT / doc.source).read_text(encoding="utf-8")
        body, toc, uses_mermaid = render_markdown(text, config, doc)
        outputs[doc.output] = page(config, template, title=doc.title, output=doc.output, body=body,
                                   toc=toc, uses_mermaid=uses_mermaid, source=doc.source)
    return {path: content if content.endswith("\n") else content + "\n" for path, content in outputs.items()}


def check_vendor(config: Config) -> list[str]:
    path = config.output / config.mermaid_file
    if not path.is_file():
        return [f"missing vendored Mermaid bundle: {path.relative_to(ROOT)}"]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != config.mermaid_sha256:
        return [f"Mermaid bundle checksum mismatch: {digest} != {config.mermaid_sha256}"]
    return []


def existing_generated(output: Path) -> set[str]:
    if not output.is_dir():
        return set()
    return {
        path.relative_to(output).as_posix()
        for path in output.rglob("*")
        if path.is_file() and path.suffix in GENERATED_SUFFIXES and "vendor" not in path.relative_to(output).parts
    }


def run(config: Config, *, check: bool) -> list[str]:
    problems = check_vendor(config)
    generated = build(config)
    stale_extra = sorted(existing_generated(config.output) - set(generated))
    if check:
        for path, content in sorted(generated.items()):
            target = config.output / path
            if not target.is_file():
                problems.append(f"missing generated page: {path}")
            elif target.read_text(encoding="utf-8") != content:
                problems.append(f"out of date: {path}")
        problems.extend(f"not produced by the current configuration: {path}" for path in stale_extra)
        return problems
    for path, content in generated.items():
        target = config.output / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.is_file() or target.read_text(encoding="utf-8") != content:
            target.write_text(content, encoding="utf-8")
    for path in stale_extra:
        (config.output / path).unlink()
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("--check", action="store_true", help="fail if committed HTML differs from a fresh build")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG, help="build configuration (default: docs/build.yaml)")
    args = parser.parse_args(argv)
    try:
        problems = run(load_config(args.config), check=args.check)
    except BuildError as exc:
        print(f"build_docs: {exc}", file=sys.stderr)
        return 2
    for problem in problems:
        print(f"build_docs: {problem}", file=sys.stderr)
    if problems:
        if args.check:
            print("build_docs: run `python scripts/build_docs.py` and commit the result", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
