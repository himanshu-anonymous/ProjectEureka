"""Mem0 User Preference Memory Integration for Open UI Copilot.

MANDATORY CONSTRAINTS:
1. Self-hosted library mode using Qdrant vector store.
2. Embedder: Thesys API via custom OpenAI-compatible client (baseURL: https://api.thesys.dev/v1/embed).
3. Zero OpenAI defaults: Runs securely even with OPENAI_API_KEY unset.
4. User Pseudonymization: user_id = HMAC-SHA256(username, server_salt) — never stores real name/email.
5. Strict preference allowlist: Only stores presentation preferences (language, chart types, pinned districts).
   Explicitly filters out and drops any figures, numbers, incident texts, personal names, or contact info.
6. Fail-open & bounded: Search timeout at 800ms; memory outage never breaks the copilot.
"""

import asyncio
import hashlib
import hmac
import importlib.util
import logging
import re
from typing import Any, Dict, List, Optional

from eureka.copilot.config import get_copilot_settings

logger = logging.getLogger("eureka.copilot.memory")

# Allowed presentation preference topics
ALLOWED_TOPIC_KEYWORDS = [
    "language",
    "marathi",
    "hindi",
    "english",
    "chart",
    "table",
    "bar",
    "line",
    "kpi",
    "pinned",
    "district",
    "summary",
    "concise",
    "detailed",
    "bilingual",
]

# Patterns for disallowed data (numbers, phones, emails, sensitive entities)
EMAIL_PATTERN = re.compile(r'[\w\.-]+@[\w\.-]+\.\w+')
PHONE_PATTERN = re.compile(r'\b(?:\+?\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b')
NUMERIC_STAT_PATTERN = re.compile(r'\b\d+(?:\.\d+)?(?:\s*%)?\b')


