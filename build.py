"""Build the Zoom page.

- Parses zoom-data/<root>.txt (2-space indented tree, `Name [c] | alias | alias`) into data/<root>.json.
- Inlines src/base.css and src/match.js into zoom.html.
- Prints stats and problems (bad indents, missing commonness, duplicate siblings).
"""
import json
import unicodedata
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).parent
SRC = ROOT / "src"
DATA_IN = ROOT / "zoom-data"
DATA_OUT = ROOT / "data"
LINE = re.compile(r"^(?P<name>[^\[|]+?)\s*(?:\[(?P<c>[1-5])\])?\s*(?:\|(?P<aliases>.*))?$")


def parse(path):
    nodes, stack, problems = [], [], []
    for ln, raw in enumerate(path.read_text().splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if indent % 2:
            problems.append(f"{path.name}:{ln} odd indent")
            continue
        depth = indent // 2
        m = LINE.match(raw.strip())
        if not m:
            problems.append(f"{path.name}:{ln} unparsable: {raw.strip()}")
            continue
        if depth > len(stack):
            problems.append(f"{path.name}:{ln} jumps {depth - len(stack)} levels")
            continue
        stack = stack[:depth]
        parent = stack[-1] if stack else -1
        if depth > 0 and parent < 0:
            problems.append(f"{path.name}:{ln} no parent")
            continue
        if depth == 0 and nodes:
            problems.append(f"{path.name}:{ln} second root")
            continue
        c = int(m["c"]) if m["c"] else (0 if depth == 0 else 3)
        if depth > 0 and not m["c"]:
            problems.append(f"{path.name}:{ln} no commonness, using 3")
        aliases = [a.strip() for a in (m["aliases"] or "").split("|") if a.strip()]
        nodes.append([m["name"].strip(), c, parent, aliases])
        stack.append(len(nodes) - 1)
    # duplicate siblings
    seen = {}
    for i, (name, _, parent, _) in enumerate(nodes):
        key = (parent, name.lower())
        if key in seen:
            problems.append(f"{path.name}: duplicate sibling '{name}' under '{nodes[parent][0]}'")
        seen[key] = i
    return nodes, problems


def norm_compact(s):
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).lower()
    s = s.replace("&", " and ").replace("'", "").replace("’", "")
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    s = re.sub(r"^(a|an|the) ", "", s)
    return s.replace(" ", "")


GENUS_RE = re.compile(r"^[A-Z][a-z]{2,}$")


def singular(w):
    if len(w) <= 3:
        return w
    if w.endswith("ies"):
        return w[:-3] + "y"
    if w.endswith("ves"):
        return w[:-3] + "f"
    if re.search(r"(ches|shes|sses|xes|zes|oes)$", w):
        return w[:-2]
    if w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def match_keys(label):
    """Same keys as Match.keys() in src/match.js, compacted (no spaces)."""
    s = unicodedata.normalize("NFKD", label)
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).lower()
    s = s.replace("&", " and ").replace("'", "").replace("\u2019", "")
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    s = re.sub(r"^(a|an|the) ", "", s)
    if not s:
        return set()
    words = s.split(" ")
    variants = {s, " ".join(words[:-1] + [singular(words[-1])]), " ".join(singular(w) for w in words)}
    return {v.replace(" ", "") for v in variants}


def usable_common(c):
    c = c.strip()
    return 2 < len(c) < 50 and not re.search(r"\band\b|[/,;()]|\bor\b", c, re.I)


def clean_common(c):
    c = " ".join(c.split())
    words = c.split(" ")
    if len(words) > 1 and all(w[:1].isupper() for w in words):
        c = words[0] + " " + " ".join(w.lower() for w in words[1:])
    return c[:1].upper() + c[1:]


GENUS_QID = "Q34740"
SPECIES_RANKS = {"Q7432", "Q68947", "Q767728", "Q279749"}


def tsv_value(v):
    v = v.strip()
    if v.startswith("<") and v.endswith(">"):
        return v[1:-1].rsplit("/", 1)[-1]
    m = re.match(r'^"(.*)"(?:@[a-z-]+|\^\^<[^>]*>)?$', v)
    if m:
        return m.group(1).replace('\\"', '"').replace("\\\\", "\\")
    return v


def load_wikidata():
    taxa = {}
    for f in sorted((DATA_IN / "wd").glob("*.tsv")):
        with open(f, encoding="utf-8") as fh:
            header = [h.strip().lstrip("?") for h in fh.readline().split("\t")]
            for line in fh:
                row = dict(zip(header, (tsv_value(v) for v in line.rstrip("\n").split("\t"))))
                qid = row.get("x")
                if not qid:
                    continue
                t = taxa.setdefault(qid, {"sci": row.get("sci", ""), "rank": row.get("rank", ""), "parents": set(), "cns": [], "label": "", "alts": []})
                if row.get("p"):
                    t["parents"].add(row["p"])
                cn = " ".join(row.get("cn", "").split())
                if cn and cn not in t["cns"]:
                    t["cns"].append(cn)
                if row.get("l"):
                    t["label"] = " ".join(row["l"].split())
                a = " ".join(row.get("a", "").split())
                if a and a not in t["alts"]:
                    t["alts"].append(a)
    return taxa


