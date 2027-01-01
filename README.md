# AI-News-Engine
AI-powered Ukrainian news platform focused on AI models and agents, machine learning, robotics, quantum computing, AI processors, autonomous systems, and practical technology breakthroughs. Open-source automation project.

## News fetcher

Run the `Technology News Fetcher` workflow manually from GitHub Actions. It collects from the official Microsoft, OpenAI, Google AI, and NVIDIA RSS feeds, then writes `news.json` with `status`, `news`, and per-source `errors`. Anthropic's official newsroom did not expose a working RSS/Atom feed when checked, so it is not configured rather than using an unverified URL. A missing source is recorded while available sources continue; the workflow fails only when every source is unavailable.

Only items published within the last 72 hours that describe a relevant technology and a development or innovation are eligible. The fetcher evaluates both the title and available RSS/Atom description. Its explainable, offline ranking adds points for topic relevance (core AI: 5; robotics, quantum, chips, autonomy, or automation: 4; another configured topic: 3), novelty (strong development: 4; other development cue: 2), significance (major breakthrough/discovery: 3; new technology: 1), practical-use signals (up to 2), future-impact signals (up to 2), and freshness (1–3). Ordinary legal, political, scandal, crime, advertising, earnings, and routine-update coverage is excluded unless it also reports a significant, directly relevant technology development. Company names or a bare AI mention alone do not qualify.

Eligible items are ordered by score, then publication time. Duplicate links and titles are removed, and at most `news_per_day` stories are selected; the fetcher does not add unrelated items to fill the limit, so `news` may be empty. The `news.json` fields remain `status`, `news`, and per-source `errors`, with each story retaining `source`, `title`, `link`, and `published`.

## Ukrainian video scripts

Generate one structured Ukrainian script JSON file for each ranked story in `news.json`.
The generator fetches each HTTPS article once, extracts readable paragraphs, and can use
either the multi-step local Ollama pipeline or the original single-response flow.

### Generation modes

- `staged` runs fact and quote extraction, six-section planning, one-at-a-time section
  generation, script assembly, and visual-plan generation. It is the default for the
  Ollama backend and is intended for local 3–4B models.
- `legacy` keeps the original single-response script generation. It remains the default
  for the OpenAI backend and can also be explicitly selected with Ollama.
- `--generation-mode staged` is supported only with `--backend ollama`. The mode is
  selected automatically when omitted: staged for Ollama, legacy for OpenAI.

The staged pipeline makes about nine local model requests per story, with up to one
additional retry for each short narration section. Section targets include an
approximately 25% buffer over each unchanged minimum; the retry reports the actual
word count, minimum, and recommended target. It fails explicitly if fewer than six
distinct verified facts are available, a section cannot meet its planned target, or
assembled narration is outside 260–650 words. Duration is calculated at 130 words
per minute and must be 120–300 seconds.
Section planning scores candidate facts by section relevance; Python selects a
maximum-relevance assignment with no fact reused across sections and stops if six
distinct relevant assignments cannot be found.

### Lightweight local text generator

`ai_script_engine.py` is a separate, single-request alternative that uses the
existing protected article fetcher and local Ollama. It supports `qwen2.5:3b`
(default) and `qwen3:4b`. It writes one
UTF-8 `.txt` script per story under `scripts-simple`. It recommends 45–90 seconds
for short articles, 2–3 minutes for standard articles, and 3–5 minutes for large
articles. These are prompt targets, not word-count gates: concise, meaningful scripts
are kept without padding. Repeated sentences and duration/style issues become editorial
notes; they do not block a draft or trigger automatic deletion. Unverified numbers,
translated or unmatched quotations, and paraphrase accuracy are recorded for manual
fact-checking. Each text draft has a `.review.json` sidecar and is never published
automatically. Empty or malformed Ollama responses still fail, and existing outputs
are not overwritten. The generator checks Ollama's `done_reason`, sentence and word
boundaries, and whether the ending contains a substantive conclusion. Incomplete
responses are saved unchanged with `status: "incomplete"` in the review sidecar,
blocked from voiceover/publication handoff, and cause the CLI to return a failure
status.

```powershell
py -3.14 -X utf8 .\ai_script_engine.py --input .\news.json --output-dir .\scripts-simple --limit 1
```

Select the alternate model with `--model qwen3:4b`.

For the legacy OpenAI backend, set `AI_NEWS_SCRIPT_MODEL` or pass `--model`; its default
is `gpt-4o-mini`. This backend requires `OPENAI_API_KEY` and may incur provider charges.
No API key or paid service is required for local Ollama.

### Local Ollama backend (Windows 11)

