"""Assembles config → client → gated search → loop → evaluator into a single
episode runner. Installs the runtime egress guard (CLAUDE.md §7) at startup.

User isolation: the user-agnostic pieces (model client, search tool, mode
router, controller) are shared, but every user's conversations and uploaded
documents live in a per-user `UserSpace` rooted at `<store>/<sub>/`. Isolation
is enforced structurally — a request only ever touches its own user's
directory."""
from __future__ import annotations

import os
import time
from collections import OrderedDict
from pathlib import Path
from typing import Callable

from cryptography.fernet import Fernet
from dotenv import load_dotenv
from pydantic import BaseModel

from noir_agentic_demo import egress
from noir_agentic_demo.auth.config import AuthSettings
from noir_agentic_demo.conversations.store import ConversationStore
from noir_agentic_demo.documents.composite import CompositeDocumentSource
from noir_agentic_demo.documents.file_store import EncryptedFileStore
from noir_agentic_demo.documents.store import DocumentStore
from noir_agentic_demo.projects.store import ProjectStore
from noir_agentic_demo.model_client.types import Message
from noir_agentic_demo.loop.controller import LoopConfig, LoopController
from noir_agentic_demo.loop.types import EpisodeResult, StepRecord
from noir_agentic_demo.eval.judge import EpisodeJudge
from noir_agentic_demo.mode_router.router import ModeRouter
from noir_agentic_demo.router_cfg.config import RouterConfig
from noir_agentic_demo.tools.search_tool import SearchTool

CONVERSATIONS_ROOT = Path(os.environ.get("NOIR_CONVERSATIONS_PATH", "conversations_store"))

# Cap on how many per-user UserSpace objects stay resident in memory at once.
# Each holds decrypted-in-flight state + cached file stores; without a cap the
# dict grows once per distinct user forever (a slow leak under many users). The
# spaces are just in-memory caches over the encrypted on-disk stores, so evicting
# the least-recently-used one is free — it's rebuilt on that user's next request.
# Data is never lost (it lives encrypted on disk). Override via env.
MAX_USER_SPACES = int(os.environ.get("NOIR_MAX_USER_SPACES", "256"))


class EpisodeReport(BaseModel):
    result: EpisodeResult
    mode: str
    return_: float | None = None
    gate_decisions: list[dict] = []
    duration_s: float = 0.0


def _env_key(name: str, *, required: bool = False) -> bytes:
    """Fetch a Fernet key from the env (keys never live in code or the repo —
    CLAUDE.md §2.5).

    For the local/dev demo a missing key is auto-generated and persisted to .env
    on first use. In a real deployment (`required=True`, i.e. auth enabled) we
    REFUSE to auto-generate: a silently-minted key that is not durably persisted
    would make every at-rest-encrypted conversation permanently unreadable on the
    next restart. Fail loudly instead so the operator provisions a stable key."""
    key = os.environ.get(name, "")
    if not key:
        if required:
            raise RuntimeError(
                f"{name} must be set in the environment for a non-local deployment. "
                "Generate one with `python -c \"from cryptography.fernet import "
                "Fernet; print(Fernet.generate_key().decode())\"` and store it "
                "durably (never auto-generated, or encrypted data is lost on restart)."
            )
        key = Fernet.generate_key().decode()
        env = Path(".env")
        if env.exists():
            with env.open("a") as f:
                f.write(f"{name}={key}\n")
        os.environ[name] = key
    return key.encode()


class UserSpace:
    """Per-user, host-local state: encrypted conversations, projects, and
    per-conversation files. Rooted at a per-user subdirectory so one user can
    never name another user's data. Everything is encrypted at rest with the
    shared conv key and never synced (CLAUDE.md §2.3).

    Layout under <root>/<sub>/:
      *.jsonl.enc              — conversations (flat, as before)
      projects/<pid>/...       — project metadata + shared files
      conv_files/<cid>/...     — files scoped to one conversation
    """

    def __init__(self, sub: str, conv_key: bytes) -> None:
        self._root = CONVERSATIONS_ROOT / sub
        self._key = conv_key
        self.conversations = ConversationStore(self._root, conv_key)
        self.projects = ProjectStore(self._root / "projects", conv_key)
        self._conv_files: dict[str, EncryptedFileStore] = {}

    def conv_files(self, conv_id: str) -> EncryptedFileStore:
        """The file store scoped to a single conversation."""
        store = self._conv_files.get(conv_id)
        if store is None:
            store = EncryptedFileStore(self._root / "conv_files" / conv_id, self._key)
            self._conv_files[conv_id] = store
        return store

    def doc_source(
        self, conv_id: str, project_id: str | None
    ) -> CompositeDocumentSource:
        """Merged retrieval source for an episode: this project's shared files
        (if any) + this conversation's own files, conversation-weighted."""
        project_files = self.projects.files(project_id) if project_id else None
        return CompositeDocumentSource(project_files, self.conv_files(conv_id))


