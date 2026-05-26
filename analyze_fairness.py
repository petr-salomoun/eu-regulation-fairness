#!/usr/bin/env python3
"""
EU Law Fairness Analyzer — LLM Analysis Pass (analyze_fairness.py)
===================================================================

Analyzes parsed EU legislation paragraphs for fairness using LLM.
Assigns a score from -1.0 to 1.0:
  - 0.0: Neutral/fair (applies equally to all citizens)
  - >0: Disproportionately benefits a small group (potential positive lobbying)
  - <0: Disproportionately penalizes a small group (discriminatory)

Score magnitude reflects:
  - Group size: smaller affected group = higher magnitude
  - Impact severity: greater impact = higher magnitude

The LLM inserts score tags directly into the text: {0.42} or {-0.15}
This allows post-processing scripts to extract scores and map them
back to the original text for visualization.

DESIGN (from reference compress_pass0.py):
  1. Resumable: sentinel files track processed paragraphs
  2. Token-aware batching: pack paragraphs to fill 32k context window
  3. Atomic writes: tmp + rename pattern
  4. Graceful shutdown: Ctrl-C completes current batch

Output: data/analyzed/{doc_type}/{celex}/
  - annotated.txt: full text with {score} tags embedded
  - scores.json: structured score data per paragraph
  - _analysis_done.json: sentinel file

Usage:
    python analyze_fairness.py [options]
    
    # Analyze all parsed documents
    python analyze_fairness.py
    
    # Use 4 parallel workers
    python analyze_fairness.py --workers 4
    
    # Dry run
    python analyze_fairness.py --dry-run

Environment:
    LITELLM_PROXY_BASE      LiteLLM proxy URL (default: http://ai-tools.cz.intinfra.com:4004)
    LITELLM_PROXY_API_KEY   API key
    EU_LAW_MODEL            Model name (default: gpt-5-mini)
    EU_LAW_DATA_DIR         Data directory (default: ./data)
"""

import argparse
import json
import logging
import os
import re
import signal
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import requests
import tiktoken
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

DATA_DIR = Path(os.getenv("EU_LAW_DATA_DIR", "./data"))

_litellm_base_raw = os.getenv(
    "LITELLM_PROXY_BASE", "http://ai-tools.cz.intinfra.com:4004"
).rstrip("/")
if _litellm_base_raw.endswith("/chat/completions"):
    LITELLM_ENDPOINT = _litellm_base_raw
    LITELLM_BASE = _litellm_base_raw[: -len("/chat/completions")]
else:
    LITELLM_BASE = _litellm_base_raw
    LITELLM_ENDPOINT = f"{LITELLM_BASE}/chat/completions"

API_KEY = os.getenv("LITELLM_PROXY_API_KEY", os.getenv("LITELLM_API_KEY", ""))
DEFAULT_MODEL = os.getenv("EU_LAW_MODEL", "gpt-5-mini")

# ---------------------------------------------------------------------------
# Tokenizer
# ---------------------------------------------------------------------------

try:
    _TOKENIZER = tiktoken.encoding_for_model("gpt-4o-mini")
except KeyError:
    _TOKENIZER = tiktoken.get_encoding("cl100k_base")


def count_tokens(text: str) -> int:
    return len(_TOKENIZER.encode(text, disallowed_special=()))


# ---------------------------------------------------------------------------
# Context window budget
# ---------------------------------------------------------------------------

DEFAULT_CONTEXT_WINDOW = 32_000
_SYSTEM_PROMPT_OVERHEAD = 600  # Compact prompt

def compute_token_budget(context_window: int) -> tuple[int, int]:
    """Return (max_input_tokens, max_output_tokens)."""
    # Output is now ~15 tokens per paragraph (ref|score|keyword|reason)
    # We can fit much more input with compact output
    available = context_window - _SYSTEM_PROMPT_OVERHEAD
    max_input = int(available * 0.85)  # 85% for input
    max_output = int(available * 0.15)  # 15% for compact output
    return max_input, max_output


# LLM settings
TEMPERATURE = 0.1  # Low temperature for consistent scoring
LLM_MAX_RETRIES = 1  # Reduced: fail fast, let fallback handle it
LLM_BACKOFF_FACTOR = 1.0  # Minimal backoff for quick failover
LLM_RETRY_STATUSES = [429, 500, 502, 503, 504]
LLM_TIMEOUT = (5, 300)  # Reduced connect timeout: 5s instead of 15s
LLM_APP_RETRIES = 1  # Reduced: try once, then fallback
LLM_APP_BACKOFF_BASE = 5  # Reduced from 60s

# Minimum paragraph length for analysis
MIN_PARAGRAPH_CHARS = 50

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("analyze_fairness")

