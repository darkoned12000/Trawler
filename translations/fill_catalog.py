"""Fill a scaffold catalog from a JSON draft.

Usage: python3 translations/fill_catalog.py nl

The draft lives in translations/drafts/<code>.json as an object mapping the
English source string to its translation. Messages without an entry stay
untranslated, so drafts survive lupdate adding or removing strings.

Filled entries are written as type="unfinished" so Qt Linguist flags them for
review, while lrelease still compiles them into the .qm for testing.

Placeholder ({name}) and markup (<b>) mismatches against the source are
reported - they are the usual mechanical translation bugs.
"""
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLACEHOLDER_RE = re.compile(r"\{\w+\}")
TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>")


def check(source, translation):
    problems = []
    if set(PLACEHOLDER_RE.findall(source)) != set(PLACEHOLDER_RE.findall(translation)):
        problems.append(
            f"placeholders {sorted(PLACEHOLDER_RE.findall(source))} != "
            f"{sorted(PLACEHOLDER_RE.findall(translation))}"
        )
    if sorted(TAG_RE.findall(source)) != sorted(TAG_RE.findall(translation)):
        problems.append(f"markup {TAG_RE.findall(source)} != {TAG_RE.findall(translation)}")
    return problems


def main(code, finished=False):
    catalog = HERE / f"trawler_{code}.ts"
    draft_path = HERE / "drafts" / f"{code}.json"
    draft = json.loads(draft_path.read_text(encoding="utf-8"))
    tree = ET.parse(catalog)
    root = tree.getroot()
    messages = root.findall(".//message")
    filled = 0
    warnings = 0
    unused = set(draft)
    for number, message in enumerate(messages, 1):
        source = message.findtext("source") or ""
        translation_node = message.find("translation")
        if translation_node.get("type") == "vanished":
            continue
        text = draft.get(source, "")
        unused.discard(source)
        translation_node.text = text
        if text:
            if finished:
                # Compile into the .qm for testing (lrelease drops unfinished).
                translation_node.attrib.pop("type", None)
            else:
                translation_node.set("type", "unfinished")  # draft: needs review
            filled += 1
            for problem in check(source, text):
                warnings += 1
                print(f"  [{number}] {problem}\n      source: {source!r}")
        else:
            translation_node.attrib.pop("type", None)
    tree.write(catalog, encoding="utf-8", xml_declaration=True)
    print(f"{catalog.name}: {filled}/{len(messages)} filled, {warnings} warning(s)")
    if unused:
        print(f"  {len(unused)} draft entries match no message: {sorted(unused)[:5]}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "nl", "--finished" in sys.argv)