class Runner:
    def __init__(self, cfg: RouterConfig | None = None, enforce_egress: bool = True) -> None:
        load_dotenv()
        self.cfg = cfg or RouterConfig()
        self.auth = AuthSettings()
        if enforce_egress:
            allowed = {self.cfg.router_host, egress.BRAVE_HOST}
            if self.auth.enabled:
                allowed.update({egress.GOOGLE_JWKS_HOST, egress.GOOGLE_TOKEN_HOST})
            egress.install(allowed)
        self.client = self.cfg.make_client()
        self._conv_key = _env_key("NOIR_CONV_KEY", required=self.auth.enabled)
        # LRU cache of per-user spaces, bounded by MAX_USER_SPACES (see above).
        self._spaces: "OrderedDict[str, UserSpace]" = OrderedDict()
        self.search_tool = SearchTool(self.client)
        self.mode_router = ModeRouter(self.client)
        self.judge = EpisodeJudge(self.client)  # offline eval metric only
        self.controller = LoopController(
            self.client,
            mode_router=self.mode_router,
            tools={"web_search": self.search_tool.execute},
            config=LoopConfig(
                synthesize_answer=True,
                # Native tool calling is OFF by default: the hosted router
                # currently 502s on tool_choice="auto" ("split bridge auto tool
                # calling requires decoder tool_call_parser support" — the
                # deployed decoder lacks a tool_call_parser; diagnosed
                # 2026-07-07 via scripts/diagnose_tool_502.py). The prompted-parse
                # path needs no router-side tool support, so it keeps auto/search
                # modes working. Re-enable with NOIR_NATIVE_TOOLS=1 once OppyAI
                # redeploys the router with tool-call parsing.
                native_tools=os.environ.get("NOIR_NATIVE_TOOLS", "0") == "1",
                stream_answer_after_search=True,
                low_effort_decision=True,
                # Refusal guard (F4, docs/answer-quality-plan.md): never ship
                # "the information could not be determined" when sources were
                # actually retrieved. One extra synthesis call, failure path only.
                refusal_retry=True,
                # Opt-in (default OFF): compact answers for schedule-shaped
                # queries (weekly hours, timetables) — trades enumerate-every-day
                # completeness for a much shorter, faster synthesis. Facts are
                # unchanged (quarantine keeps them). Enable per deployment.
                concise_schedule_answers=os.environ.get(
                    "NOIR_CONCISE_SCHEDULE_ANSWERS", "0"
                ) == "1",
            ),
        )

    def space(self, sub: str) -> UserSpace:
        """Return (creating on first use) the isolated state for one user.

        Backed by a bounded LRU: touching a space marks it most-recently-used;
        when the cache is over MAX_USER_SPACES the least-recently-used space is
        dropped. Eviction is safe — a space is only an in-memory cache over the
        encrypted on-disk stores, rebuilt transparently on the user's next call."""
        space = self._spaces.get(sub)
        if space is None:
            space = UserSpace(sub, self._conv_key)
            self._spaces[sub] = space
            while len(self._spaces) > MAX_USER_SPACES:
                self._spaces.popitem(last=False)  # evict least-recently-used
        else:
            self._spaces.move_to_end(sub)  # mark most-recently-used
        return space

    def purge_user(self, sub: str) -> None:
        """Delete a user's host-local state: in-session documents (dropped with
        the space) and the encrypted conversation directory. Used by account
        deletion. The sub is structural, so this can only ever touch one user's
        own directory."""
        import shutil

        self._spaces.pop(sub, None)
        user_dir = CONVERSATIONS_ROOT / sub
        if user_dir.is_dir():
            shutil.rmtree(user_dir, ignore_errors=True)

    def run_episode(
        self,
        task: str,
        *,
        space: UserSpace,
        evaluate: bool = True,
        history: list[Message] | None = None,
        documents: "DocumentStore | CompositeDocumentSource | None" = None,
        on_step: "Callable[[StepRecord], None] | None" = None,
        on_token: "Callable[[str], None] | None" = None,
        on_consent: "Callable | None" = None,
        mode: "str | None" = None,
        extra_system: "str | None" = None,
        on_reasoning: "Callable[[int, str], None] | None" = None,
        on_phase: "Callable[[int, str], None] | None" = None,
        attached_files: "list[str] | None" = None,
    ) -> EpisodeReport:
        t0 = time.monotonic()
        # Per-episode, per-thread audit log: isolates this episode's gate
        # decisions from any concurrent episode running on another thread.
        audit = self.search_tool.gates.begin_audit()
        # Per-episode, per-thread consent callback: when present (live UI), the
        # search tool asks the user before any query leaves the host. Cleared in
        # `finally` so a pooled thread never carries a stale callback.
        self.search_tool.set_consent(on_consent)
        # Prior turns for the consent path's history-aware query condense step.
        self.search_tool.set_history(history)
        # Manual UI overrides ("chat" = no egress, "search" = force search) are
        # honored directly; "auto" (the default) and anything else fall through to
        # the agentic layer's classifier, which only splits off chitchat. A turn
        # the user ATTACHED FILES TO is never chitchat — the converse path can't
        # see documents — so skip the classifier (and its LLM chitchat call)
        # outright. Merely HAVING older files in the conversation is not enough:
        # forcing every such turn to "auto" was part of what dragged ordinary
        # chat into the document path (docs/document-context-plan.md). The
        # controller still upgrades converse -> auto when its own salience check
        # says the turn is about the files.
        if mode not in ("chat", "search"):
            mode = "auto" if attached_files else self.mode_router.classify(task)
        try:
            result = self.controller.run(
                task, history=history, documents=documents, on_step=on_step,
                mode=mode, on_token=on_token, extra_system=extra_system,
                on_reasoning=on_reasoning, on_phase=on_phase,
                attached_files=attached_files,
            )
        finally:
            self.search_tool.set_consent(None)
            self.search_tool.set_history(None)
        # Quality metric for the offline eval harness only (one extra router
        # call). The live request path passes evaluate=False. Converse turns
        # carry no task worth judging.
        ret = (
            self.judge.score(task, result)
            if evaluate and mode != "converse"
            else None
        )
        return EpisodeReport(
            result=result,
            mode=mode,
            return_=ret,
            gate_decisions=[d.model_dump() for d in audit],
            duration_s=time.monotonic() - t0,
        )