def pseudonymize_user_id(username: str, secret_salt: Optional[str] = None) -> str:
    """Derive an irreversible 32-character HMAC pseudonym from username."""
    settings = get_copilot_settings()
    salt = secret_salt or settings.COPILOT_SECRET_SALT
    if not secret_salt and not settings.has_safe_memory_salt():
        raise ValueError("A non-default COPILOT_SECRET_SALT is required in production/staging.")
    return hmac.new(salt.encode("utf-8"), username.encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def is_allowed_preference(text: str) -> bool:
    """Filter memory extractions: Allow only formatting/presentation preferences, drop incident data & numbers."""
    if not text:
        return False

    # Disallow sensitive contact info
    if EMAIL_PATTERN.search(text) or PHONE_PATTERN.search(text):
        logger.info("Dropping memory containing contact info: %s", text[:30])
        return False
    if NUMERIC_STAT_PATTERN.search(text):
        logger.info("Dropping memory containing numerical data: %s", text[:30])
        return False

    # Disallow raw incident reports or rumor statements
    disallowed_incident_words = ["killed", "protest", "riot", "fire", "accident", "bribe", "arrest", "scam", "rumor"]
    if any(w in text.lower() for w in disallowed_incident_words):
        logger.info("Dropping memory containing incident/rumor text: %s", text[:30])
        return False

    # Must contain at least one recognized presentation preference topic
    text_lower = text.lower()
    has_allowed_keyword = any(k in text_lower for k in ALLOWED_TOPIC_KEYWORDS)
    if not has_allowed_keyword:
        logger.info("Dropping memory lacking presentation preference keywords: %s", text[:30])
        return False

    return True


def _extract_validated_preferences(text: str) -> List[str]:
    """Reduce a query to fixed, non-sensitive interface preference values."""
    lowered = text.lower()
    if not re.search(
        r"\b(?:prefer(?:red)?|please use|use|respond in|answer in|show in|display in|keep it|make it)\b",
        lowered,
    ):
        return []

    preferences = []
    for language in ("marathi", "hindi", "english"):
        if language in lowered:
            preferences.append(f"Preferred response language: {language}")
            break

    if "bar chart" in lowered:
        preferences.append("Preferred chart type: bar chart")
    elif "line chart" in lowered:
        preferences.append("Preferred chart type: line chart")
    elif "chart" in lowered:
        preferences.append("Preferred visualization: chart")

    if "table" in lowered:
        preferences.append("Preferred format: table")
    if "concise" in lowered:
        preferences.append("Preferred summary style: concise")
    elif "detailed" in lowered:
        preferences.append("Preferred summary style: detailed")
    if "bilingual" in lowered:
        preferences.append("Preferred language format: bilingual")

    return preferences


class CopilotMemoryManager:
    """Manages scoped officer preferences via Mem0 + Qdrant."""

    def __init__(self):
        self.settings = get_copilot_settings()
        self._mem0_instance = None
        self._init_failed = False

    def _memory_enabled(self) -> bool:
        if self.settings.COPILOT_MEMORY_ENABLED and not self.settings.has_safe_memory_salt():
            logger.warning("Copilot preference memory is disabled because its production salt is unsafe.")
            return False
        return self.settings.COPILOT_MEMORY_ENABLED

    def _get_mem0(self):
        """Lazy initializer for Mem0 configured with Thesys Embedder & Qdrant."""
        if not self._memory_enabled():
            return None

        if self._init_failed:
            return None

        if self._mem0_instance is not None:
            return self._mem0_instance

        if not self.settings.THESYS_API_KEY or not str(self.settings.THESYS_API_KEY).strip():
            logger.debug("Skipping Mem0 initialization: THESYS_API_KEY is unset.")
            self._init_failed = True
            return None

        if importlib.util.find_spec("mem0") is None:
            logger.debug("Skipping Mem0 initialization: mem0 package is not installed.")
            self._init_failed = True
            return None

        try:
            from mem0 import Memory

            thesys_key = str(self.settings.THESYS_API_KEY).strip()
            gemini_key = self.settings.get_effective_gemini_key() or "dummy_gemini_key"

            config = {
                "vector_store": {
                    "provider": "qdrant",
                    "config": {
                        "url": self.settings.QDRANT_URL,
                        "api_key": self.settings.QDRANT_API_KEY,
                        "collection_name": "copilot_user_preferences",
                        "embedding_model_dims": 1536,
                    },
                },
                "embedder": {
                    "provider": "openai",
                    "config": {
                        "model": self.settings.COPILOT_EMBED_MODEL,
                        "api_key": thesys_key,
                        "openai_base_url": "https://api.thesys.dev/v1/embed",
                        "embedding_dims": 1536,
                    },
                },
                "llm": {
                    "provider": "gemini",
                    "config": {
                        "model": self.settings.COPILOT_MODEL,
                        "api_key": gemini_key,
                        "temperature": 0.0,
                        "max_tokens": 1024,
                    },
                },
                "custom_prompt": (
                    "Extract ONLY the user's interface, language, and presentation formatting preferences "
                    "(e.g., preferred language, preferred chart type, pinned district, concise vs detailed format). "
                    "DO NOT extract any personal names, figures, numbers, facts, rumors, or incident details."
                ),
            }

            self._mem0_instance = Memory.from_config(config)
            return self._mem0_instance
        except Exception as exc:
            logger.warning("Mem0 initialization failed (will operate fail-open): %s", exc)
            self._init_failed = True
            return None

    async def search_preferences(self, username: str, query: str) -> List[str]:
        """Retrieve user presentation preferences with strict 800ms fail-open timeout."""
        if not self._memory_enabled():
            return []

        pseudo_id = pseudonymize_user_id(username)

        async def _do_search() -> List[str]:
            mem = self._get_mem0()
            if not mem:
                return []
            try:
                # Run synchronous mem0 in threadpool
                loop = asyncio.get_running_loop()
                results = await loop.run_in_executor(
                    None,
                    lambda: mem.search(query=query, user_id=pseudo_id, agent_id="open-ui-copilot", limit=5),
                )
                filtered = []
                for item in results:
                    text = item.get("memory", "")
                    if is_allowed_preference(text):
                        filtered.append(text)
                return filtered
            except Exception as e:
                logger.warning("Mem0 search error (fail-open): %s", e)
                return []

        try:
            timeout_sec = self.settings.COPILOT_MEMORY_TIMEOUT_MS / 1000.0
            return await asyncio.wait_for(_do_search(), timeout=timeout_sec)
        except asyncio.TimeoutError:
            logger.warning("Mem0 preference search timed out (>%dms). Proceeding fail-open.", self.settings.COPILOT_MEMORY_TIMEOUT_MS)
            return []
        except Exception as e:
            logger.warning("Mem0 unexpected error: %s", e)
            return []

    async def add_preference_async(self, username: str, role: str, language: str, text: str) -> None:
        """Asynchronously extract and store presentation preferences in the background."""
        if not self._memory_enabled():
            return

        pseudo_id = pseudonymize_user_id(username)

        validated_preferences = _extract_validated_preferences(text)
        if not validated_preferences:
            return

        async def _do_add():
            mem = self._get_mem0()
            if not mem:
                return
            try:
                loop = asyncio.get_running_loop()
                await loop.run_in_executor(
                    None,
                    lambda: mem.add(
                        messages=[{
                            "role": "user",
                            "content": "Validated interface preferences: " + "; ".join(validated_preferences),
                        }],
                        user_id=pseudo_id,
                        agent_id="open-ui-copilot",
                        metadata={"role_class": role, "language": language},
                    ),
                )
            except Exception as e:
                logger.warning("Mem0 background add failed: %s", e)

        # Launch non-blocking background task
        asyncio.create_task(_do_add())

    async def get_all_user_memories(self, username: str) -> List[Dict[str, Any]]:
        """Retrieve all stored memories for the authenticated officer."""
        if not self._memory_enabled():
            return []

        pseudo_id = pseudonymize_user_id(username)
        mem = self._get_mem0()
        if not mem:
            return []

        try:
            loop = asyncio.get_running_loop()
            raw_memories = await loop.run_in_executor(
                None,
                lambda: mem.get_all(user_id=pseudo_id, agent_id="open-ui-copilot"),
            )
            valid = []
            for m in raw_memories:
                text = m.get("memory", "")
                if is_allowed_preference(text):
                    valid.append({
                        "id": m.get("id"),
                        "memory": text,
                        "created_at": m.get("created_at"),
                    })
            return valid
        except Exception as e:
            logger.warning("Failed to fetch user memories: %s", e)
            return []

    async def delete_user_memory(self, username: str, memory_id: str) -> bool:
        """Delete a single specific preference memory."""
        if not self._memory_enabled():
            return True
        pseudo_id = pseudonymize_user_id(username)
        mem = self._get_mem0()
        if not mem:
            return True

        try:
            loop = asyncio.get_running_loop()
            owned_memories = await loop.run_in_executor(
                None,
                lambda: mem.get_all(user_id=pseudo_id, agent_id="open-ui-copilot"),
            )
            if isinstance(owned_memories, dict):
                owned_memories = owned_memories.get("results", [])
            if not any(str(item.get("id")) == str(memory_id) for item in owned_memories):
                return False
            await loop.run_in_executor(
                None,
                lambda: mem.delete(memory_id=memory_id),
            )
            return True
        except Exception as e:
            logger.error("Failed to delete memory %s: %s", memory_id, e)
            return False

    async def delete_all_user_memories(self, username: str) -> bool:
        """'Forget Me' action: Purge all memories associated with this officer pseudonym."""
        if not self._memory_enabled():
            return True
        pseudo_id = pseudonymize_user_id(username)
        mem = self._get_mem0()
        if not mem:
            return True

        try:
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(
                None,
                lambda: mem.delete_all(user_id=pseudo_id),
            )
            return True
        except Exception as e:
            logger.error("Failed to purge memories for user %s: %s", pseudo_id, e)
            return False


# Singleton memory manager
_memory_manager: Optional[CopilotMemoryManager] = None


def get_memory_manager() -> CopilotMemoryManager:
    global _memory_manager
    if _memory_manager is None:
        _memory_manager = CopilotMemoryManager()
    return _memory_manager
