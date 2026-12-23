# AI-News-Engine
AI-powered Ukrainian news platform focused on AI models and agents, machine learning, robotics, quantum computing, AI processors, autonomous systems, and practical technology breakthroughs. Open-source automation project.

## News fetcher

Run the `Technology News Fetcher` workflow manually from GitHub Actions. It collects from the free Microsoft, OpenAI, Google AI, Ars Technica, TechCrunch, and The Verge feeds, then writes `news.json` with `status`, `news`, and per-source `errors`. A missing source is recorded while available sources continue; the workflow fails only when every source is unavailable.

Only items published within the last 72 hours that describe a relevant technology and a development or innovation are eligible. The fetcher evaluates both the title and available RSS/Atom description. Its explainable, offline ranking adds points for topic relevance (core AI: 5; robotics, quantum, chips, autonomy, or automation: 4; another configured topic: 3), novelty (strong development: 4; other development cue: 2), significance (major breakthrough/discovery: 3; new technology: 1), practical-use signals (up to 2), future-impact signals (up to 2), and freshness (1–3). Ordinary legal, political, scandal, crime, advertising, earnings, and routine-update coverage is excluded unless it also reports a significant, directly relevant technology development. Company names or a bare AI mention alone do not qualify.

Eligible items are ordered by score, then publication time. Duplicate links and titles are removed, and at most `news_per_day` stories are selected; the fetcher does not add unrelated items to fill the limit, so `news` may be empty. The `news.json` fields remain `status`, `news`, and per-source `errors`, with each story retaining `source`, `title`, `link`, and `published`.

## Ukrainian video scripts

Generate one structured Ukrainian script JSON file for each ranked story in `news.json`:

```sh
export OPENAI_API_KEY="your-api-key"
python news_script_generator.py --input news.json --output-dir scripts
```

The generator fetches each linked HTTPS article, extracts its readable paragraphs, and asks the configured Chat Completions model to write a 2–5 minute voiceover with an introduction, explanation, significance, practical implications, future impact, and conclusion. Set `AI_NEWS_SCRIPT_MODEL` or pass `--model` to select a model; the default is `gpt-4o-mini`. Generation requires an API key and may incur provider charges.

Each JSON file preserves the ranked order in its filename and contains the six narration sections, exact source-evidence excerpts, a combined `voiceover_text`, estimated duration, source metadata, and a scene-by-scene visual plan. The generator rejects evidence quotes not found verbatim in the article and visual plans that suggest source media. Because licensing cannot be inferred from `news.json`, it requests original AI-generated visuals only. Evidence matching helps detect unsupported output but does not prove that every paraphrase is correctly entailed; review generated scripts against their linked articles before publishing. Article pages that cannot be fetched or parsed, invalid model responses, and generation errors stop the run with an explicit error. News collection and ranking are unchanged.
