"""Deterministic editorial ranking for official-source technology news."""

import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Mapping, Optional, Tuple
from urllib.parse import urlsplit


MAX_STORIES = 3
MINIMUM_EDITORIAL_SCORE = 8

OFFICIAL_SOURCE_DOMAINS = {
    "Microsoft": ("microsoft.com",),
    "OpenAI": ("openai.com",),
    "Google AI": ("blog.google",),
    "NVIDIA": ("nvidia.com",),
    "Meta": ("about.fb.com",),
    "Samsung": ("samsung.com",),
    "Mistral AI": ("mistral.ai",),
    "Amazon AWS": ("aws.amazon.com",),
    "Apple": ("apple.com",),
    "IBM": ("ibm.com",),
    "Ollama": ("ollama.com",),
    "Hugging Face": ("huggingface.co",),
    "ComfyUI": ("blog.comfy.org",),
    "GitHub Copilot": ("github.blog", "blog.github.com"),
    "GitHub Changelog": ("github.blog", "blog.github.com"),
    "Google Research": ("research.google",),
    "Salesforce": ("salesforce.com",),
    "Databricks": ("databricks.com",),
    "ElevenLabs": ("elevenlabs.io",),
    "Anthropic": ("anthropic.com",),
    "Adobe Developer": ("blog.developer.adobe.com",),
    "Qualcomm": ("qualcomm.com",),
    "Alibaba Qwen": ("qwen.ai",),
    "DeepSeek": ("deepseek.com",),
    "MiniMax": ("minimax.io",),
    "SenseTime": ("sensetime.com",),
}

PRIORITY_TOPICS = {
    "штучний інтелект": (
        "artificial intelligence",
        "machine learning",
        "generative ai",
        "large language model",
        "language model",
        "ші",
        "штучн* інтелект",
        "нейромереж*",
        "chatgpt",
        "gpt",
        "ai",
    ),
    "смартфони та застосунки": (
        "app",
        "application",
        "mobile phone",
        "smartphone",
        "smart phone",
        "смартфон*",
        "мобільн* телефон*",
        "застосунк*",
        "додат*",
    ),
    "кібербезпека": (
        "cybersecurity",
        "cyber security",
        "cyberattack",
        "data breach",
        "malware",
        "phishing",
        "ransomware",
        "кібербезпек*",
        "кібератак*",
        "виток* даних",
        "шкідлив* програм*",
        "фішинг*",
    ),
    "електромобілі та акумулятори": (
        "battery",
        "batteries",
        "electric car",
        "electric vehicle",
        "ev",
        "акумулятор*",
        "батар*",
        "електромобіл*",
        "електричн* автомобіл*",
    ),
    "корисні технології": (
        "assistive",
        "device",
        "translation",
        "accessibility",
        "доступн*",
        "переклад*",
        "пристр*",
    ),
    "робототехніка": ("robot*", "робот*"),
    "квантові технології": (
        "quantum",
        "квантов*",
    ),
    "медицина": (
        "healthcare",
        "medical",
        "medicine",
        "patient*",
        "surgery",
        "лікар*",
        "медицин*",
        "пацієнт*",
        "хірург*",
    ),
    "космос": (
        "astronom*",
        "cosmic",
        "planet*",
        "rocket*",
        "space",
        "космос*",
        "планет*",
        "ракет*",
    ),
    "наукові відкриття": (
        "discovery",
        "discover*",
        "research*",
        "scientific",
        "дослідж*",
        "відкрит*",
        "наук*",
    ),
}

WIDE_AUDIENCE_TERMS = (
    "everyday",
    "everyone",
    "for people",
    "for the public",
    "consumer",
    "wide adoption",
    "доступн* для всіх",
    "для всіх",
    "люд*",
    "щоденн*",
)

PRACTICAL_VALUE_TERMS = (
    "assist",
    "help*",
    "improve",
    "protect",
    "reduce",
    "save time",
    "treat",
    "block*",
    "detect*",
    "enable*",
    "diagnos*",
    "заряджа*",
    "захищ*",
    "допомага*",
    "допомож*",
    "виявля*",
    "блоку*",
    "покращ*",
    "прискор*",
    "зменш*",
    "лікув*",
    "заощад*",
    "діагност*",
)