# ---------------------------------------------------------------------------
# Graceful shutdown
# ---------------------------------------------------------------------------

_shutdown = False
_cancel_event = threading.Event()


def _signal_handler(signum, frame):
    global _shutdown
    if _shutdown:
        log.warning("Force quit.")
        sys.exit(1)
    log.info("Shutdown requested — will stop after current batch...")
    _shutdown = True
    _cancel_event.set()


signal.signal(signal.SIGINT, _signal_handler)
signal.signal(signal.SIGTERM, _signal_handler)

# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT = """\
You are a legal fairness analyzer. Evaluate EU legislation paragraphs for fairness.

SCORING SYSTEM (-1.0 to +1.0):

0.0 = NEUTRAL/FAIR (applies equally to all)

POSITIVE (+0.01 to +1.0) = Benefits specific group:
- +0.1-0.3: Moderately specific (SMEs, farmers)
- +0.4-0.6: Narrow group (specific industry)
- +0.7-1.0: Very narrow (single product/company type)

NEGATIVE (-0.01 to -1.0) = Penalizes specific group:
- -0.1 to -0.3: Moderately specific
- -0.4 to -1.0: Narrow/discriminatory

INCREASE MAGNITUDE: Smaller group, specific requirements, exemptions, arbitrary thresholds
DECREASE MAGNITUDE: Large population, clear public interest, proportionate measures

OUTPUT FORMAT (compact, one per paragraph):
<ref>|<score>|<keyword>|<reason_20_words_max>

Example:
art-5-2|0.45|cheese-producers|Exempts traditional raw-milk cheese makers from documentation

