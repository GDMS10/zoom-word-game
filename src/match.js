// Zoom answer engine. No AI: answers are matched against fixed category trees.
// Each tree is {root, nodes: [[name, commonness, parentIndex, aliases[]], ...]}, node 0 is the root.
// Matching: normalize (case, accents, punctuation, articles), singularize, ignore spaces,
// then autocorrect to the closest known answer.
const Match = (() => {
  function norm(s) {
    return String(s).normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase()
      .replace(/&/g, " and ").replace(/['\u2019`]/g, "").replace(/[^a-z0-9]+/g, " ").trim()
      .replace(/^(a|an|the) /, "");
  }
  function singularWord(w) {
    if (w.length <= 3) return w;
    if (/ies$/.test(w)) return w.slice(0, -3) + "y";
    if (/ves$/.test(w)) return w.slice(0, -3) + "f";
    if (/(ches|shes|sses|xes|zes|oes)$/.test(w)) return w.slice(0, -2);
    if (/[^s]s$/.test(w)) return w.slice(0, -1);
    return w;
  }
  // All lookup keys for one string: as typed, last word singular, every word singular; each also without spaces.
  function keys(s) {
    const n = norm(s);
    if (!n) return [];
    const words = n.split(" ");
    const lastSing = [...words.slice(0, -1), singularWord(words[words.length - 1])].join(" ");
    const allSing = words.map(singularWord).join(" ");
    const out = new Set();
    for (const k of [n, lastSing, allSing]) { out.add(k); out.add(k.replace(/ /g, "")); }
    return [...out];
  }

  // QWERTY neighbours: same row left/right, plus the keys touching it in the rows above and below.
  const ROWS = ["qwertyuiop", "asdfghjkl", "zxcvbnm"];
  const NEAR = {};
  ROWS.forEach((row, r) => [...row].forEach((ch, i) => {
    const s = (NEAR[ch] = new Set([row[i - 1], row[i + 1]]));
    if (r > 0) { s.add(ROWS[r - 1][i]); s.add(ROWS[r - 1][i + 1]); }
    if (r < 2) { s.add(ROWS[r + 1][i - 1]); s.add(ROWS[r + 1][i]); }
    s.delete(undefined);
  }));
  // Typo distance between what was typed (a) and a known answer (b): every wrong, missing or extra letter costs 1,
  // and two swapped letters cost 1. Generous on purpose: autocorrecting to the closest real answer is part of the fun.
  function typoCost(a, b, max) {
    if (Math.abs(a.length - b.length) > max) return max + 1;
    const n = a.length, m = b.length;
    const d = Array.from({ length: n + 1 }, (_, i) => { const r = new Array(m + 1).fill(0); r[0] = i; return r; });
    for (let j = 1; j <= m; j++) d[0][j] = j;
    for (let i = 1; i <= n; i++) {
      let rowBest = Infinity;
      for (let j = 1; j <= m; j++) {
        const x = a[i - 1], y = b[j - 1];
        let v = Math.min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (x === y ? 0 : 1));
        if (i > 1 && j > 1 && x === b[j - 2] && a[i - 2] === y) v = Math.min(v, d[i - 2][j - 2] + 1); // swapped pair
        d[i][j] = v;
        if (v < rowBest) rowBest = v;
      }
      if (rowBest > max) return max + 1;
    }
    return d[n][m];
  }
  // How many letters may be off: none for 1-2 letters, then 1, 2, and 3 from 8 letters up.
  const typoBudget = len => (len >= 8 ? 3 : len >= 5 ? 2 : len >= 3 ? 1 : 0);

  function build(data) {
    const nodes = data.nodes.map(([name, c, parent, aliases], i) => ({ i, name, c, parent, aliases: aliases || [], kids: [], depth: 0 }));
    for (const n of nodes) if (n.parent >= 0) { nodes[n.parent].kids.push(n.i); n.depth = nodes[n.parent].depth + 1; }
    // descendant counts, bottom-up (children always come after parents in the file)
    for (let i = nodes.length - 1; i >= 0; i--) {
      const n = nodes[i];
      n.desc = n.kids.reduce((s, k) => s + 1 + nodes[k].desc, 0);
    }
    const index = new Map();       // key -> Set(node index)
    const compactKeys = [];        // [key, nodeIndex] for fuzzy search
    for (const n of nodes) {
      for (const label of [n.name, ...n.aliases]) {
        for (const k of keys(label)) {
          if (!index.has(k)) index.set(k, new Set());
          index.get(k).add(n.i);
        }
        compactKeys.push([norm(label).replace(/ /g, ""), n.i]);
      }
    }
    // ext: extra answers generated from open data (Wikidata genera and species common names), stored as one file per first letter
    // and loaded on demand. extCount[i] = how many extra answers sit somewhere under node i.
    return { root: data.root, nodes, index, compactKeys, extDir: data.extDir || null, extCount: data.extCount || {}, extFiles: {}, extNodes: new Map() };
  }

  const isUnder = (t, i, anc) => { for (let p = t.nodes[i].parent; p >= 0; p = t.nodes[p].parent) if (p === anc) return true; return false; };
  function path(t, i) { const out = []; for (let p = i; p >= 0; p = t.nodes[p].parent) out.unshift(t.nodes[p].name); return out; }
  const knownUnder = (t, i) => t.nodes[i].desc + (t.extCount[i] || 0);

  // Load the extra-answer file for a first letter: {compactKey: [name, parentIndex]}.
  function extFile(t, letter) {
    if (!t.extDir) return Promise.resolve({});
    return (t.extFiles[letter] ??= fetch(`${t.extDir}/${letter}.json`).then(r => (r.ok ? r.json() : {})).catch(() => ({})));
  }
  // Turn an extra answer into a real node (appended to t.nodes) so the rest of the code treats it the same.
  function extNode(t, name, parent, c = 5) {
    const id = parent + ":" + name;
    if (!t.extNodes.has(id)) {
      const n = { i: t.nodes.length, name, c, parent, aliases: [], kids: [], depth: t.nodes[parent].depth + 1, desc: 0, ext: true };
      t.nodes.push(n);
      t.extNodes.set(id, n.i);
    }
    return t.extNodes.get(id);
  }

  // An extra-list entry is [name, parentIndex, commonness] for a new answer, or [name, nodeIndex, c, 1] for
  // another name of a curated node ("Formicidae" for Ant).
  const extHit = (t, e) => (e[3] ? e[1] : extNode(t, e[0], e[1], e[2]));

  function fuzzy(q, entries, max) {
    const hits = [];
    for (const [k, v] of entries) {
      // leaving out a whole word is not a typo: "red crazy ant" must not become "crazy ant"
      if (q.length - k.length >= 3 && q.includes(k)) continue;
      const d = typoCost(q, k, max);
      if (d <= max) hits.push([d, v]);
    }
    return hits;
  }

  // Look up an answer under a parent node.
  // Order: exact match in the curated list, exact match in the extra list, then typo match in both.
  // Returns {kind: "ok", node, typo} | {kind: "elsewhere", node} | {kind: "same"} | {kind: "unknown"}
  // Exact matches only: the curated list first, then the extra list.
  async function exactHits(t, input) {
    const ks = keys(input);
    const hits = new Set();
    for (const k of ks) for (const i of t.index.get(k) || []) hits.add(i);
    if (hits.size === 0 && t.extDir) {
      const q = norm(input).replace(/ /g, "");
      const ext = q ? await extFile(t, /[a-z]/.test(q[0]) ? q[0] : "_") : {};
      for (const k of ks) { const e = ext[k.replace(/ /g, "")]; if (e) hits.add(extHit(t, e)); }
    }
    return hits;
  }

  // "vaquita porpoise", "mako shark", "porpoise vaquita": a known kind plus the name of a group it belongs to.
  // Split off leading or trailing words that name a node, and keep the rest's matches that sit under that node.
  // The group word may itself have a typo ("vaquita porpoize"); groups are always curated nodes, so only the
  // curated keys are searched for it. The kind before or after it must still match exactly.
  async function withGroupWord(t, input) {
    const words = norm(input).split(" ");
    const hits = new Set();
    let typo = false;
    for (const allowTypo of [false, true]) {
      for (let k = 1; k < words.length; k++) {
        for (const [group, rest] of [[words.slice(-k), words.slice(0, -k)], [words.slice(0, k), words.slice(k)]]) {
          const g = group.join(" ");
          const groups = new Set();
          if (!allowTypo) {
            for (const key of keys(g)) for (const i of t.index.get(key) || []) groups.add(i);
          } else {
            // short group words ("amt" for ant) still get one typo: the exact kind beside it keeps this safe
            const gq = g.replace(/ /g, ""), max = Math.max(1, typoBudget(gq.length));
            if (gq.length >= 3) for (const [, i] of fuzzy(gq, t.compactKeys, max)) groups.add(i);
          }
          const kids = [...groups].filter(i => t.nodes[i].kids.length);
          if (!kids.length) continue;
          for (const h of await exactHits(t, rest.join(" "))) {
            if (kids.some(gi => isUnder(t, h, gi))) hits.add(h);
          }
        }
      }
      if (hits.size) { typo = allowTypo; break; }
    }
    return { hits, typo };
  }

  // "amur" while on Leopard means "Amur leopard": try the answer with the name of the current category,
  // or of one of its direct subgroups, added after it. Only answers that sit under that group count.
  async function withImpliedGroup(t, parent, input) {
    const n = norm(input);
    const hits = new Set();
    for (const g of [parent, ...t.nodes[parent].kids]) {
      const node = t.nodes[g];
      if (g === 0 || (!node.kids.length && !t.extCount[g])) continue; // the root's name ("Animal") is never part of an answer
      for (const label of [node.name, ...node.aliases]) {
        for (const h of await exactHits(t, n + " " + norm(label))) if (isUnder(t, h, g)) hits.add(h);
      }
    }
    return hits;
  }

  async function lookup(t, parent, input) {
    let hits = await exactHits(t, input);
    let typo = false;
    const q = norm(input).replace(/ /g, "");
    if (hits.size === 0 && q.length && norm(input).includes(" ")) ({ hits, typo } = await withGroupWord(t, input));
    if (hits.size === 0 && q.length) hits = await withImpliedGroup(t, parent, input);
    if (hits.size === 0) {
      const max = typoBudget(q.length);
      if (max > 0) {
        // Extra answers are filed by first letter, so also search the files for keys next to the first letter.
        const letters = [q[0], ...(NEAR[q[0]] || [])].filter(c => /[a-z]/.test(c));
        const extEntries = t.extDir ? (await Promise.all(letters.map(c => extFile(t, c)))).flatMap(Object.entries) : [];
        // A short typo should not land on an obscure Latin genus nobody meant ("amur" -> Amurus):
        // extra answers without a common name (c 5) are only typo targets for inputs of 8+ letters.
        const extPool = extEntries.filter(([, e]) => e[2] < 5 || q.length >= 8);
        const cands = [
          ...fuzzy(q, t.compactKeys, max),
          ...fuzzy(q, extPool, max).map(([d, e]) => [d, extHit(t, e)]),
        ];
        // Also try it with the current category's name added ("bulet" on Ant -> "bulet ant" -> Bullet ant).
        if (parent !== 0) {
          const pq = q + norm(t.nodes[parent].name).replace(/ /g, ""), pmax = typoBudget(q.length);
          const near = ([, i]) => isUnder(t, i, parent);
          cands.push(...fuzzy(pq, t.compactKeys, pmax).filter(near),
            ...fuzzy(pq, extPool, pmax).map(([d, e]) => [d, extHit(t, e)]).filter(near));
        }
        // Prefer the closest match inside the current category; otherwise the closest anywhere.
        const inside = cands.filter(([, i]) => isUnder(t, i, parent) || i === parent);
        // Outside the current category the match must be one letter closer than usual, so wild guesses
        // are not read as some unrelated animal.
        const outMax = Math.max(1, max - 1);
        const pool = inside.length ? inside : cands.filter(([d]) => d <= outMax);
        const best = Math.min(...pool.map(([d]) => d));
        pool.filter(([d]) => d === best).forEach(([, i]) => hits.add(i));
        typo = hits.size > 0;
      }
    }
    if (hits.size === 0) return { kind: "unknown" };
    if (hits.has(parent)) return { kind: "same" };
    const under = [...hits].filter(i => isUnder(t, i, parent));
    if (under.length) {
      // exact hits: the shallowest; typo ties: the more common answer first
      under.sort((a, b) => (typo ? t.nodes[a].c - t.nodes[b].c : 0) || t.nodes[a].depth - t.nodes[b].depth);
      return { kind: "ok", node: t.nodes[under[0]], typo };
    }
    const any = [...hits].sort((a, b) => t.nodes[a].depth - t.nodes[b].depth)[0];
    return { kind: "elsewhere", node: t.nodes[any], typo };
  }

  // A stable id for a node: its path, slugged.
  const nodeKey = (t, i) => path(t, i).map(s => norm(s).replace(/ /g, "-")).join(".").slice(0, 180);

  return { norm, keys, build, lookup, path, nodeKey, isUnder, knownUnder };
})();

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}