TECHNOLOGY_METRIC_TERMS = (
    "accuracy",
    "battery life",
    "efficiency",
    "performance",
    "processing time",
    "range",
    "speed",
    "throughput",
    "час автономн*",
    "дальн* ходу",
    "ефективн*",
    "продуктивн*",
    "пропускн* здатн*",
    "ресурс робот*",
    "точніст*",
    "триваліст* робот*",
    "швидкоді*",
    "швидкіст*",
)

TECHNOLOGY_GAIN_TERMS = (
    "faster",
    "higher",
    "improv*",
    "increase*",
    "longer",
    "reduce*",
    "shorter",
    "double*",
    "triple*",
    "twice",
    "більш* точн*",
    "вдвічі",
    "довш*",
    "збільш*",
    "підвищ*",
    "покращ*",
    "прискор*",
    "скороч*",
    "точніш*",
    "швидш*",
)

NOVELTY_TERMS = (
    "breakthrough",
    "develop*",
    "discovered",
    "first",
    "introduc*",
    "launch*",
    "new",
    "novel",
    "unprecedented",
    "unveil*",
    "оновлен*",
    "розроб*",
    "вперше",
    "нов*",
    "прорив*",
    "створ*",
    "представ*",
    "запуст*",
)

BROAD_IMPACT_TERMS = (
    "global",
    "worldwide",
    "everyday",
    "public",
    "patients",
    "широк* використан*",
    "люд*",
    "пацієнт*",
    "світ*",
)

VIDEO_POTENTIAL_TERMS = (
    "astronaut*",
    "car crash",
    "electric car",
    "microscope",
    "robot*",
    "rocket*",
    "satellite*",
    "spacecraft",
    "смартфон*",
    "електромобіл*",
    "surgery",
    "telescope",
    "робот*",
    "ракета*",
    "супутник*",
    "телескоп*",
)

NARROW_BUSINESS_TERMS = (
    "acquisition",
    "board",
    "ceo",
    "earnings",
    "annual report",
    "annual results",
    "funding",
    "financial",
    "finance",
    "financial results",
    "fundraising",
    "funding round",
    "initial public offering",
    "ipo",
    "investor*",
    "investment round",
    "market cap",
    "market capitalization",
    "merger",
    "net income",
    "partnership",
    "quarterly",
    "quarterly report",
    "quarterly results",
    "revenue*",
    "profit*",
    "seed round",
    "series a",
    "series b",
    "share price",
    "shares",
    "stock",
    "valuation",
    "venture capital",
    "вартість компанії",
    "фінансов* звіт*",
    "інвестиці* раунд*",
    "інвестор*",
    "оцінк* вартост*",
    "прибут*",
    "первинн* публічн* розміщенн*",
    "раунд фінансуванн*",
    "ринков* капіталізаці*",
    "керівництв*",
    "партнерств*",
    "фінанс* послуг*",
    "фінансов*",
    "акці*",
    "звітн* квартал*",
    "звітн* річн*",
    "виручк*",
)

NARROW_TECHNICAL_TERMS = (
    "api",
    "benchmark",
    "developer preview",
    "firmware",
    "patch notes",
    "specification",
    "технічн* специфікац*",
)


@dataclass(frozen=True)
class EditorialScore:
    broad_audience_interest: int
    practical_value: int
    novelty: int
    impact_scope: int
    video_potential: int
    topic_bonus: int
    narrow_topic_penalty: int
    matched_topics: Tuple[str, ...]

    @property
    def total(self) -> int:
        return (
            self.broad_audience_interest
            + self.practical_value
            + self.novelty
            + self.impact_scope
            + self.video_potential
            + self.topic_bonus
            - self.narrow_topic_penalty
        )