Process ALL paragraphs. Use exact ref keys from input.
"""

_PARAGRAPH_TEMPLATE = """\
=== PARAGRAPH ref:{unique_ref} ===
CONTEXT: {context}
TEXT: {text}
"""


def build_user_message(paragraphs: list[dict]) -> str:
    """Pack multiple paragraphs into a single user message."""
    parts = []
    current_doc = ""
    
    for para in paragraphs:
        doc_key = para.get("celex", "unknown")
        if doc_key != current_doc:
            current_doc = doc_key
            title = para.get("doc_title", doc_key)[:80]
            parts.append(f"--- Document: {doc_key} | {title} ---\n")
        
        # Create unique ref by combining celex and original ref
        unique_ref = f"{doc_key}:{para['ref']}"
        para["unique_ref"] = unique_ref  # Store for later matching
        
        parts.append(_PARAGRAPH_TEMPLATE.format(
            unique_ref=unique_ref,
            context=para.get("context", para["type"]),
            text=para["text"],
        ))
    
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Response parsing
# ---------------------------------------------------------------------------

# Old format regex (keep for backwards compatibility)
_BLOCK_RE = re.compile(
    r"=== ANALYZED ref:([^\s=]+) ===\s*\n(.*?)(?=\n=== ANALYZED ref:|$)",
    re.DOTALL
)
_SCORE_RE = re.compile(r"SCORE:\s*\{([+-]?\d*\.?\d+)\}")
_REASONING_RE = re.compile(r"REASONING:\s*(.+?)(?=\nAFFECTED_GROUP:|$)", re.DOTALL)
_GROUP_RE = re.compile(r"AFFECTED_GROUP:\s*(.+?)(?=\nTEXT_WITH_SCORE:|$)", re.DOTALL)
_TEXT_RE = re.compile(r"TEXT_WITH_SCORE:\s*(.+?)$", re.DOTALL)

# New compact format: ref|score|keyword|reason
_COMPACT_LINE_RE = re.compile(r"^([^\|]+)\|([+-]?\d*\.?\d+)\|([^\|]*)\|(.*)$")


def parse_analysis_response(raw: str) -> dict[str, dict]:
    """Parse LLM response into {ref: {score, reasoning, affected_group}}."""
    
    # Strip markdown code fences
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        lines = cleaned.split("\n")
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    
    results = {}
    
    # Try compact format first (one line per paragraph)
    for line in cleaned.split("\n"):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        
        match = _COMPACT_LINE_RE.match(line)
        if match:
            ref = match.group(1).strip()
            score_str = match.group(2).strip()
            keyword = match.group(3).strip()
            reason = match.group(4).strip()
            
            try:
                score = float(score_str)
                score = max(-1.0, min(1.0, score))
            except ValueError:
                score = 0.0
            
            results[ref] = {
                "score": score,
                "reasoning": reason,
                "affected_group": keyword,
                "annotated_text": "",  # Not used in compact format
            }
    
    # Fall back to old block format if compact didn't parse
    if not results:
        for m in _BLOCK_RE.finditer(cleaned):
            ref = m.group(1).strip()
            content = m.group(2).strip()
            
            score_match = _SCORE_RE.search(content)
            reasoning_match = _REASONING_RE.search(content)
            group_match = _GROUP_RE.search(content)
            text_match = _TEXT_RE.search(content)
            
            score = float(score_match.group(1)) if score_match else 0.0
            score = max(-1.0, min(1.0, score))
            
            results[ref] = {
                "score": score,
                "reasoning": reasoning_match.group(1).strip() if reasoning_match else "",
                "affected_group": group_match.group(1).strip() if group_match else "",
                "annotated_text": text_match.group(1).strip() if text_match else "",
            }
    
    return results


# ---------------------------------------------------------------------------
# GitHub Copilot Fallback
# ---------------------------------------------------------------------------

GITHUB_COPILOT_CONFIG = Path.home() / ".config" / "github-copilot" / "apps.json"
GITHUB_COPILOT_TOKEN_URL = "https://api.github.com/copilot_internal/v2/token"
GITHUB_DEVICE_CODE_URL = "https://github.com/login/device/code"
GITHUB_DEVICE_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_COPILOT_CLIENT_ID = "Iv1.b507a08c87ecfe98"  # GitHub Copilot for Vim

_copilot_session_token = None
_copilot_session_expires = 0
_copilot_api_endpoint = None


def _github_device_registration():
    """Prompt user to register device with GitHub for Copilot access."""
    print("\n" + "=" * 60)
    print("GitHub Copilot Device Registration Required")
    print("=" * 60)
    
    # Request device code
    resp = requests.post(
        GITHUB_DEVICE_CODE_URL,
        data={"client_id": GITHUB_COPILOT_CLIENT_ID, "scope": "copilot"},
        headers={"Accept": "application/json"},
        timeout=30,
    )
    
    if not resp.ok:
        log.error(f"Failed to get device code: {resp.status_code}")
        return None
    
    data = resp.json()
    user_code = data["user_code"]
    device_code = data["device_code"]
    verification_uri = data["verification_uri"]
    interval = data.get("interval", 5)
    expires_in = data.get("expires_in", 900)
    
    print(f"\n1. Open: {verification_uri}")
    print(f"2. Enter code: {user_code}")
    print(f"\nWaiting for authorization (expires in {expires_in // 60} minutes)...")
    
    # Poll for token
    start = time.time()
    while time.time() - start < expires_in:
        time.sleep(interval)
        
        resp = requests.post(
            GITHUB_DEVICE_TOKEN_URL,
            data={
                "client_id": GITHUB_COPILOT_CLIENT_ID,
                "device_code": device_code,
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            },
            headers={"Accept": "application/json"},
            timeout=30,
        )
        
        data = resp.json()
        
        if "access_token" in data:
            token = data["access_token"]
            # Save token
            GITHUB_COPILOT_CONFIG.parent.mkdir(parents=True, exist_ok=True)
            config_data = {}
            if GITHUB_COPILOT_CONFIG.exists():
                config_data = json.loads(GITHUB_COPILOT_CONFIG.read_text())
            config_data[f"github.com:{GITHUB_COPILOT_CLIENT_ID}"] = {
                "oauth_token": token,
                "user": "device-flow-user",
                "githubAppId": GITHUB_COPILOT_CLIENT_ID,
            }
            GITHUB_COPILOT_CONFIG.write_text(json.dumps(config_data))
            print("\n✓ Authorization successful! Token saved.")
            return token
        
        error = data.get("error")
        if error == "authorization_pending":
            continue
        elif error == "slow_down":
            interval += 5
        elif error == "expired_token":
            print("\n✗ Code expired. Please try again.")
            return None
        elif error == "access_denied":
            print("\n✗ Authorization denied.")
            return None
        else:
            print(f"\n✗ Error: {error}")
            return None
    
    print("\n✗ Timeout waiting for authorization.")
    return None


def _get_copilot_oauth_token() -> Optional[str]:
    """Get GitHub OAuth token from config or prompt for registration."""
    if GITHUB_COPILOT_CONFIG.exists():
        try:
            config = json.loads(GITHUB_COPILOT_CONFIG.read_text())
            for key, value in config.items():
                if "oauth_token" in value:
                    return value["oauth_token"]
        except (json.JSONDecodeError, KeyError):
            pass
    
    # No token found, prompt for registration
    return _github_device_registration()


def _get_copilot_session_token() -> tuple[Optional[str], Optional[str]]:
    """Get Copilot session token (refreshes if expired)."""
    global _copilot_session_token, _copilot_session_expires, _copilot_api_endpoint
    
    # Check if we have a valid cached token
    if _copilot_session_token and time.time() < _copilot_session_expires - 60:
        return _copilot_session_token, _copilot_api_endpoint
    
    oauth_token = _get_copilot_oauth_token()
    if not oauth_token:
        return None, None
    
    try:
        resp = requests.get(
            GITHUB_COPILOT_TOKEN_URL,
            headers={
                "Authorization": f"token {oauth_token}",
                "Accept": "application/json",
                "Editor-Plugin-Version": "copilot.vim/1.50.0",
                "Editor-Version": "Neovim/0.10.0",
                "User-Agent": "GithubCopilot/1.50.0",
            },
            timeout=30,
        )
        
        if not resp.ok:
            log.warning(f"Failed to get Copilot session token: {resp.status_code}")
            return None, None
        
        data = resp.json()
        _copilot_session_token = data["token"]
        _copilot_session_expires = data.get("expires_at", time.time() + 3600)
        _copilot_api_endpoint = data.get("endpoints", {}).get("api", "https://api.business.githubcopilot.com")
        
        return _copilot_session_token, _copilot_api_endpoint
        
    except Exception as e:
        log.warning(f"Error getting Copilot session: {e}")
        return None, None


def _copilot_chat_completion(
    messages: list[dict],
    model: str = "gpt-4o",
    max_tokens: int = 8192,
    temperature: float = 0.1,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[str]:
    """Call GitHub Copilot chat API."""
    
    token, endpoint = _get_copilot_session_token()
    if not token or not endpoint:
        return None
    
    url = f"{endpoint}/chat/completions"
    
    payload = {
        "messages": messages,
        "model": model,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": False,
    }
    
    try:
        resp = requests.post(
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Copilot-Integration-Id": "vscode-chat",
                "Editor-Plugin-Version": "copilot-chat/0.22.0",
                "Editor-Version": "vscode/1.95.0",
            },
            json=payload,
            timeout=LLM_TIMEOUT,
        )
        
        if not resp.ok:
            log.warning(f"Copilot API error: {resp.status_code}")
            return None
        
        data = resp.json()
        return data["choices"][0]["message"]["content"]
        
    except Exception as e:
        log.warning(f"Copilot API exception: {e}")
        return None


# ---------------------------------------------------------------------------
# LLM Client
# ---------------------------------------------------------------------------

# Global backend mode - can be changed at runtime
_llm_backend = "auto"  # "litellm", "copilot", or "auto"
_fallback_activated = False  # Once fallback triggers in auto mode, stays on copilot


def set_llm_backend(backend: str):
    """Set the LLM backend mode."""
    global _llm_backend
    _llm_backend = backend


class LLMClient:
    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        max_output_tokens: int = 8192,
    ):
        self.model = model
        self.max_output_tokens = max_output_tokens
        self.session = self._build_session()

    @staticmethod
    def _build_session() -> requests.Session:
        session = requests.Session()
        session.headers.update({
            "Authorization": f"Bearer {API_KEY}",
            "Content-Type": "application/json",
            "Connection": "keep-alive",
        })
        retry = Retry(
            total=LLM_MAX_RETRIES,
            backoff_factor=LLM_BACKOFF_FACTOR,
            status_forcelist=LLM_RETRY_STATUSES,
            allowed_methods=["POST"],
            raise_on_status=False,
        )
        adapter = HTTPAdapter(
            max_retries=retry,
            pool_connections=1,
            pool_maxsize=4,
            pool_block=False,
        )
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        return session

    def _post(
        self,
        payload: dict,
        cancel_event: Optional[threading.Event] = None,
    ) -> Optional[str]:
        """POST with SSE streaming and retry logic."""
        streaming_payload = {**payload, "stream": True}
        sleep_s = LLM_APP_BACKOFF_BASE

        for attempt in range(1, LLM_APP_RETRIES + 2):
            if cancel_event is not None and cancel_event.is_set():
                return None
            try:
                resp = self.session.post(
                    LITELLM_ENDPOINT,
                    data=json.dumps(streaming_payload),
                    timeout=LLM_TIMEOUT,
                    stream=True,
                )
            except requests.RequestException as e:
                if cancel_event is not None and cancel_event.is_set():
                    return None
                log.warning(f"LLM request exception (attempt {attempt}): {e}")
                if attempt > LLM_APP_RETRIES:
                    return None
                time.sleep(sleep_s)
                sleep_s *= 2
                continue

            if cancel_event is not None and cancel_event.is_set():
                return None

            if resp.status_code == 429:
                wait = sleep_s
                log.warning(f"Rate limited (429). Waiting {wait}s...")
                time.sleep(wait)
                sleep_s = min(sleep_s * 2, 960)
                continue

            if not resp.ok:
                log.warning(f"LLM API error {resp.status_code}: {resp.text[:300]}")
                if resp.status_code not in LLM_RETRY_STATUSES or attempt > LLM_APP_RETRIES:
                    return None
                time.sleep(sleep_s)
                sleep_s *= 2
                continue

            # Consume SSE stream
            try:
                content_parts = []
                for raw_line in resp.iter_lines(decode_unicode=True):
                    if not raw_line or not raw_line.startswith("data:"):
                        continue
                    data_str = raw_line[len("data:"):].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                        delta = chunk["choices"][0]["delta"]
                        piece = delta.get("content") or ""
                        content_parts.append(piece)
                    except (KeyError, IndexError, json.JSONDecodeError):
                        continue
                return "".join(content_parts).strip() or None
            except requests.RequestException as e:
                if cancel_event is not None and cancel_event.is_set():
                    return None
                log.warning(f"LLM stream read error (attempt {attempt}): {e}")
                if attempt > LLM_APP_RETRIES:
                    return None
                time.sleep(sleep_s)
                sleep_s *= 2
                continue

        return None

    def analyze(
        self,
        user_message: str,
        cancel_event: Optional[threading.Event] = None,
    ) -> Optional[dict[str, dict]]:
        """Analyze paragraphs. Returns {ref: analysis_dict} or None."""
        global _fallback_activated
        
        if cancel_event is not None and cancel_event.is_set():
            return None

        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": user_message},
            ],
            "max_tokens": self.max_output_tokens,
            "temperature": TEMPERATURE,
        }
        
        raw = None
        
        # Determine which backend to use
        use_litellm = (_llm_backend == "litellm" or 
                       (_llm_backend == "auto" and not _fallback_activated))
        use_copilot = (_llm_backend == "copilot" or 
                       (_llm_backend == "auto"))
        
        # Try LiteLLM first (if applicable)
        if use_litellm and raw is None:
            raw = self._post(payload, cancel_event=cancel_event)
        
        # Try Copilot (if applicable and needed)
        if use_copilot and raw is None and not (cancel_event is not None and cancel_event.is_set()):
            if _llm_backend == "auto" and not _fallback_activated:
                log.info("Primary LLM unavailable, switching to GitHub Copilot...")
                _fallback_activated = True
            
            raw = _copilot_chat_completion(
                messages=payload["messages"],
                model=self.model,
                max_tokens=self.max_output_tokens,
                temperature=TEMPERATURE,
                cancel_event=cancel_event,
            )
        
        if raw is None:
            return None
        
        return parse_analysis_response(raw)


# ---------------------------------------------------------------------------
# Stats
# ---------------------------------------------------------------------------

class Stats:
    def __init__(self):
        self.paragraphs_processed = 0
        self.paragraphs_skipped_done = 0
        self.paragraphs_failed = 0
        self.documents_processed = 0
        self.llm_calls = 0
        self.tokens_in = 0
        self.tokens_out = 0
        self.total_score_sum = 0.0
        self.positive_count = 0
        self.negative_count = 0
        self.neutral_count = 0


# ---------------------------------------------------------------------------
# Sentinel helpers
# ---------------------------------------------------------------------------

def read_sentinel(sentinel_path: Path) -> Optional[set]:
    if not sentinel_path.exists():
        return None
    try:
        data = json.loads(sentinel_path.read_text())
        return set(data.get("refs_done", []))
    except (json.JSONDecodeError, KeyError, OSError):
        return None


def write_sentinel(sentinel_path: Path, refs_done: set, partial_results: dict = None):
    tmp = sentinel_path.with_suffix(".tmp")
    data = {
        "refs_done": sorted(refs_done),
        "updated": datetime.now(timezone.utc).isoformat(),
        "count": len(refs_done),
    }
    if partial_results:
        data["partial_results"] = partial_results
    tmp.write_text(json.dumps(data, indent=2))
    tmp.replace(sentinel_path)


# ---------------------------------------------------------------------------
# Document Discovery
# ---------------------------------------------------------------------------

def discover_documents(parsed_dir: Path, doc_type: str = "all") -> list[dict]:
    """Find all parsed documents."""
    documents = []
    
    type_dirs = ["regulation", "directive", "decision", "other"]
    if doc_type != "all":
        type_dirs = [doc_type]
    
    for type_name in type_dirs:
        type_path = parsed_dir / type_name
        if not type_path.exists():
            continue
        
        for doc_dir in sorted(type_path.iterdir()):
            if not doc_dir.is_dir():
                continue
            
            para_file = doc_dir / "paragraphs.json"
            if not para_file.exists():
                continue
            
            documents.append({
                "celex": doc_dir.name,
                "type": type_name,
                "dir": doc_dir,
                "para_file": para_file,
            })
    
    return documents


def collect_pending_paragraphs(
    doc: dict,
    analyzed_dir: Path,
    stats: Stats,
) -> tuple[list[dict], Path, set]:
    """Get paragraphs not yet analyzed for a document."""
    
    celex = doc["celex"]
    doc_type = doc["type"]
    
    out_dir = analyzed_dir / doc_type / celex
    sentinel_path = out_dir / "_analysis_done.json"
    done_refs = read_sentinel(sentinel_path) or set()
    
    # Load paragraphs
    try:
        data = json.loads(doc["para_file"].read_text())
        paragraphs = data.get("paragraphs", [])
    except (json.JSONDecodeError, OSError) as e:
        log.warning(f"Cannot read {doc['para_file']}: {e}")
        return [], sentinel_path, done_refs
    
    pending = []
    for para in paragraphs:
        ref = para.get("ref", "")
        if not ref:
            continue
        
        if ref in done_refs:
            stats.paragraphs_skipped_done += 1
            continue
        
        if len(para.get("text", "")) < MIN_PARAGRAPH_CHARS:
            done_refs.add(ref)
            continue
        
        pending.append(para)
    
    return pending, sentinel_path, done_refs


# ---------------------------------------------------------------------------
# Batch Processing
# ---------------------------------------------------------------------------

def flush_batch(
    batch: list[dict],
    client: LLMClient,
    stats: Stats,
    out_dir: Path,
    sentinel_path: Path,
    done_refs: set,
    dry_run: bool = False,
    sentinel_locks: Optional[dict] = None,
    stats_lock: Optional[threading.Lock] = None,
    cancel_event: Optional[threading.Event] = None,
) -> bool:
    """Analyze a batch of paragraphs via LLM."""
    
    if not batch:
        return True
    
    if cancel_event is not None and cancel_event.is_set():
        return False
    
    user_msg = build_user_message(batch)
    token_count_in = count_tokens(user_msg)
    
    log.info(
        f"  LLM call: {len(batch)} paragraphs | {token_count_in:,} tokens in"
    )
    
    def _update_stats(**kwargs):
        if stats_lock:
            with stats_lock:
                for attr, val in kwargs.items():
                    setattr(stats, attr, getattr(stats, attr) + val)
        else:
            for attr, val in kwargs.items():
                setattr(stats, attr, getattr(stats, attr) + val)
    
    if dry_run:
        log.info("  [DRY RUN] Would submit to LLM, skipping.")
        _update_stats(llm_calls=1, tokens_in=token_count_in, paragraphs_processed=len(batch))
        return True
    
    analysis_map = client.analyze(user_msg, cancel_event=cancel_event)
    _update_stats(llm_calls=1, tokens_in=token_count_in)
    
    if analysis_map is None:
        if cancel_event is not None and cancel_event.is_set():
            return False
        log.warning("  Batch analysis failed — marking paragraphs as done to avoid infinite retry.")
        _update_stats(paragraphs_failed=len(batch))
        # Mark all refs as done so next run skips them
        failed_refs = {para["ref"] for para in batch}
        out_dir.mkdir(parents=True, exist_ok=True)
        lock = (sentinel_locks or {}).get(str(sentinel_path))
        if lock:
            with lock:
                existing = read_sentinel(sentinel_path) or set()
                write_sentinel(sentinel_path, existing | done_refs | failed_refs)
        else:
            existing = read_sentinel(sentinel_path) or set()
            write_sentinel(sentinel_path, existing | done_refs | failed_refs)
        return False
    
    # Process results
    newly_done = set()
    batch_results = []
    
    for para in batch:
        ref = para["ref"]
        unique_ref = para.get("unique_ref", ref)  # Use unique_ref if available
        
        # Try to match by unique_ref first, then fallback to ref
        analysis = analysis_map.get(unique_ref)
        if analysis is None:
            analysis = analysis_map.get(ref)
        
        if analysis is None:
            log.warning(f"  No analysis returned for {unique_ref}")
            _update_stats(paragraphs_failed=1)
            newly_done.add(ref)  # mark as done so we don't retry forever
            continue
        
        score = analysis["score"]
        
        # Categorize score
        if score > 0.05:
            _update_stats(positive_count=1)
        elif score < -0.05:
            _update_stats(negative_count=1)
        else:
            _update_stats(neutral_count=1)
        
        _update_stats(total_score_sum=score, paragraphs_processed=1)
        
        result = {
            "ref": ref,
            "celex": para.get("celex", ""),
            "type": para.get("type", ""),
            "context": para.get("context", ""),
            "original_text": para["text"],
            **analysis,
        }
        batch_results.append(result)
        newly_done.add(ref)
    
    # Save results
    out_dir.mkdir(parents=True, exist_ok=True)
    
    # Append to scores.json
    scores_file = out_dir / "scores.json"
    existing_scores = []
    if scores_file.exists():
        try:
            existing_scores = json.loads(scores_file.read_text())
        except (json.JSONDecodeError, OSError):
            pass
    
    existing_scores.extend(batch_results)
    
    tmp = scores_file.with_suffix(".tmp")
    tmp.write_text(json.dumps(existing_scores, indent=2, ensure_ascii=False))
    tmp.replace(scores_file)
    
    # Update sentinel
    lock = (sentinel_locks or {}).get(str(sentinel_path))
    if lock:
        with lock:
            existing = read_sentinel(sentinel_path) or set()
            write_sentinel(sentinel_path, existing | newly_done)
    else:
        existing = read_sentinel(sentinel_path) or set()
        write_sentinel(sentinel_path, existing | newly_done)
    
    log.info(f"  → Analyzed {len(batch_results)} paragraphs")
    
    return True


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    global DATA_DIR
    
    parser = argparse.ArgumentParser(
        description="Analyze EU legislation for fairness using LLM",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=DATA_DIR,
        help="Data directory (default: ./data)",
    )
    parser.add_argument(
        "--type", "-t",
        choices=["regulation", "directive", "decision", "all"],
        default="all",
        help="Document type to analyze (default: all)",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=DEFAULT_MODEL,
        help=f"LLM model name (default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--context-window",
        type=int,
        default=DEFAULT_CONTEXT_WINDOW,
        help=f"Model context window (default: {DEFAULT_CONTEXT_WINDOW})",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=1,
        help="Number of parallel LLM workers (default: 1)",
    )
    parser.add_argument(
        "--max-docs",
        type=int,
        default=0,
        help="Maximum documents to process (0=unlimited)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be done without calling LLM",
    )
    parser.add_argument(
        "--backend",
        choices=["litellm", "copilot", "auto"],
        default="auto",
        help="LLM backend: litellm (HTTP proxy), copilot (GitHub), auto (try litellm, fallback to copilot)",
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Enable debug logging",
    )
    
    args = parser.parse_args()
    
    DATA_DIR = args.data_dir
    
    if args.verbose:
        log.setLevel(logging.DEBUG)
    
    # Set the LLM backend
    set_llm_backend(args.backend)
    
    parsed_dir = DATA_DIR / "parsed"
    analyzed_dir = DATA_DIR / "analyzed"
    
    if not parsed_dir.exists():
        log.error(f"Parsed data directory not found: {parsed_dir}")
        log.error("Run parse_law.py first to parse the downloaded documents.")
        sys.exit(1)
    
    max_input_tokens, max_output_tokens = compute_token_budget(args.context_window)
    
    # Determine endpoint info based on backend
    if args.backend == "copilot":
        endpoint_info = "GitHub Copilot API"
    elif args.backend == "litellm":
        endpoint_info = LITELLM_ENDPOINT
    else:  # auto
        endpoint_info = f"{LITELLM_ENDPOINT} (fallback: GitHub Copilot)"
    
    log.info("=" * 60)
    log.info("EU Law Fairness Analyzer")
    log.info(f"  Data dir:       {DATA_DIR.resolve()}")
    log.info(f"  Document type:  {args.type}")
    log.info(f"  Model:          {args.model}")
    log.info(f"  Backend:        {args.backend}")
    log.info(f"  Endpoint:       {endpoint_info}")
    log.info(f"  Context window: {args.context_window:,} tokens")
    log.info(f"  Max input:      {max_input_tokens:,} tokens")
    log.info(f"  Max output:     {max_output_tokens:,} tokens")
    log.info(f"  Workers:        {args.workers}")
    log.info(f"  Dry run:        {args.dry_run}")
    log.info("=" * 60)
    
    # Skip API key check if using Copilot directly
    if args.backend != "copilot" and not API_KEY and not args.dry_run:
        log.error("No API key. Set LITELLM_PROXY_API_KEY or LITELLM_API_KEY.")
        sys.exit(1)
    
    # Discover documents
    log.info("Scanning parsed documents...")
    documents = discover_documents(parsed_dir, args.type)
    log.info(f"Found {len(documents)} parsed documents.")
    
    if args.max_docs > 0:
        documents = documents[:args.max_docs]
        log.info(f"Limiting to {args.max_docs} documents.")
    
    client = LLMClient(model=args.model, max_output_tokens=max_output_tokens)
    stats = Stats()
    
    # Build batches
    all_batches = []
    batch_meta = []  # (out_dir, sentinel_path, done_refs) per batch
    
    current_batch = []
    current_tokens = 0
    current_meta = None
    
    for doc in documents:
        if _shutdown:
            break
        
        pending, sentinel_path, done_refs = collect_pending_paragraphs(
            doc, analyzed_dir, stats
        )
        
        out_dir = analyzed_dir / doc["type"] / doc["celex"]

        if not pending:
            # Write sentinel for empty/fully-skipped docs so progress counts them
            if not sentinel_path.exists():
                out_dir.mkdir(parents=True, exist_ok=True)
                write_sentinel(sentinel_path, done_refs)
            continue
        
        for para in pending:
            para_tokens = count_tokens(para["text"]) + 100  # overhead

            # Flush on token overflow OR on document boundary
            if current_batch and (
                current_tokens + para_tokens > max_input_tokens
                or current_meta[0] != out_dir  # different doc
            ):
                all_batches.append(current_batch)
                batch_meta.append(current_meta)
                current_batch = []
                current_tokens = 0
            
            if not current_batch:
                current_meta = (out_dir, sentinel_path, done_refs)
            
            current_batch.append(para)
            current_tokens += para_tokens
    
    if current_batch:
        all_batches.append(current_batch)
        batch_meta.append(current_meta)
    
    log.info(f"Built {len(all_batches)} batch(es) to process.")
    
    # Process batches
    if args.workers == 1 or args.dry_run:
        for i, (batch, meta) in enumerate(zip(all_batches, batch_meta)):
            if _shutdown:
                break
            out_dir, sentinel_path, done_refs = meta
            log.info(f"[Batch {i+1}/{len(all_batches)}]")
            flush_batch(
                batch, client, stats, out_dir, sentinel_path, done_refs,
                dry_run=args.dry_run, cancel_event=_cancel_event,
            )
    else:
        # Parallel processing
        sentinel_locks = {}
        for _, (_, sentinel_path, _) in zip(all_batches, batch_meta):
            key = str(sentinel_path)
            if key not in sentinel_locks:
                sentinel_locks[key] = threading.Lock()
        
        stats_lock = threading.Lock()
        
        log.info(f"Processing with {args.workers} workers...")
        
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            futures = []
            for batch, meta in zip(all_batches, batch_meta):
                if _shutdown:
                    break
                out_dir, sentinel_path, done_refs = meta
                fut = executor.submit(
                    flush_batch,
                    batch, client, stats, out_dir, sentinel_path, done_refs,
                    False, sentinel_locks, stats_lock, _cancel_event,
                )
                futures.append(fut)
            
            for i, fut in enumerate(futures):
                if _shutdown:
                    for f in futures[i:]:
                        f.cancel()
                    break
                try:
                    fut.result()
                except Exception as e:
                    log.error(f"Batch error: {e}")
    
    # Final cleanup: ensure every doc that was fully processed gets a sentinel.
    # Collect all (sentinel_path, done_refs) from batch_meta and write if missing.
    if not _shutdown:
        seen_sentinels: dict = {}
        for batch, (_, sp, dr) in zip(all_batches, batch_meta):
            key = str(sp)
            if key not in seen_sentinels:
                seen_sentinels[key] = (sp, set(dr))
            seen_sentinels[key][1].update(para["ref"] for para in batch)
        for key, (sp, refs) in seen_sentinels.items():
            if not sp.exists():
                sp.parent.mkdir(parents=True, exist_ok=True)
                write_sentinel(sp, refs)

    # Final summary
    log.info("=" * 60)
    log.info("Analysis complete.")
    log.info(f"  Paragraphs processed:  {stats.paragraphs_processed}")
    log.info(f"  Paragraphs skipped:    {stats.paragraphs_skipped_done}")
    log.info(f"  Paragraphs failed:     {stats.paragraphs_failed}")
    log.info(f"  LLM calls:             {stats.llm_calls}")
    log.info(f"  Tokens in:             {stats.tokens_in:,}")
    log.info("  Score distribution:")
    log.info(f"    Positive (>0.05):    {stats.positive_count}")
    log.info(f"    Neutral:             {stats.neutral_count}")
    log.info(f"    Negative (<-0.05):   {stats.negative_count}")
    if stats.paragraphs_processed > 0:
        avg = stats.total_score_sum / stats.paragraphs_processed
        log.info(f"    Average score:       {avg:.3f}")
    log.info("=" * 60)
    
    if _shutdown:
        log.info("Stopped early. Re-run to resume.")


if __name__ == "__main__":
    main()
