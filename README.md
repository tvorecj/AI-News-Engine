# AI-News-Engine
AI-powered Ukrainian news platform covering artificial intelligence, Microsoft Copilot, Windows, and technological innovations. Open-source automation project.

## News fetcher

Run the `Technology News Fetcher` workflow manually from GitHub Actions. It writes `news.json` with `status`, `news`, and per-source `errors`. A missing source is recorded while available sources continue; the workflow fails only when every source is unavailable. News is limited to the last 72 hours, deduplicated by link, and sorted newest first.