Ollama must be installed, running locally, and have the selected model already
downloaded. The generator uses only `http://127.0.0.1:11434/api/chat`; its address is
fixed in the script and cannot be changed through config or CLI. Install Ollama for
Windows from [ollama.com/download](https://ollama.com/download). Set its listener to
loopback in PowerShell:

```powershell
[Environment]::SetEnvironmentVariable("OLLAMA_HOST", "127.0.0.1:11434", "User")
```

Quit Ollama from the system tray and reopen it so the setting takes effect. Confirm that its listening address is exactly `127.0.0.1` (not `0.0.0.0` or `::`):

```powershell
Get-NetTCPConnection -LocalPort 11434 -State Listen | Select-Object LocalAddress, LocalPort
```

Qwen3 4B (`qwen3:4b`) is the default and recommended first model to try; actual memory
use depends on the Ollama build and installed model quantization. The generator requests
a 12,288-token context, disables Qwen3 thinking with `think: false`, and caps each
response at 3,072 generated tokens. Confirm the model is installed with `ollama list`.
Close other GPU-heavy applications if Ollama cannot load it. The generator does not
download models automatically.

```powershell
ollama list
py -3.14 -X utf8 .\news_script_generator.py --backend ollama --generation-mode staged --model qwen3:4b --input .\news.json --output-dir .\scripts
```

Use `--generation-mode legacy` to select the original single-response flow with Ollama.
Keep port `11434` off public interfaces; do not expose it through port forwarding, a
tunnel, or a reverse proxy. Article URLs and redirects are checked against DNS, and
connections are pinned to resolved public IPs to prevent access to private, local, or
service networks. Article extraction uses readable `article`/`main` content, standard
article-body containers, JSON-LD `articleBody`, and paragraph fallback. It does not
authenticate, solve CAPTCHAs, or bypass access restrictions.

Both modes save the same JSON shape: `source`, `language`, `duration_seconds`,
`sections`, `voiceover_text`, `visual_plan`, `visual_asset_policy`, and `generated_at`.
The visual plan is text only and requests original AI-generated concepts, not images,
video, or unlicensed source media.

Exact-quote checks confirm that cited excerpts occur verbatim in the fetched article;
they do not prove that every paraphrase or visual description is logically entailed by
its evidence. The model can still make unsupported interpretations. Review generated
scripts against their source articles before publishing. Invalid model output,
insufficient evidence, inaccessible articles, and failed validation stop generation
with an error; scripts are not padded with invented or repeated claims. Fact extraction
asks Ollama to select IDs for exact sentence spans; Python inserts the corresponding
source text as the quote. It splits long article text at paragraph and sentence
boundaries, includes a small amount of preceding context, and makes at most six local
Ollama requests per article. The six-fact minimum is still enforced after quote
verification and deduplication. News collection and ranking are unchanged.

## Ukrainian video production modes (planning only)

`video_pipeline.py` provides per-story mode selection and permission checks. Set
`video_mode` on a news item to `ORIGINAL_VIDEO_UA`, `HYBRID_VIDEO`, or
`AI_GENERATED_VIDEO`. If the field is absent, the planning module uses
`AI_GENERATED_VIDEO`, which does not rely on source video.

`ORIGINAL_VIDEO_UA` is only selected when the news item includes an explicit
`original_video_permission` record, for example:

```json
{
  "video_mode": "ORIGINAL_VIDEO_UA",
  "original_video_permission": {
    "confirmed": true,
    "basis": "license",
    "evidence": "https://example.test/license"
  }
}
```

`basis` must be `license` or `written_permission`, and `evidence` must identify
the license or permission record. A publisher's official website or a news source
field alone is not permission. If confirmation is absent or invalid, the plan
falls back to `HYBRID_VIDEO` and does not permit the original video. Original-video
plans preserve the source duration; the other modes mark duration as content-determined
and do not prescribe artificial trimming.

This is an architecture and planning layer only. It does not yet create scripts,
translate or synthesize narration, produce subtitles or visuals, assemble or render
videos, verify rights documents, or publish anything. Those components require
separate implementation and testing; a successful plan is not a completed video.

## Editorial news filter

`news_editor.py` ranks news locally and deterministically; it uses no paid API or
model. It reads only each item's original `title`, `source`, and `link`, and returns
the original news dictionaries unchanged. Candidate links must use HTTPS and a domain
under the official source's registered domain (Microsoft, OpenAI, Google, or NVIDIA),
and the `source` label must match that source. This static check does not follow
redirects or independently verify article contents.

The score includes broad-audience interest, practical value, novelty, impact scope,
video potential, and a priority-topic bonus. Priority topics are AI, useful
technologies, robotics, medicine, space, and scientific discoveries. Narrow business
or technical terms incur a penalty unless the headline also signals broad significance.
Stories below the minimum score or without a matched priority topic are excluded.
The filter returns at most three stories; equal scores preserve input order, and no
eligible stories produce an empty list.

To insert the filter after news collection and before handing stories to a script
generator, pass the loaded `news.json` document through `filter_news_document`:

```python
import json
from news_editor import filter_news_document

with open("news.json", encoding="utf-8") as file:
    news_document = json.load(file)

editorial_document = filter_news_document(news_document)
# Pass editorial_document["news"] to the next pipeline stage.
```

The returned document preserves the `status`, `news`, and `errors` envelope used by
`news.json`. This module does not fetch sources, rewrite headlines, invent facts, or
modify the existing fetcher or script generators. An illustrative eligible headline
used by the tests is synthetic, not a report about a real event.
