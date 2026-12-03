#!/usr/bin/env python3
"""Generate the site's HTML pages from the sources under src/.

Every src/**/*.src.html is a page: it is written to the same path with the
leading "src/" and the ".src" both dropped, so the repo root mirrors the live
URL structure (src/writing/index.src.html -> writing/index.html). A file whose
basename starts with "_" is a shared partial and is never emitted on its own.

Directives, resolved in this order:

  {{META ... }}          per-page metadata block (see below). Consumed, not
                         emitted.
  {{INCLUDE:_nav.html}}  splices in a partial, resolved relative to src/ and
                         recursively, so partials may include partials.
  {{ARTICLE_LIST}}       generated: the full /writing/ index list
  {{ARTICLE_TEASER:n}}   generated: the newest n articles, titles only
  {{ARTICLE_NAV}}        generated: previous/next cards for THIS article
  {{ARTICLE_BACK}}       generated: the way back, above the title
  {{ARTICLE_FOOT}}       generated: the links below the essay. The Medium link
                         appears only when this page's META carries `medium:`
  {{ARTICLE_JSONLD}}     generated: the Blog blogPost array
  {{title}} {{blurb}}    this page's own metadata, plus {{date}},
                         {{human_date}}, {{medium}}, {{slug}}, {{url}}
  {{IMG:name}}           a data URI. Images are looked up first in assets/,
                         then in the archived old site's client-logo dir.

Includes run first, so a partial can carry any of the rest.

An article is any src/writing/<slug>/index.src.html with a META block.
Adding one is: create the directory, write the file. The /writing/ list, the
home-page teaser, previous/next, the JSON-LD and sitemap.xml all follow from
the same walk, so none of them can drift from what actually deploys.

Besides the pages, build.py writes one stand-in per FORWARDS entry: a tiny
page at a URL the pre-2026 site used, which sends the visitor to where that
content lives now. Stand-ins are deployed but are not pages: they carry no
nav or partials and never appear in sitemap.xml.

The list of generated paths is written to .build-outputs for `make deploy`.
Run from the repo root:  python3 build.py
"""

import base64
import mimetypes
import pathlib
import re
import sys

root = pathlib.Path(__file__).resolve().parent
src_root = root / "src"
search_dirs = [root / "assets", root / "history/pre-2026/assets/images/client"]

META_RE = re.compile(r"\{\{META\n(.*?)\n\}\}\n", re.S)
INCLUDE_RE = re.compile(r"\{\{INCLUDE:([^}]+)\}\}")
IMG_RE = re.compile(r"\{\{IMG:([^}]+)\}\}")
VAR_RE = re.compile(r"\{\{([a-z_]+)\}\}")
TEASER_RE = re.compile(r"\{\{ARTICLE_TEASER:(\d+)\}\}")
MAX_INCLUDE_DEPTH = 10
MONTHS = (
    "January February March April May June July August September "
    "October November December"
).split()

# META values are substituted verbatim into HTML text, attribute values and
# JSON-LD alike, so they must be plain UTF-8 with no markup-significant
# characters. Write the real character (— " ') rather than an entity.
FORBIDDEN = '<>&"'

# URLs of the pre-2026 site that Google still listed in 2026-12, each mapped
# to where its content lives now (website-efe.18). All of them 404'd: the old
# pages moved to /history/pre-2026/, which robots.txt keeps out of search, and
# about.html alone was Google's second most-shown degel.com URL.
#
# GitHub Pages cannot send a server redirect, so each gets a stand-in page with
# an immediate meta refresh, which Google treats as a permanent redirect. Its
# canonical omits the fragment, because Google ignores fragments there anyway.
# check.py imports this table, so a target section that is renamed or removed
# from the home page fails the check rather than forwarding to nowhere.
FORWARDS = {
    "about.html": "/#about",
    "services.html": "/#services",
    "contact.html": "/#contact",
    "client.html": "/#work",
    "feedback.html": "/",
}


def parse_meta(text, page):
    """Pull the {{META}} block off the front of a source. Returns (meta, rest)."""
    m = META_RE.search(text)
    if not m:
        return {}, text
    meta = {}
    for line in m.group(1).splitlines():
        if not line.strip():
            continue
        if ":" not in line:
            sys.exit(f"{page}: bad META line (want 'key: value'): {line!r}")
        k, v = line.split(":", 1)
        k, v = k.strip(), v.strip()
        bad = [c for c in FORBIDDEN if c in v]
        if bad:
            sys.exit(
                f"{page}: META '{k}' contains {bad} — write the real "
                f"character, not an entity, so the value is safe in HTML "
                f"text, attributes and JSON-LD alike"
            )
        meta[k] = v
    return meta, text[: m.start()] + text[m.end() :]


