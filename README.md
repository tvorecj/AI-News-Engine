# AI-News-Engine
AI-powered Ukrainian news platform covering artificial intelligence, Microsoft Copilot, Windows, and technological innovations. Open-source automation project.

## News fetcher

Run the `Technology News Fetcher` workflow manually from GitHub Actions. It collects from free Microsoft, OpenAI, Google AI, Ars Technica, TechCrunch, and The Verge feeds, then writes `news.json` with `status`, `news`, and per-source `errors`. A missing source is recorded while available sources continue; the workflow fails only when every source is unavailable. News is limited to the last 72 hours, deduplicated by normalized link and title, ranked by the topics in `config.json` (newest first for ties), and limited to `news_per_day` items.