def build_ext(stem, nodes):
    """Attach Wikidata taxa to curated nodes. Returns (extDir, extCount) or (None, {})."""
    mapping_file = DATA_IN / f"{stem}.taxa.txt"
    if not mapping_file.exists():
        return None, {}
    by_path, stack = {}, []
    depth = {0: 0}
    for i, (name, _, parent, _) in enumerate(nodes):
        if i == 0:
            continue
        depth[i] = depth[parent] + 1
        p, chain = parent, [name]
        while p > 0:
            chain.insert(0, nodes[p][0])
            p = nodes[p][2]
        by_path[" > ".join(chain).lower()] = i
    taxa = load_wikidata()  # qid -> {"sci", "rank", "parents", "cns", "label", "alts"}
    if not taxa:
        print(f"  {stem}: no Wikidata download yet (run fetch_taxa.py)")
        return None, {}
    by_sci = {}
    for qid, t in taxa.items():
        if t["rank"] not in SPECIES_RANKS:
            by_sci.setdefault(t["sci"], []).append(qid)
    anchor = {}  # Wikidata qid of a mapped taxon -> curated node index (deepest node wins)
    for line in mapping_file.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        path, names = [x.strip() for x in line.split("=", 1)]
        idx = by_path.get(path.lower())
        if idx is None:
            print(f"  {stem}.taxa.txt: no node for path '{path}'")
            continue
        for name in [x.strip() for x in names.split(",") if x.strip()]:
            qids = by_sci.get(name)
            if not qids:
                print(f"  {stem}.taxa.txt: '{name}' not found in Wikidata")
                continue
            for q in qids:
                if q not in anchor or depth[idx] > depth[anchor[q]]:
                    anchor[q] = idx
    nearest = {}

    def within(idx, anc):
        """True if curated node idx is anc or sits under it."""
        while idx is not None and idx >= 0:
            if idx == anc:
                return True
            idx = nodes[idx][2]
        return False

    def close(i, base):
        """i is inside base's branch, or both share a group at least two levels down (Mammal > Carnivore),
        since the curated tree groups some animals differently from taxonomy (Big cat next to Wild cat)."""
        if within(i, base):
            return True
        p = base
        while p is not None and p >= 0 and depth[p] >= 2:
            if within(i, p):
                return True
            p = nodes[p][2]
        return False

    def auto_anchor():
        """Link curated entries to the Wikidata taxon with the same name ("Leopard" = Panthera pardus), so
        subspecies and relatives land under them instead of a broader category. A link only counts when the
        taxon already sits near the curated entry's branch (see close), which stops same-name mix-ups."""
        by_key = {}
        for i, (name, _, _, aliases) in enumerate(nodes):
            if i:
                for label in [name, *aliases]:
                    for k in match_keys(label):
                        by_key.setdefault(k, set()).add(i)
        found = {}
        for qid, t in taxa.items():
            if qid in anchor:
                continue
            cands = set()
            for label in [*t["cns"], t["label"], *t["alts"], t["sci"]]:
                if label:
                    for k in match_keys(label):
                        cands |= by_key.get(k, set())
            if not cands:
                continue
            base = find_anchor(qid)
            ok = [i for i in cands if base is not None and close(i, base)]
            if ok:
                found[qid] = max(ok, key=lambda i: depth[i])
        anchor.update(found)
        nearest.clear()
        return len(found)

    def find_anchor(qid):
        """Curated node of the nearest mapped ancestor, walking up parent links (breadth first)."""
        if qid in nearest:
            return nearest[qid]
        seen, frontier, found = {qid}, [qid], None
        for _ in range(60):
            nxt = []
            for q in frontier:
                for p in taxa.get(q, {}).get("parents", ()):
                    if p in anchor:
                        found = anchor[p] if found is None or depth[anchor[p]] > depth[found] else found
                    elif p not in seen:
                        seen.add(p)
                        nxt.append(p)
            if found is not None or not nxt:
                break
            frontier = nxt
        nearest[qid] = found
        return found

    linked = auto_anchor()
    print(f"  linked {linked:,} curated entries to Wikidata taxa by name")
    curated = set()
    for name, _, _, aliases in nodes:
        for label in [name, *aliases]:
            curated.update(match_keys(label))
    shards, count, named = {}, {}, 0
    def add(display, labels, idx, c, same=False):
        """File extra names. same=False: a new answer under curated node idx. same=True: more names for idx itself
        (stored with a 4th field 1). Keys the curated list already uses are left to the curated list."""
        keys = set()
        for label in labels:
            keys.update(match_keys(label))
        keys -= curated
        if not keys:
            return False
        for k in keys:
            letter = k[0] if k[0].isalpha() else "_"
            shards.setdefault(letter, {}).setdefault(k, [display, idx, c, 1] if same else [display, idx, c])
        if same:
            return False
        p = idx
        while p >= 0:
            count[p] = count.get(p, 0) + 1
            p = nodes[p][2]
        return True

    genus_owner = {}
    for qid, t in taxa.items():
        if qid in anchor:
            # it is one of the curated entries itself: its Wikidata names become more names for that entry
            idx = anchor[qid]
            add(nodes[idx][0], [*t["cns"], *t["alts"], t["sci"]], idx, nodes[idx][1], same=True)
            continue
        sci = t["sci"]
        cns = [clean_common(c) for c in t["cns"] if usable_common(c)]
        label = t["label"]
        names = cns + ([clean_common(label)] if label and usable_common(label) and label != sci and clean_common(label) not in cns else [])
        alts = [a for a in t["alts"] if usable_common(a) and a != sci]
        is_genus = t["rank"] == GENUS_QID and GENUS_RE.match(sci)
        if not is_genus and not names and not alts:
            continue
        idx = find_anchor(qid)
        if idx is None:
            continue
        if is_genus:
            genus_owner[sci] = idx
        display = names[0] if names else clean_common(alts[0]) if alts and not is_genus else sci
        named += add(display, names + alts + [sci], idx, 4 if names or (alts and not is_genus) else 5) and bool(names)

    # Hand-added nicknames: "Scientific name = nickname, nickname". Filed under the taxon's genus.
    nick_file = DATA_IN / f"{stem}.nicknames.txt"
    if nick_file.exists():
        for line in nick_file.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            sci, nicks = [x.strip() for x in line.split("=", 1)]
            nicks = [n.strip() for n in nicks.split(",") if n.strip()]
            idx = genus_owner.get(sci.split()[0])
            if idx is None:
                print(f"  {stem}.nicknames.txt: no place for '{sci}' (genus not found)")
                continue
            add(nicks[0], nicks + [sci], idx, 4)
    out_dir = DATA_OUT / f"{stem}-x"
    out_dir.mkdir(exist_ok=True)
    for old in out_dir.glob("*.json"):
        old.unlink()
    for letter, entries in shards.items():
        (out_dir / f"{letter}.json").write_text(json.dumps(entries, ensure_ascii=False, separators=(",", ":")))
    size = sum(f.stat().st_size for f in out_dir.glob("*.json")) // 1024
    print(f"  + {count.get(0, 0):,} Wikidata taxa ({named:,} with common names) in {len(shards)} files, {size} KB")
    return f"data/{stem}-x", {str(k): v for k, v in count.items()}