def human_date(iso, page):
    """ "24 May 2026" — spelled out, since the date is read, not parsed."""
    try:
        y, mo, d = (int(x) for x in iso.split("-"))
        return f"{d} {MONTHS[mo - 1]} {y}"
    except (ValueError, IndexError):
        sys.exit(f"{page}: META date must be YYYY-MM-DD, got {iso!r}")


def resolve_includes(text, page, stack):
    """Splice {{INCLUDE:}} directives, recursively, guarding against cycles."""
    if len(stack) > MAX_INCLUDE_DEPTH:
        sys.exit(
            f"{page}: include nesting deeper than {MAX_INCLUDE_DEPTH}: "
            + " -> ".join(stack)
        )

    def sub(m):
        name = m.group(1)
        if name in stack:
            sys.exit(f"{page}: include cycle: " + " -> ".join(stack + [name]))
        p = src_root / name
        if not p.exists():
            sys.exit(f"{page}: missing partial: {name}")
        body = p.read_text()
        # A directive sits on its own line; the partial file ends with a
        # newline of its own. Drop exactly one so the splice is seamless.
        if body.endswith("\n"):
            body = body[:-1]
        return resolve_includes(body, page, stack + [name])

    return INCLUDE_RE.sub(sub, text)


def resolve_images(text, page):
    """Inline each image as a data URI. Nothing may be fetched at run time."""

    def sub(m):
        name = m.group(1)
        for d in search_dirs:
            p = d / name
            if p.exists():
                mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
                return f"data:{mime};base64,{base64.b64encode(p.read_bytes()).decode()}"
        sys.exit(f"{page}: missing image: {name}")

    return IMG_RE.sub(sub, text)


# ---------- generated blocks ----------


def article_items(arts, limit=None, blurb=True):
    """The <ul class="articles"> rendered by both /writing/ and the home page.

    The home-page teaser is the same list with the blurb dropped and a limit
    applied, so the two stay in step by construction rather than by care.
    """
    out = ['    <ul class="articles">' if blurb else '    <ul class="articles teaser">']
    for a in arts[:limit]:
        out += [
            "      <li>",
            f'        <a href="{a["url"]}">{a["title"]}</a>',
            f'        <p class="eyebrow"><time datetime="{a["date"]}">{a["human_date"]}</time></p>',
        ]
        if blurb:
            out.append(f"        <p>{a['blurb']}</p>")
        out.append("      </li>")
    out.append("    </ul>")
    return "\n".join(out)


def article_nav(arts, i):
    """Previous/next cards. The newest article has no Newer and the oldest no
    Older, so each end renders a single card."""
    parts = []
    if i > 0:
        n = arts[i - 1]
        parts.append(
            f'      <a class="prev" href="{n["url"]}">'
            f'<span class="dir">&larr; Newer</span>{n["title"]}</a>'
        )
    if i < len(arts) - 1:
        o = arts[i + 1]
        parts.append(
            f'      <a class="next" href="{o["url"]}">'
            f'<span class="dir">Older &rarr;</span>{o["title"]}</a>'
        )
    return (
        '    <nav class="article-nav" aria-label="More essays">\n'
        + "\n".join(parts)
        + "\n    </nav>"
    )


def article_back_link():
    """The way back, above the title. Deliberately NOT the Medium link: at the
    top of an unread essay that is an exit ramp, and a reader who has just
    arrived has nothing to discuss yet."""
    return '      <p class="article-back"><a href="/writing/">&larr; All essays</a></p>'


def article_foot_links(meta):
    """The pair below the essay. The Medium link appears only for an essay
    that HAS a Medium copy — generated from META rather than hand-written per
    page, which is how the two ends stay in step and how an essay published
    here and never syndicated gets the right foot on its own."""
    parts = []
    if meta.get("medium"):
        parts.append(
            f'<a href="{meta["medium"]}" target="_blank" '
            f'rel="noopener noreferrer">Discuss on Medium &rarr;</a>'
        )
    parts.append('<a href="/writing/">All essays</a>')
    joined = '<span class="sep">&middot;</span>'.join(parts)
    return f'    <p class="article-foot">{joined}</p>'


