#!/usr/bin/env python3
"""
retag_wiki.py

One-shot batch retagger that adds a primary Obsidian tag to every wiki page,
based on its `type` and `publication_type` frontmatter. Existing topical tags
are preserved.

Primary tag scheme:
  #dataset   : type=dataset (any), or type=source AND publication_type=dataset
  #tool      : type=tool, or type=method (techniques are tool-flavoured)
  #research  : type=source AND publication_type in {peer-reviewed, preprint},
               OR research-flavoured reports (Google/IBM/DeepMind/etc.),
               OR type=question (open research questions).
  #journal   : type=source AND publication_type=news.
  #social    : type=source AND publication_type=report (default for institutional/
               UN/NGO/govt/agency/vendor-docs/situation reports),
               OR type=entity AND slug is a known organisation.

Untagged pages: rivers, gauges, places, infrastructure entities, concepts,
events, overviews — these are wiki structure / geographic reference, not
content pieces.

Usage:
    python scripts/retag_wiki.py

Idempotent: re-running it will not duplicate tags.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WIKI = ROOT / "wiki"

# Slug-prefix overrides: source pages whose publication_type=report should
# still be considered #research (Big Tech / DeepMind research blogs, IPCC,
# academic institutes).
RESEARCH_OVERRIDES = (
    "google-research-",
    "google-blog-",
    "csae-",
    "harvard-hhi-",
    "ipcc-",
    "frontiers-",
    "gdpc-",
    "iied-",
    "imf-",
)
NOT_RESEARCH = (
    "google-flood-hub-",
    "support-google-flood-hub-",
    "lightcastle-",
)

# Slugs of entities that are organisations / institutions.
# Rivers, gauges, places, infrastructure are intentionally excluded.
ORG_ENTITIES = {
    "a2i-bangladesh", "bangladesh-betar",
    "bangladesh-community-radio-association",
    "bangladesh-meteorological-department",
    "bangladesh-red-crescent-society",
    "bangladesh-water-development-board",
    "brac", "cpd-bangladesh", "cyclone-preparedness-programme",
    "flood-forecasting-and-warning-centre", "google-flood-hub",
    "idmc", "ifrc", "iied", "iom",
    "ministry-of-disaster-management-and-relief",
    "ocha", "rimes", "unicef", "wfp", "wmo", "world-bank",
}


def primary_tag(meta):
    """Return the primary Obsidian tag for a page, or None if no rule applies."""
    typ = (meta.get("type") or "").strip().strip('"')
    pt = (meta.get("publication_type") or "").strip().strip('"')
    slug = (meta.get("slug") or "").strip().strip('"')

    if typ == "dataset":
        return "dataset"
    if typ == "tool":
        return "tool"
    if typ == "method":
        return "tool"
    if typ == "question":
        return "research"
    if typ == "entity":
        if slug in ORG_ENTITIES:
            return "social"
        return None
    if typ == "source":
        if pt == "dataset":
            return "dataset"
        if pt in ("peer-reviewed", "preprint"):
            return "research"
        if pt in ("news", "science-news", "blog"):
            return "journal"
        if pt == "report":
            if any(slug.startswith(p) for p in NOT_RESEARCH):
                return "social"
            if any(slug.startswith(p) for p in RESEARCH_OVERRIDES):
                return "research"
            return "social"
    return None


FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?\n)---\s*\n", re.DOTALL)


def parse_frontmatter(text):
    m = FRONTMATTER_RE.match(text)
    if not m:
        return {}, "", text
    block = m.group(0)
    body_start = m.end()
    raw = m.group(1)
    meta = {}
    for line in raw.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.startswith(" "):
            continue
        if ":" not in line:
            continue
        key, _, val = line.partition(":")
        meta[key.strip()] = val.strip()
    return meta, block, text[body_start:]


def add_primary_tag(text):
    meta, block, body = parse_frontmatter(text)
    if not block:
        return text, False, None
    tag = primary_tag(meta)
    if not tag:
        return text, False, None

    lines = block.splitlines()
    new_lines = []
    changed = False
    for line in lines:
        if line.lstrip().startswith("tags:"):
            _, _, tag_part = line.partition(":")
            tag_part = tag_part.strip()
            if tag_part.startswith("[") and tag_part.endswith("]"):
                inner = tag_part[1:-1]
                existing = [t.strip() for t in inner.split(",") if t.strip()]
                if tag in existing:
                    new_lines.append(line)
                else:
                    new_inner = ", ".join([tag] + existing)
                    indent = line[: len(line) - len(line.lstrip())]
                    new_lines.append(indent + "tags: [" + new_inner + "]")
                    changed = True
            else:
                new_lines.append(line)
        else:
            new_lines.append(line)

    if not changed:
        return text, False, tag

    new_block = "\n".join(new_lines)
    if not new_block.endswith("\n"):
        new_block += "\n"
    return new_block + body, True, tag


def main():
    if not WIKI.exists():
        print("ERROR: wiki dir not found: " + str(WIKI), file=sys.stderr)
        return 1

    counts = {"dataset": 0, "tool": 0, "research": 0, "journal": 0, "social": 0}
    untouched = 0
    skipped_other = 0
    n_changed = 0

    for path in sorted(WIKI.rglob("*.md")):
        text = path.read_text(encoding="utf-8")
        new_text, changed, tag = add_primary_tag(text)
        if changed:
            path.write_text(new_text, encoding="utf-8")
            counts[tag] = counts.get(tag, 0) + 1
            n_changed += 1
            print("  + #" + tag + "  " + str(path.relative_to(ROOT)))
        elif tag is None:
            skipped_other += 1
        else:
            untouched += 1

    print()
    print("Changed:    " + str(n_changed))
    print("Already OK: " + str(untouched))
    print("Skipped (no rule applies): " + str(skipped_other))
    print()
    print("By tag:")
    for k, v in counts.items():
        print("  #" + k + ": +" + str(v))
    return 0


if __name__ == "__main__":
    sys.exit(main())