def _matches(text: str, terms: Iterable[str]) -> bool:
    for term in terms:
        pattern = (
            r"(?<!\w)"
            + re.escape(term)
            .replace(r"\ ", r"\s+")
            .replace(r"\*", r"\w*")
            + r"(?!\w)"
        )
        if re.search(pattern, text):
            return True
    return False


def is_official_primary_source(story: Mapping[str, object]) -> bool:
    """Check that the declared source and HTTPS article host agree.

    This is a static URL check; it does not follow redirects or fetch article text.
    """
    source = story.get("source")
    link = story.get("link")
    if not isinstance(source, str) or not isinstance(link, str):
        return False

    allowed_domains = OFFICIAL_SOURCE_DOMAINS.get(source)
    if not allowed_domains:
        return False

    try:
        parsed = urlsplit(link.strip())
        hostname = (parsed.hostname or "").casefold().rstrip(".")
        port = parsed.port
    except ValueError:
        return False

    if (
        parsed.scheme.casefold() != "https"
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
    ):
        return False

    return any(
        hostname == domain or hostname.endswith("." + domain)
        for domain in allowed_domains
    )


def score_news_item(story: Mapping[str, object]) -> EditorialScore:
    """Score only the original headline; no facts or story text are generated."""
    title = story.get("title")
    text = title.casefold() if isinstance(title, str) else ""
    matched_topics = tuple(
        topic
        for topic, terms in PRIORITY_TOPICS.items()
        if _matches(text, terms)
    )

    wide_audience = _matches(text, WIDE_AUDIENCE_TERMS)
    technology_gain = (
        _matches(text, TECHNOLOGY_METRIC_TERMS)
        and _matches(text, TECHNOLOGY_GAIN_TERMS)
    )
    practical = _matches(text, PRACTICAL_VALUE_TERMS) or technology_gain
    novelty = _matches(text, NOVELTY_TERMS)
    broad_impact = _matches(text, BROAD_IMPACT_TERMS)
    video = _matches(text, VIDEO_POTENTIAL_TERMS)
    narrow = _matches(
        text, NARROW_BUSINESS_TERMS + NARROW_TECHNICAL_TERMS
    )
    broad_significance = bool(matched_topics) and practical and novelty

    return EditorialScore(
        broad_audience_interest=(2 if matched_topics else 0) + (2 if wide_audience else 0),
        practical_value=3 if practical else 0,
        novelty=3 if novelty else 0,
        impact_scope=(3 if broad_impact else 0) + (1 if matched_topics else 0),
        video_potential=(3 if video else (1 if matched_topics else 0)),
        topic_bonus=2 if matched_topics else 0,
        narrow_topic_penalty=(
            4 if narrow and not broad_significance else 0
        ),
        matched_topics=matched_topics,
    )


def select_top_news(
    stories: Iterable[Mapping[str, object]], limit: int = MAX_STORIES
) -> List[Mapping[str, object]]:
    """Return up to three eligible stories, keeping source order for score ties."""
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        raise ValueError("limit must be a non-negative integer")
    limit = min(limit, MAX_STORIES)
    if limit == 0:
        return []

    ranked = []
    for index, story in enumerate(stories):
        if not isinstance(story, Mapping) or not is_official_primary_source(story):
            continue
        score = score_news_item(story)
        has_editorial_signal = (
            score.practical_value > 0
            or score.impact_scope > 1
            or score.broad_audience_interest > 2
        )
        if (
            score.matched_topics
            and has_editorial_signal
            and score.total >= MINIMUM_EDITORIAL_SCORE
        ):
            ranked.append((-score.total, index, story))

    ranked.sort(key=lambda result: (result[0], result[1]))
    return [story for _, _, story in ranked[:limit]]


def filter_news_document(
    document: Mapping[str, object], limit: int = MAX_STORIES
) -> Dict[str, object]:
    """Copy a news.json document and replace only its selected news list."""
    stories = document.get("news")
    if not isinstance(stories, list):
        raise ValueError("news document must contain a 'news' list")
    filtered = dict(document)
    filtered["news"] = select_top_news(stories, limit=limit)
    return filtered