def article_jsonld(arts):
    """The blogPost array for the /writing/ Blog entity."""
    rows = [
        f'    {{"@type": "BlogPosting", "headline": "{a["title"]}", '
        f'"datePublished": "{a["date"]}", '
        f'"url": "https://degel.com{a["url"]}"}}'
        for a in arts
    ]
    return ",\n".join(rows)


def page_sources():
    """Every source that becomes a page. A basename starting `_` is a shared
    partial and is never emitted."""
    return [
        s
        for s in sorted(src_root.rglob("*.src.html"))
        if not s.relative_to(src_root).name.startswith("_")
    ]


def output_path(rel):
    """Where a source is written, given its path RELATIVE TO src/. The output
    is the same path minus the `.src`, relative to the repo root -- which is
    the mirror rule, stated once."""
    rel = pathlib.Path(rel)
    return rel.with_name(rel.name[: -len(".src.html")] + ".html")


def expected_outputs():
    """Every page path this tree SHOULD produce, without building anything.

    check.py imports this for the same reason it imports page_url: it had its
    own, narrower idea of what counts as a page -- `index.html` plus a glob of
    `writing/**` -- so a page anywhere else was invisible to every per-page
    check and broke check_sitemap outright. That is not hypothetical; it is
    website-efe.16, and it would have blocked the service pages. One
    definition, imported, not a second one that agrees until it doesn't.
    """
    return [output_path(s.relative_to(src_root)) for s in page_sources()]


def page_url(rel):
    """The URL a built page is served at, given its path relative to the root.

    The single definition of this mapping. check.py imports it rather than
    re-deriving it: three copies had already drifted apart once, and a wrong
    URL here is invisible on the page itself.

    A directory-per-page output (writing/<slug>/index.html) is served at its
    directory; anything else is served at its own path.
    """
    rel = pathlib.Path(rel)
    if rel.name == "index.html":
        return "/" + "".join(f"{part}/" for part in rel.parts[:-1])
    return "/" + str(rel)


def prune_stale(outputs):
    """Delete the outputs the previous build produced and this one did not.

    build.py mirrors src/ into the repo root and, until this existed, never
    took anything back. Deleting a source left its page on disk, still
    committed and reachable. On deploy it was worse: the manifest stopped
    listing the page so nothing copied it, but nothing removed it either, and
    it stayed live on gh-pages for good. A retired page could never come down.

    The PREVIOUS manifest is the authority on what may be deleted, so this
    only ever unlinks a path build.py wrote itself -- never something that
    merely looks generated. If .build-outputs is missing (a fresh clone),
    nothing is removed: the safe way to be wrong, and check.py catches the
    leftover instead.
    """
    manifest = root / ".build-outputs"
    if not manifest.exists():
        return []
    previous = {
        pathlib.Path(line.strip())
        for line in manifest.read_text().splitlines()
        if line.strip()
    }
    stale = sorted(previous - set(outputs))
    for rel in stale:
        p = root / rel
        p.unlink(missing_ok=True)
        print(f"removed {rel}: source is gone")
        # A page whose directory now holds nothing takes the directory with
        # it -- writing/<slug>/index.html leaves an empty writing/<slug>/
        # otherwise, and an empty directory is not nothing: it is a URL that
        # still resolves on some servers.
        d = p.parent
        while d != root and d.is_dir() and not any(d.iterdir()):
            d.rmdir()
            d = d.parent
    return stale


def forward_html(target):
    """The stand-in page for one old URL. Plain, with a visible link for a
    browser that does not follow the refresh."""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Moved: Degel Software</title>
