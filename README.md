# Zoom

A word game about getting more and more specific before the clock runs out.

### ▶ [Play it here](https://gdms10.github.io/zoom-word-game/)

[![A round of Zoom](docs/zoom.png)](https://gdms10.github.io/zoom-word-game/)

Start with something broad, like **Food**. Name something narrower: **Fruit**, then **Citrus**, then **Buddha's hand**. Rarer and deeper answers score more. You have 90 seconds, and you lose the run if you don't bank your points in time.

## How it works

- **About 242,000 accepted answers** in six categories: animals, clothing, food, instruments, sports and vehicles.
- **Forgiving matching.** It accepts other names and spellings, and corrects typos to the closest real answer.
- **Fast loading.** Most of the animal names are split into files by letter and downloaded only when needed.

## Where things are

- `src/match.js`: answer matching and typo correction
- `src/zoom.src.html`: the game
- `zoom-data/`: the category trees, as indented text
- `data/`: the built files the game loads
- `fetch_taxa.py`: downloads the animal names
- `build.py`: rebuilds `data/` and the game page

To run it, use `python3 -m http.server 8000` and open http://localhost:8000.

Animal names come from [Wikidata](https://www.wikidata.org) (CC0). Built with AI coding help from Claude.
