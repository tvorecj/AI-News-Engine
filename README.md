# AI-News-Engine
AI-powered Ukrainian news platform focused on AI models and agents, machine learning, robotics, quantum computing, AI processors, autonomous systems, and practical technology breakthroughs. Open-source automation project.

## News fetcher

Run the `Technology News Fetcher` workflow manually from GitHub Actions. It collects from the free Microsoft, OpenAI, Google AI, Ars Technica, TechCrunch, and The Verge feeds, then writes `news.json` with `status`, `news`, and per-source `errors`. A missing source is recorded while available sources continue; the workflow fails only when every source is unavailable.

Only items published within the last 72 hours that describe a relevant technology and a development or innovation are eligible. The fetcher evaluates both the title and available RSS/Atom description. Its explainable, offline ranking adds points for topic relevance (core AI: 5; robotics, quantum, chips, autonomy, or automation: 4; another configured topic: 3), novelty (strong development: 4; other development cue: 2), significance (major breakthrough/discovery: 3; new technology: 1), practical-use signals (up to 2), future-impact signals (up to 2), and freshness (1–3). Ordinary legal, political, scandal, crime, advertising, earnings, and routine-update coverage is excluded unless it also reports a significant, directly relevant technology development. Company names or a bare AI mention alone do not qualify.

Eligible items are ordered by score, then publication time. Duplicate links and titles are removed, and at most `news_per_day` stories are selected; the fetcher does not add unrelated items to fill the limit, so `news` may be empty. The `news.json` fields remain `status`, `news`, and per-source `errors`, with each story retaining `source`, `title`, `link`, and `published`.
