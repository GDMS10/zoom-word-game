"""Download animal taxa from Wikidata (QLever SPARQL endpoint) in two bulk queries.

  zoom-data/wd/higher.tsv  every animal taxon ranked above species: qid, scientific name, rank, parent qid,
                           plus English common name / label / alternative label when present
  zoom-data/wd/names-*.tsv English common names, labels and alternative labels of any taxon

build.py walks each taxon's parents up to the nearest taxon named in zoom-data/animal.taxa.txt.
Two big queries instead of one per taxon keeps us inside the public endpoint's rate limit.
Run:  python3 fetch_taxa.py            (retries every 5 minutes while rate limited)
"""
import pathlib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).parent
OUT = ROOT / "zoom-data" / "wd"
ENDPOINT = "https://qlever.dev/api/wikidata"

PREFIX = """PREFIX wdt: <http://www.wikidata.org/prop/direct/>
PREFIX wd: <http://www.wikidata.org/entity/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
"""
# The public endpoint stops any query after 30 s (and reports that as HTTP 429), so no transitive
# "descendant of Animalia" walk here: fetch plain parent edges and names for all taxa, and let build.py
# walk the tree locally. Non-animals are dropped there because they never reach an animal anchor.
BASE = "?x wdt:P225 ?sci . ?x wdt:P171 ?p . OPTIONAL { ?x wdt:P105 ?rank }"
QUERIES = {
    # skeleton: every taxon ranked above species (species Q7432, subspecies Q68947, variety Q767728, form Q279749)
    "higher": PREFIX + """SELECT ?x ?sci ?rank ?p WHERE {
  ?x wdt:P105 ?rank . FILTER(?rank NOT IN (wd:Q7432, wd:Q68947, wd:Q767728, wd:Q279749))
  ?x wdt:P171 ?p . ?x wdt:P225 ?sci . }""",
    # English names of any taxon, with its parent so named species join the tree
    "names-cn": PREFIX + "SELECT ?x ?sci ?rank ?p ?cn WHERE { ?x wdt:P1843 ?cn . FILTER(LANG(?cn) = \"en\") " + BASE + " }",
    "names-a": PREFIX + "SELECT ?x ?sci ?p ?a WHERE { ?x wdt:P225 ?sci . ?x skos:altLabel ?a . FILTER(LANG(?a) = \"en\") FILTER(?a != STRLANG(?sci, \"en\")) ?x wdt:P171 ?p . }",
    # English labels (rdfs:label) are skipped: across all species that query passes the 30 s limit,
    # and taxa whose label is a real common name almost always carry it as P1843 or an alt label too.
}


def download(name, query):
    dest = OUT / f"{name}.tsv"
    if dest.exists() and dest.stat().st_size > 1000:
        print(f"{name}: already downloaded ({dest.stat().st_size // 1_000_000} MB)")
        return
    body = urllib.parse.urlencode({"query": query}).encode()
    while True:
        t = time.time()
        try:
            req = urllib.request.Request(ENDPOINT, data=body, headers={"Accept": "text/tab-separated-values", "Content-Type": "application/x-www-form-urlencoded", "User-Agent": "zoom-word-game-builder"})
            with urllib.request.urlopen(req, timeout=1800) as r, open(dest.with_suffix(".part"), "wb") as f:
                while chunk := r.read(1 << 20):
                    f.write(chunk)
            dest.with_suffix(".part").rename(dest)
            rows = sum(1 for _ in open(dest, encoding="utf-8")) - 1
            print(f"{name}: {rows:,} rows in {time.time() - t:.0f}s", flush=True)
            return
        except urllib.error.HTTPError as e:
            msg = e.read()[:300].decode("utf-8", "replace")
            if e.code != 429 or "timed out" in msg:
                raise SystemExit(f"{name}: HTTP {e.code}: {msg}")
            print(f"{name}: rate limited, retrying in 5 minutes ({time.strftime('%H:%M')})", flush=True)
            time.sleep(300)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for name, query in QUERIES.items():
        download(name, query)
        time.sleep(5)


if __name__ == "__main__":
    sys.exit(main())