<meta http-equiv="refresh" content="0; url={target}">
<link rel="canonical" href="https://degel.com{target.split("#")[0]}">
</head>
<body>
<p>This page has moved to <a href="{target}">degel.com{target}</a>.</p>
</body>
</html>
"""


def write_forwards():
    """Write every FORWARDS stand-in and return their paths. main() has
    already refused a stand-in that would land on a real page."""
    written = []
    for old, target in FORWARDS.items():
        rel = pathlib.Path(old)
        (root / rel).write_text(forward_html(target))
        written.append(rel)
        print(f"wrote {rel}: forwards to {target}")
    return written


def write_sitemap(pages, arts):
    """Generated from the same walk that emits the pages, so it cannot drift."""
    dates = {a["url"]: a["date"] for a in arts}
    rows = []
    for rel in pages:
        url = page_url(rel)
        lastmod = dates.get(url)
        rows.append(
            f"  <url><loc>https://degel.com{url}</loc>"
            + (f"<lastmod>{lastmod}</lastmod>" if lastmod else "")
            + "</url>"
        )
    (root / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(rows)
        + "\n</urlset>\n"
    )
    return len(rows)


# ---------- build ----------


def main():
    """Walk src/, expand every page, and write the outputs plus sitemap.xml.

    Guarded by __main__ so check.py can import page_url() without triggering
    a build as an import side effect.
    """

    if not src_root.is_dir():
        sys.exit("no src/ directory — run from the repo root")

    sources = page_sources()
    if not sources:
        sys.exit("no pages found under src/")

    # A stand-in written over a real page would silently replace the page.
    # Refused here, before anything is written, so a failed build leaves the
    # previous pages and sitemap untouched.
    clash = sorted(set(FORWARDS) & {str(p) for p in expected_outputs()})
    if clash:
        sys.exit(f"FORWARDS: {', '.join(clash)} is also a built page; remove one")

    # Pass 1: read every source and pull its metadata.
    pages = []
    for s in sources:
        rel = s.relative_to(src_root)
        meta, body = parse_meta(s.read_text(), rel)
        if meta:
            meta.setdefault("slug", rel.parent.name)
            for k in ("title", "date", "blurb"):
                if k not in meta:
                    sys.exit(f"{rel}: META is missing '{k}'")
            meta["url"] = "/" + str(rel.parent) + "/"
            meta["human_date"] = human_date(meta["date"], rel)
        pages.append({"rel": rel, "body": body, "meta": meta})

    # The article registry: every /writing/ page that carries metadata, newest
    # first. This one list drives the index, the teaser, prev/next and the
    # sitemap, so adding an article updates all of them.
    articles = sorted(
        (p["meta"] for p in pages if p["meta"] and p["rel"].parts[0] == "writing"),
        key=lambda a: a["date"],
        reverse=True,
    )

    # Pass 2: expand and write.
    outputs = []
    for p in pages:
        rel, meta = p["rel"], p["meta"]
        t = resolve_includes(p["body"], rel, [])
        t = t.replace("{{ARTICLE_LIST}}", article_items(articles))
        t = t.replace("{{ARTICLE_JSONLD}}", article_jsonld(articles))
        t = TEASER_RE.sub(
            lambda m: article_items(articles, int(m.group(1)), blurb=False), t
        )
        t = t.replace("{{ARTICLE_BACK}}", article_back_link())
        if "{{ARTICLE_FOOT}}" in t:
            if not meta:
                sys.exit(f"{rel}: {{{{ARTICLE_FOOT}}}} on a page with no META")
            t = t.replace("{{ARTICLE_FOOT}}", article_foot_links(meta))
        if "{{ARTICLE_NAV}}" in t:
            if meta not in articles:
                sys.exit(f"{rel}: {{{{ARTICLE_NAV}}}} on a page that is not an article")
            t = t.replace(
                "{{ARTICLE_NAV}}", article_nav(articles, articles.index(meta))
            )
        if meta:

            def var(m):
                k = m.group(1)
                if k not in meta:
                    sys.exit(f"{rel}: no META value for {{{{{k}}}}}")
                return meta[k]

            t = VAR_RE.sub(var, t)
        t = resolve_images(t, rel)

        # Validate BEFORE writing: a page that fails here should not be left
        # on disk with the directive still in it, and .build-outputs should
        # not be left describing a build that did not finish. DOTALL so an
        # unparsed multi-line {{META ...}} block is caught too.
        left = sorted(set(re.findall(r"\{\{.*?\}\}", t, re.S)))
        if left:
            sys.exit(f"{rel}: unresolved directive(s): {', '.join(left)[:200]}")

        dest = root / output_path(rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(t)
        outputs.append(dest.relative_to(root))
        print(f"wrote {dest.relative_to(root)}: {len(t)} chars")

    n_pages = len(outputs)
    # The sitemap is written from the pages alone, before the stand-ins are
    # added: a stand-in in the sitemap would invite Google back to the old URL.
    n = write_sitemap(outputs, articles)
    outputs.extend(write_forwards())
    outputs.append(pathlib.Path("sitemap.xml"))
    removed = prune_stale(outputs)
    (root / ".build-outputs").write_text("".join(f"{p}\n" for p in outputs))
    print(
        f"{n_pages} page(s), {len(articles)} article(s), "
        f"{len(FORWARDS)} forward(s); "
        f"sitemap.xml: {n} URLs; manifest -> .build-outputs"
        + (f"; removed {len(removed)} retired output(s)" if removed else "")
    )


if __name__ == "__main__":
    main()
