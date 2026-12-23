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

The generator fetches each linked HTTPS article, extracts its readable paragraphs, and asks the configured Chat Completions model to write a source-grounded voiceover with an introduction, explanation, significance, practical implications, future impact, and conclusion. Main scripts are preferred at 260–650 words; when the source is too limited, 120–259 words are allowed. Set `AI_NEWS_SCRIPT_MODEL` or pass `--model` to select a model; the default is `gpt-4o-mini`. Generation requires an API key and may incur provider charges.

### Local Ollama backend (Windows 11)

The Ollama backend uses only `http://127.0.0.1:11434/api/chat`; its address is fixed in the script and cannot be changed through config or CLI. Install Ollama for Windows from [ollama.com/download](https://ollama.com/download). Set its listener to loopback in PowerShell:

```powershell
[Environment]::SetEnvironmentVariable("OLLAMA_HOST", "127.0.0.1:11434", "User")
```

Quit Ollama from the system tray and reopen it so the setting takes effect. Confirm that its listening address is exactly `127.0.0.1` (not `0.0.0.0` or `::`):

```powershell
Get-NetTCPConnection -LocalPort 11434 -State Listen | Select-Object LocalAddress, LocalPort
```

For an NVIDIA RTX 3060 with 6 GB VRAM, Qwen3 4B is the recommended local model. The generator defaults to `qwen3:4b`, requests a 12,288-token context, disables Qwen3's thinking output with the `/api/chat` `think: false` option, and caps generation at 3,072 tokens; actual memory use depends on the Ollama build and installed model quantization. Close other GPU-heavy applications if Ollama cannot load the model. If a response is invalid, diagnostics report `done_reason`, `eval_count`, content length, JSON validity, and whether the generation limit may have truncated the response. They never include article text, response content, or model thinking. Download the model explicitly, then run the generator:

```powershell
ollama pull qwen3:4b
ollama list
python .\news_script_generator.py --backend ollama --input news.json --output-dir scripts
```

The generator does not download models and does not require `OPENAI_API_KEY` or a paid API for Ollama. Ollama receives a JSON Schema for the required six sections and visual plan. Every section, including practical implications, future impact, and conclusion, must include at least one exact quote found in the original article. Main scripts are preferred at 260–650 words; if the source lacks enough verified information, a 120–259-word script may be used instead of padding. Scripts below 120 words are rejected. Section regeneration is guarded: it may not replace a section with shorter or unchanged narration. A response missing evidence gets one retry that requests only the affected sections; that retry may not shorten the affected text. Other malformed or invalid responses get one full retry. Every retry still checks quotes against the article verbatim. The output adds `script_type` (`short` or `standard`) and estimates `duration_seconds` from 130 words per minute. Existing result fields and JSON structure remain compatible. Keep port `11434` off public interfaces; do not expose it through port forwarding, a tunnel, or a reverse proxy. Article URLs and each redirect are checked against DNS, and connections are pinned to resolved public IPs to prevent access to private, local, or service networks.

Each JSON file preserves the ranked order in its filename and contains the six narration sections, exact source-evidence excerpts, a combined `voiceover_text`, estimated duration, source metadata, and a scene-by-scene visual plan. The generator rejects evidence quotes not found verbatim in the article and visual plans that suggest source media. Because licensing cannot be inferred from `news.json`, it requests original AI-generated visuals only. Evidence matching helps detect unsupported output but does not prove that every paraphrase is correctly entailed; review generated scripts against their linked articles before publishing. Article pages that cannot be fetched or parsed, invalid model responses, and generation errors stop the run with an explicit error. News collection and ranking are unchanged.