def main():
    DATA_OUT.mkdir(exist_ok=True)
    roots, all_problems = [], []
    for f in sorted(p for p in DATA_IN.glob("*.txt") if "." not in p.stem):
        nodes, problems = parse(f)
        all_problems += problems
        if not nodes:
            continue
        depth = {0: 0}
        for i, n in enumerate(nodes[1:], 1):
            depth[i] = depth[n[2]] + 1
        aliases = sum(len(n[3]) for n in nodes)
        out = DATA_OUT / f"{f.stem}.json"
        print(f"{f.stem:12} {len(nodes) - 1:5} answers {aliases:5} variants  depth {max(depth.values())}")
        ext_dir, ext_count = build_ext(f.stem, nodes)
        tree = {"root": nodes[0][0], "nodes": nodes}
        if ext_dir:
            tree.update(extDir=ext_dir, extCount=ext_count)
        out.write_text(json.dumps(tree, ensure_ascii=False, separators=(",", ":")))
        roots.append({"file": f"data/{f.stem}.json", "name": nodes[0][0], "count": len(nodes) - 1 + ext_count.get("0", 0)})
    (DATA_OUT / "roots.json").write_text(json.dumps(roots))
    css = (SRC / "base.css").read_text()
    js = (SRC / "match.js").read_text()
    page = (SRC / "zoom.src.html").read_text().replace("/*BASE_CSS*/", css).replace("/*ENGINE*/", js)
    (ROOT / "zoom.html").write_text(page)
    print(f"zoom.html {len(page) // 1024} KB")
    if all_problems:
        print(f"\n{len(all_problems)} problems:")
        for p in all_problems[:40]:
            print("  " + p)
    return 1 if any("unparsable" in p or "jumps" in p for p in all_problems) else 0


if __name__ == "__main__":
    sys.exit(main())
