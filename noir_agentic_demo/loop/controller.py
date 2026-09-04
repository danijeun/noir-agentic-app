"""ReAct loop controller — the integration hub (CLAUDE.md §3):
mode router → build context → ModelClient → [policy] → parse → gate
(answer / tool / continue), bounded by L and max_tokens."""
from __future__ import annotations

import re
import time
from datetime import date
from typing import Callable

from pydantic import BaseModel

from noir_agentic_demo.loop.context import ContextWindow
from noir_agentic_demo.loop.parser import (
    ParseFailure,
    _extract_answer,
    answer_prefix_pending,
    parse_action,
    split_thinking,
    strip_answer_prefix,
)
import json

from pydantic import ValidationError

from noir_agentic_demo.loop.prompts import (
    CHAT_SYSTEM_PROMPT,
    CONCISE_SCHEDULE_HINT,
    CONVERSE_SYSTEM_PROMPT,
    DOCUMENT_CONTEXT_FRAME,
    DOCUMENT_CONTEXT_FRAME_BACKGROUND,
    DUPLICATE_QUERY_OBSERVATION,
    FILE_MANIFEST_FRAME,
    REPARSE_PROMPT,
    RESYNTHESIS_NUDGE,
    SYNTHESIS_PROMPT,
    SYSTEM_PROMPT,
    SYSTEM_PROMPT_NATIVE,
    WEB_SEARCH_TOOL,
)
from noir_agentic_demo.documents.store import DocumentStore
from noir_agentic_demo.memory.store import jaccard, tokenize
from noir_agentic_demo.loop.types import (
    AgentAction,
    DocChunkRef,
    EpisodeResult,
    StepRecord,
    StepTrace,
    ToolCall,
    ToolResult,
)
from noir_agentic_demo.model_client.types import (
    CompletionRequest,
    Message,
    ModelClient,
    ToolCallRef,
    Usage,
)
from noir_agentic_demo.mode_router.presets import PRESETS
from noir_agentic_demo.mode_router.router import ModeRouter

# A tool executes a validated ToolCall and returns an observation string or a
# rich ToolResult (observation for the loop + per-source context for the UI).
Tool = Callable[[ToolCall, str], "str | ToolResult"]

# Sink for incremental visible-answer text on the live path (UI streaming).
OnToken = Callable[[str], None]

# Sink for incremental reasoning-trace text, keyed by loop step, for live local
# display of the agent's thinking (CLAUDE.md §2.4 — local display only, never
# transmitted). (step, delta).
OnReasoning = Callable[[int, str], None]

# Sink announcing the phase a loop step is entering ("decide" → "search" →
# "read" → "answer"), keyed by step. Drives the UI's live status label.
OnPhase = Callable[[int, str], None]

# Cue for "schedule-shaped" queries whose answer is a long per-day/per-slot
# enumeration (opening hours, timetables, showtimes). Used only when the
# concise_schedule_answers opt-in is on, to pick the compact synthesis path.
# Deliberately narrow: it must catch hours/schedule intent, not any query that
# merely mentions a day of the week.
_SCHEDULE_CUES = re.compile(
    r"\b(opening|open(?:ing)?\s+hours?|business\s+hours?|store\s+hours?|"
    r"hours?\s+of\s+operation|what\s+time.*\b(open|close)|schedule|timetable|"
    r"showtimes?|when\s+(?:is|does|are).*\b(open|close)|office\s+hours?)\b",
    re.IGNORECASE,
)


def _is_schedule_query(task: str) -> bool:
    return bool(_SCHEDULE_CUES.search(task or ""))


# Refusal shapes (F4, docs/answer-quality-plan.md). A synthesis that ends in one
# of these while sources WERE gathered is the failure we are hunting: the facts
# needed to answer were on the host and the answer threw them away. Deliberately
# does NOT match "could not be confirmed"/"unconfirmed" — the F1 synthesis prompt
# asks for exactly that phrasing in the one-clause uncertainty note, and matching
# it would retry good answers.
_REFUSAL_CUES = re.compile(
    r"(?i)("
    r"could not be (?:determined|found|established|identified)"
    r"|cannot be (?:determined|found|established|identified)"
    r"|could ?n[o']t be (?:determined|found|established|identified)"
    r"|(?:information|answer|address|name|distance) could not be found"
    r"|unable to determine"
    r"|do(?:es)? not (?:specify|provide|indicate|contain|mention) (?:which|the|any)"
    r"|no (?:information|data|details?) (?:was |were )?(?:available|found|provided)"
    r"|not (?:be )?(?:determined|specified|provided) (?:from|in) the"
    r")"
)


def _is_refusal(answer: str, *, max_chars: int) -> bool:
    """A refusal is a refusal CUE in a SHORT answer. Length is the discriminator:
    a good answer that merely carries a one-clause "x could not be confirmed"
    hedge still leads with substance and runs long, whereas the failure mode is a
    couple of sentences whose whole content is the refusal. False positives cost
    one extra synthesis call, never correctness — so we bias toward retrying."""
    text = (answer or "").strip()
    return bool(text) and len(text) <= max_chars and bool(_REFUSAL_CUES.search(text))


# Deictic reference to an uploaded file: the turn is ABOUT the documents even
# though the user attached nothing new this turn ("summarize it", "what does the
# pdf say", "de que trata el archivo"). Multilingual because the app mirrors the
# user's language (EN/ES cover the observed usage; extend as needed). Kept
# deliberately broad — a false positive here only restores the previous, more
# document-eager behavior, while a false negative would hide a file the user
# explicitly asked about.
_DOC_REFERENCE_CUES = re.compile(
    r"\b(?:this|that|the|attached|uploaded|my)\s+"
    r"(?:file|files|document|documents|doc|docs|pdf|paper|attachment|report|"
    r"spreadsheet|slides?|image)\b"
    r"|\b(?:el|la|los|las|este|esta|estos|estas|mi|mis)\s+"
    r"(?:archivo|archivos|documento|documentos|pdf|papel|informe|adjunto|"
    r"imagen|hoja)\b"
    r"|\b(?:summar(?:ize|y|ise)|resum(?:e|en|ir)|tl;?dr)\b"
    r"|\b(?:according to|per)\s+the\s+(?:file|document|pdf|attachment)\b",
    re.IGNORECASE,
)

# A short turn that leans entirely on its antecedent ("explain that in simpler
# terms", "y el numero exacto?"). It carries no content terms of its own, so
# BM25 against the task alone can never score it — the previous turn's
# vocabulary is the only thing that can say whether it is still about the
# documents. Bounded to SHORT turns so this stays the anaphora case it is meant
# for and never becomes "any turn in a conversation that once had a file".
_ANAPHORIC_CUES = re.compile(
    r"\b(?:it|its|that|this|these|those|them|they|the same|the latter|"
    r"eso|esto|esa|ese|estos|estas|lo mismo|ello)\b",
    re.IGNORECASE,
)
_ANAPHORIC_MAX_CHARS = 80

# Document salience for one turn (docs/document-context-plan.md).
#   foreground — the user attached files to THIS turn; the turn is about them.
#   directed   — nothing attached now, but the question references the documents
#                or genuinely matches them; treat like foreground.
#   background — files exist, this question is not about them. Manifest only,
#                excerpts only if they truly score, neutral frame, trimmed first.
DocSalience = str

# Minimum BM25 score for a retrieval hit to count as evidence that an
# unattached, unreferenced question is really about the documents. BM25 scores
# are unnormalized, but a hit below this is a stopword-ish or expansion-term
# coincidence rather than a topical match (expansion terms enter at PRF_WEIGHT
# 0.4 and history terms at AUX_WEIGHT 0.35, so weak scores are easy to
# manufacture — see documents/rank.py).
DOC_DIRECTED_SCORE_FLOOR = 1.0


class LoopConfig(BaseModel):
    L: int = 4
    # Working context budget. Sized for nano's 64K window at 56K; Nemotron-3-Super
    # has native 1M context (capped ~256K by serving VRAM, §4), so we raise this
    # to 128K — a large jump that stays well under the serving cap (which is itself
    # unconfirmed). This is only a trim threshold: short turns cost the same; it
    # just stops long uploaded docs / history from being trimmed away. Bumped
    # 2026-06-29 (P3).
    context_token_budget: int = 128_000
    min_reserve_tokens: int = 8_192  # output headroom (answer + thinking) per step
    max_searches: int = 2
    duplicate_query_threshold: float = 0.8
    synthesize_answer: bool = False  # extra router call to polish short tool-based answers
    synthesize_below_chars: int = 200
    # Search-mode speed lever (profiled 2026-06-22): the ReAct decision steps
    # only emit a tool block or extract an answer from the quarantined summary —
    # neither needs a full reasoning dump, which costs ~6s/step on the hosted
    # router. Run those steps thinking-OFF; the forced terminal synthesis keeps
    # thinking ON so the deliberate fallback answer is unaffected. Toggle off to
    # A/B against the all-thinking baseline.
    fast_react_steps: bool = True
    max_history_turns: int = 20  # prior user/assistant messages replayed (P3: 12→20)
    doc_chunks_k: int = 10  # attached-document excerpts retrieved per episode
    # When the whole uploaded corpus fits under this many characters (~6K tokens
    # against the 128K budget), skip BM25 and include every chunk: ranking a
    # 2-page file only risks dropping it (a generic query like "summarize this
    # file" scores every chunk zero). Larger corpora still rank top-k, with a
    # leading-chunks fallback when ranking finds nothing.
    doc_full_include_chars: int = 24_000
    synthesis_max_tokens: int = 1536  # terminal/polish synthesis output budget
    # Native tool calling (confirmed on the router 2026-06-29): the tool-capable
    # modes (auto/search) request searches via the native web_search function and
    # answer in plain text, instead of prompted-JSON + ANSWER:-marker parsing.
    # Eliminates parse/reparse round-trips and marker fragility. Enabled in
    # production via Runner; defaults OFF here so the legacy prompted-parse path
    # stays the documented fallback (and its test coverage) for one release / A/B.
    native_tools: bool = False
    # Latency lever (profiled 2026-06-29: the post-search answer step ran as a
    # SILENT, non-streaming native call costing ~28s of dead air). Once a search
    # has returned, the answer is a synthesis over the quarantined facts — so we
    # produce it via the STREAMING, tool-less synthesis path instead of another
    # native answer step. The user sees tokens as they are produced, and a
    # redundant round-trip is dropped. The know-vs-search DECISION still happens
    # on the first, tool-capable step; this only changes how the post-search
    # answer is generated. Trade-off: the agent no longer issues a SECOND
    # refining search (rare, and each costs ~25s) — toggle off to restore it.
    # Defaults OFF here (legacy/stub path unchanged); enabled in production via
    # Runner, mirroring native_tools.
    stream_answer_after_search: bool = False
    # Latency lever (profiled 2026-06-29: the first, know-vs-search DECISION step
    # ran full-thinking at ~6-12s). low_effort keeps reasoning ON but short
    # (~3x fewer tokens, confirmed on Super) so the "do I actually know this?"
    # judgement is preserved at lower latency. Historically this step was kept
    # full-thinking to avoid skipping needed searches — so this is A/B-gated and
    # enabled in Runner only. Toggle off to restore full-thinking decisions.
    low_effort_decision: bool = False
    # Opt-in latency lever for schedule-shaped answers (weekly opening hours,
    # timetables). Profiled 2026-07-21: such a query is answered by an inherently
    # long enumeration (all 7 days) that the router decodes at ~30-35 tok/s, and it
    # is generated TWICE — once by the quarantine summarizer, once by synthesis.
    # When ON, the SYNTHESIS pass is asked for a compact summary (group same-hours
    # days, name the closed days, point to the source) and capped at
    # `schedule_answer_max_tokens`. The quarantine keeps every fact, so accuracy is
    # unchanged — only the final presentation is shortened, trading completeness
    # for speed. Default OFF (long-form answers stay full); enabled via
    # NOIR_CONCISE_SCHEDULE_ANSWERS in Runner.
    concise_schedule_answers: bool = False
    schedule_answer_max_tokens: int = 400
    # Refusal guard (F4, docs/answer-quality-plan.md). When a synthesis comes back
    # as a refusal ("could not be determined") even though sources WERE gathered,
    # spend ONE more synthesis call that restates the fact-fusion rule as an
    # instruction. Fires only on the failure path, so it costs nothing on a turn
    # that already answered. The retry does NOT stream (the refusal has usually
    # already been streamed; the `final` event carries the authoritative answer
    # and the UI replaces the streamed text with it — same mechanism the existing
    # `synthesize_answer` polish path relies on). Defaults OFF here so the legacy
    # path and its tests are unchanged; enabled in production via Runner.
    refusal_retry: bool = False
    refusal_max_chars: int = 900  # above this an answer has real content, not just a refusal
    # Per-turn document salience (docs/document-context-plan.md, 2026-08-11).
    # When ON, a turn whose question is NOT about the attached files gets the
    # manifest plus genuinely-scoring excerpts only — no full-include bypass, no
    # lead-chunk fallback, no per-doc coverage floor, and a neutral frame that
    # says to ignore irrelevant excerpts. Those three inclusion guarantees were
    # each added to fix documents being UNDER-used; they overshot into the agent
    # explaining the last attached file in answer to unrelated questions. This
    # keeps them for foreground/directed turns and drops them for background
    # ones. Toggle OFF to restore the old always-include behavior.
    doc_salience_gating: bool = True


class LoopController:
    def __init__(
        self,
        client: ModelClient,
        mode_router: ModeRouter | None = None,
        tools: dict[str, Tool] | None = None,
        config: LoopConfig | None = None,
    ) -> None:
        self._client = client
        self._mode_router = mode_router or ModeRouter()
        self._tools = tools or {}
        self._cfg = config or LoopConfig()

    def run(
        self,
        task: str,
        history: list[Message] | None = None,
        documents: DocumentStore | None = None,
        on_step: "Callable[[StepRecord], None] | None" = None,
        mode: "str | None" = None,
        on_token: "OnToken | None" = None,
        on_reasoning: "OnReasoning | None" = None,
        on_phase: "OnPhase | None" = None,
        attached_files: "list[str] | None" = None,
    ) -> EpisodeResult:
        # Callers that already classified (e.g. Runner.run_episode) pass the mode
        # in so we don't re-run classify — which, with an LLM-backed mode router,
        # is a full redundant router round-trip per episode.
        mode = mode or self._mode_router.classify(task)
        # How much this turn is ABOUT the attached files (see _doc_salience).
        # Computed before the converse check because it decides it.
        salience = self._doc_salience(task, documents, attached_files, history)
        # A turn that is about uploaded files is never chitchat: the converse
        # fast-path builds its own context and would make the files structurally
        # unreachable ("mira este archivo" must not skip the documents). A bare
        # pleasantry in a conversation that merely HAS old files attached is
        # still chitchat, though — upgrading those was part of what dragged
        # every turn into the document-explaining path.
        if mode == "converse" and salience != "background":
            mode = "auto"
        if mode == "converse":
            return self._converse(task, history, on_step, on_token, on_reasoning)
        preset = PRESETS[mode]
        # The self-deciding "auto" agent and the manual "search" override both
        # carry the ReAct scaffolding + web_search: the model itself settles
        # know-vs-search in-context (CLAUDE.md §3). Only the manual "chat"
        # override answers from the model's own knowledge with NO tool exposed —
        # a leaner prompt WITHOUT the search few-shots (whose "capital of France"
        # example could collide with replayed history and get copied).
        tools_allowed = mode in ("auto", "search")
        # Native tool calling for the tool-capable modes (auto/search): structured
        # web_search calls + plain-text answers, no ANSWER:/json parsing.
        native = self._cfg.native_tools and tools_allowed
        if not tools_allowed:
            base_prompt = CHAT_SYSTEM_PROMPT
        else:
            base_prompt = SYSTEM_PROMPT_NATIVE if native else SYSTEM_PROMPT
        system = base_prompt.replace("{date}", date.today().strftime("%A, %B %d, %Y"))
        # Manual "search" override = the user explicitly asked to look it up, so
        # search at least once before answering even if the model thinks it knows.
        if mode == "search":
            system += (
                "\n\nThe user explicitly requested a web search this turn: begin "
                "by issuing ONE web_search for current information before "
                "answering, even if you believe you already know the answer."
            )
        ctx = ContextWindow(
            system,
            self._cfg.context_token_budget,
            reserve=self._cfg.min_reserve_tokens,
        )
        # Local ingest stage (CLAUDE.md §3): retrieve only the relevant chunks of
        # any uploaded documents and fold them in as trusted prompt context. The
        # manifest goes in whenever files exist AT ALL — retrieval can come back
        # empty (unreadable file, vocabulary mismatch) and the model must still
        # know the files are there rather than deny them.
        doc_chunks = self._retrieve_documents(task, documents, history, salience)
        doc_metas = documents.documents if documents is not None else []
        doc_context = (
            self._format_doc_context(doc_metas, doc_chunks, salience)
            if doc_metas else ""
        )
        # Placement by salience (docs/document-context-plan.md). A BACKGROUND
        # block goes in FIRST, ahead of the replayed conversation: it is then
        # both further from the question (less recency pull, since it is a
        # user-role message that otherwise reads as something the user just
        # said) and the first thing evicted when the context budget binds — the
        # old ordering trimmed real conversation history while keeping an
        # irrelevant document. A foreground/directed block keeps its position
        # adjacent to the question, where it belongs, and is PINNED so
        # history-trimming can never drop the material the turn is about.
        if doc_context and salience == "background":
            ctx.append("user", doc_context)
        # Replay prior conversation (user inputs + final answers only — never
        # tool observations or thinking) so follow-ups need no restated context.
        for msg in (history or [])[-2 * self._cfg.max_history_turns :]:
            ctx.append(msg.role, msg.content)
        if doc_context and salience != "background":
            ctx.append("user", doc_context, pin=True)
        ctx.append("user", task, pin=True)
        steps: list[StepRecord] = []
        traces: list[StepTrace] = []
        answer = ""
        used_tool = False
        issued_queries: list[set[str]] = []
        dup_denials = 0  # repeated duplicate queries → force synthesis
        final_step = False  # sticky once forced
        searched = False  # sticky once a web_search has been executed this episode
        # Opt-in compact-answer path for schedule-shaped queries (weekly hours,
        # timetables): both post-search synthesis calls below use it. Computed
        # once from the immutable task so the two call sites stay in sync.
        concise_schedule = (
            self._cfg.concise_schedule_answers and _is_schedule_query(task)
        )

        for step in range(1, self._cfg.L + 1):
            if ctx.remaining() < self._cfg.min_reserve_tokens:
                answer = "(episode terminated: context budget exhausted)"
                break
            # Post-search answer streams (see LoopConfig.stream_answer_after_search):
            # the facts are gathered, so synthesize the answer via the streaming,
            # tool-less path instead of a silent non-streaming native answer step.
            if searched and self._cfg.stream_answer_after_search:
                t0 = time.monotonic()
                if on_phase is not None:
                    on_phase(step, "answer")
                synth, synth_usage, synth_thinking = self._synthesize(
                    ctx, preset, on_token, self._reasoning_sink(on_reasoning, step),
                    concise_schedule=concise_schedule,
                )
                answer = synth or answer or (
                    "(no answer could be synthesized from the information gathered)"
                )
                answer = self._guard_refusal(answer, ctx, preset, traces)
                traces.append(
                    StepTrace(step=step, visible=answer, thinking=synth_thinking)
                )
                record = StepRecord(
                    step=step, mode=mode, router_calls=1,
                    latency_ms=(time.monotonic() - t0) * 1000,
                    usage=synth_usage, action_kind="answer",
                )
                steps.append(record)
                if on_step is not None:
                    on_step(record)
                break
            final_step = final_step or step == self._cfg.L or dup_denials >= 2

            t0 = time.monotonic()
            router_calls = 0
            parse_retries = 0
            action: AgentAction | None = None
            trace = StepTrace(step=step)

            # The know-vs-search DECISION (CLAUDE.md §3) needs deliberation: run
            # thinking ON until the first search returns, or the model skips the
            # "do I actually know this?" reasoning and answers stale facts from
            # memory (sometimes with a fabricated citation). Post-search
            # extraction/synthesis is mechanical, so the fast_react_steps speed
            # lever drops THOSE steps to low_effort (confirmed on Super,
            # 2026-06-29): reasoning stays ON but short (~3x fewer tokens) so the
            # step keeps its judgement — fixing the old thinking-OFF risk of
            # skipping a needed search — at near the same latency. chat keeps its
            # preset (off).
            fast_phase = (
                self._cfg.fast_react_steps and tools_allowed and used_tool
            )
            step_thinking = preset.enable_thinking
            # low_effort on post-search steps (fast_phase) and, when A/B-enabled,
            # on the first know-vs-search decision step too.
            step_low_effort = preset.enable_thinking and (
                fast_phase or self._cfg.low_effort_decision
            )

            # Live status label: the first tool-capable step (before any search)
            # is the know-vs-search decision; later steps are answering.
            if on_phase is not None:
                on_phase(step, "decide" if (tools_allowed and not used_tool) else "answer")
            step_reasoning = self._reasoning_sink(on_reasoning, step)

            pending_tc: ToolCallRef | None = None
            if native:
                action, resp, pending_tc = self._native_step(
                    ctx, preset, step_thinking, step_low_effort, on_token, trace,
                    step_reasoning,
                )
                router_calls += 1
            else:
                for attempt in range(2):  # one corrective re-prompt max (R3.1)
                    req = CompletionRequest(
                        messages=ctx.messages(),
                        max_tokens=preset.max_tokens,
                        # The corrective retry is a pure format fix (the model
                        # already reasoned on attempt 0) — run it thinking-OFF so a
                        # stray reparse can't cost another full reasoning dump.
                        enable_thinking=step_thinking and attempt == 0,
                        low_effort=step_low_effort and attempt == 0,
                        sampling=preset.sampling,
                    )
                    # Stream the step on the live path: if it turns out to be the
                    # final ANSWER, its tokens reach the user as produced; if it is
                    # a tool call, the answer-sink emits nothing (no ANSWER: marker).
                    resp = self._complete(
                        req, on_token, react=True, on_reasoning=step_reasoning
                    )
                    router_calls += 1
                    ctx.append("assistant", resp.content)
                    thinking, visible = split_thinking(resp.content)
                    trace.thinking = f"{trace.thinking}\n\n{thinking}".strip() if trace.thinking else thinking
                    trace.visible = visible
                    try:
                        action = parse_action(resp.content)
                        break
                    except ParseFailure as exc:
                        parse_retries += 1
                        if attempt == 0:
                            ctx.append("user", REPARSE_PROMPT.format(error=str(exc)[:200]))

            if action is None:
                action = AgentAction(kind="continue")

            terminate = False
            if action.kind == "answer":
                answer = action.answer or ""
                terminate = True
            elif final_step:
                # Tools are exhausted (step limit or repeated duplicate queries)
                # but the model did not answer. Force ONE decisive synthesis from
                # everything gathered and stop — this is what kills the spin where
                # the model keeps re-issuing tool calls all the way to L.
                if pending_tc is not None:
                    # Native protocol: the just-appended assistant tool_call MUST
                    # be answered by a tool message or the next call is rejected.
                    # We are not running it (budget reached), so close it out.
                    ctx.append_message(Message(
                        role="tool", tool_call_id=pending_tc.id,
                        content=("Search budget reached — do not call tools. "
                                 "Answer from the facts already gathered."),
                    ))
                router_calls += 1
                if on_phase is not None:
                    on_phase(step, "answer")
                synth, _, synth_thinking = self._synthesize(
                    ctx, preset, on_token, self._reasoning_sink(on_reasoning, step),
                    concise_schedule=concise_schedule,
                )
                answer = synth or answer or (
                    "(no answer could be synthesized from the information gathered)"
                )
                answer = self._guard_refusal(answer, ctx, preset, traces + [trace])
                trace.visible = answer
                if synth_thinking:
                    trace.thinking = (
                        f"{trace.thinking}\n\n{synth_thinking}".strip()
                        if trace.thinking else synth_thinking
                    )
                terminate = True
            elif action.kind == "tool" and action.tool_call and not tools_allowed:
                # chat/thinking expose no tool — never issue egress here. Redirect
                # the model back to answering from its own knowledge.
                ctx.append("user", (
                    "No tools are available on this turn. Answer the user's "
                    "latest message now from your own knowledge with ANSWER:."
                ))
            elif action.kind == "tool" and action.tool_call:
                used_tool = True
                searched = True  # next iteration synthesizes the answer (streamed)
                trace.tool_query = action.tool_call.query
                trace.tool_reason = action.tool_call.reason
                if on_phase is not None:
                    on_phase(step, "search")
                result = self._run_tool(action, task, issued_queries)
                if on_phase is not None:
                    on_phase(step, "read")
                if isinstance(result, ToolResult):
                    observation = result.observation
                    trace.sources = result.sources
                else:
                    observation = result
                dup_denials = (
                    dup_denials + 1 if observation == DUPLICATE_QUERY_OBSERVATION else 0
                )
                trace.observation = observation
                if pending_tc is not None:
                    # Native: the search result is the tool message answering the
                    # assistant tool_call (still quarantined/untrusted content).
                    ctx.append_message(Message(
                        role="tool", tool_call_id=pending_tc.id, content=observation
                    ))
                else:
                    ctx.append("user", observation)
            elif action.kind == "continue":
                ctx.append("user", "Continue. End with ANSWER: or a json tool block.")

            traces.append(trace)
            record = StepRecord(
                step=step,
                mode=mode,
                router_calls=router_calls,
                latency_ms=(time.monotonic() - t0) * 1000,
                usage=resp.usage,
                action_kind="answer" if terminate else action.kind,
                parse_retries=parse_retries,
            )
            steps.append(record)
            if on_step is not None:
                # Live progress for streaming UIs. Telemetry-safe (counts/timings
                # only — StepRecord carries no content, CLAUDE.md §2.4).
                on_step(record)

            if terminate:
                break
        else:
            answer = answer or "(step limit reached: best-effort answer unavailable)"

        if (
            self._cfg.synthesize_answer
            and used_tool
            and answer
            and len(answer) < self._cfg.synthesize_below_chars
        ):
            answer = self._synthesize(ctx, preset)[0] or answer

        return EpisodeResult(
            answer=answer, steps=steps, traces=traces, doc_chunks=doc_chunks
        )

    @staticmethod
    def _reasoning_sink(
        on_reasoning: "OnReasoning | None", step: int
    ) -> "OnToken | None":
        """Bind the step number onto an OnReasoning sink so the streaming client
        (which only sees deltas) can forward them tagged with their loop step."""
        if on_reasoning is None:
            return None
        return lambda delta: on_reasoning(step, delta)

    def _complete(
        self,
        req: CompletionRequest,
        on_token: "OnToken | None",
        *,
        react: bool,
        on_reasoning: "OnToken | None" = None,
    ):
        """Plain complete when there is no live sink (tests, eval); otherwise
        stream and forward incremental visible-answer text to on_token. Reasoning
        deltas, when a sink is given, stream to on_reasoning for live display."""
        if on_token is None and on_reasoning is None:
            return self._client.complete(req)
        return self._client.complete_streaming(
            req,
            self._answer_sink(on_token, react=react) if on_token else (lambda _d: None),
            on_reasoning,
        )

    @staticmethod
    def _answer_sink(on_token: "OnToken", *, react: bool) -> "OnToken":
        """Stateful filter over raw deltas. Re-derives the visible answer from the
        full text so far (stripping thinking; for ReAct steps, only after the
        ANSWER: marker) and emits just the newly-appended characters — so a tool
        step or in-progress reasoning streams nothing.

        Non-ReAct steps (synthesis, converse) stream their whole output as the
        answer, but the model still copies an `ANSWER:` prefix out of context, so
        strip a LEADING marker here too — holding emission back for the few
        characters it takes to know whether one is arriving."""
        state = {"full": "", "emitted": 0}

        def sink(delta: str) -> None:
            state["full"] += delta
            _, visible = split_thinking(state["full"])
            if react:
                text = _extract_answer(visible)
            else:
                if answer_prefix_pending(visible):
                    return
                text = strip_answer_prefix(visible)
            if text and len(text) > state["emitted"]:
                on_token(text[state["emitted"] :])
                state["emitted"] = len(text)

        return sink

    def _native_step(
        self,
        ctx: ContextWindow,
        preset,
        step_thinking: bool,
        step_low_effort: bool,
        on_token: "OnToken | None",
        trace: StepTrace,
        on_reasoning: "OnToken | None" = None,
    ) -> "tuple[AgentAction, object, ToolCallRef | None]":
        """One ReAct step using native tool calling: the model either returns a
        structured web_search tool_call or answers in plain text — no ANSWER:/json
        parsing, no corrective reparse. Returns (action, response, pending_tool).
        The pending_tool, when set, MUST be answered by a tool message before the
        next router call (OpenAI tool protocol)."""
        req = CompletionRequest(
            messages=ctx.messages(),
            max_tokens=preset.max_tokens,
            enable_thinking=step_thinking,
            low_effort=step_low_effort,
            sampling=preset.sampling,
            tools=[WEB_SEARCH_TOOL],
        )
        # Non-streaming on purpose: on a tool-call step this router does NOT emit
        # structured `tool_calls` over the stream — it leaks the raw qwen markup
        # (`<parameter=...>`) through the content delta channel, so streaming here
        # loses the tool call entirely and the loop spins (verified live
        # 2026-06-30). Non-streaming also sidesteps the hosted router's mid-stream
        # chunked-read faults. We still feed the panel: the reasoning trace is
        # pushed to on_reasoning as one chunk once the step lands (the decision
        # step is short under low_effort, so per-token streaming buys little — the
        # tool-less synthesis/answer path still streams token-by-token).
        resp = self._client.complete(req)
        trace.thinking = resp.reasoning or split_thinking(resp.content)[0]
        if on_reasoning is not None and trace.thinking:
            on_reasoning(trace.thinking)

        if resp.tool_calls:
            tc = resp.tool_calls[0]
            # Replay the assistant tool_call turn so the router has the pair.
            ctx.append_message(Message(
                role="assistant", content=resp.content or "", tool_calls=[tc]
            ))
            try:
                args = json.loads(tc.function.arguments or "{}")
            except (json.JSONDecodeError, TypeError):
                args = {}
            args["tool"] = "web_search"
            try:
                tool_call = ToolCall.model_validate(args)
            except ValidationError:
                tool_call = None
            if tool_call is None:
                # Malformed args: close the call out so the next turn is valid.
                ctx.append_message(Message(
                    role="tool", tool_call_id=tc.id,
                    content="Invalid search arguments. Answer from your own knowledge.",
                ))
                return AgentAction(kind="continue"), resp, None
            return AgentAction(kind="tool", tool_call=tool_call), resp, tc

        # No tool call → plain-text answer. Emit it once to the live sink (we held
        # back deltas above to avoid leaking any tool-call markup).
        _, visible = split_thinking(resp.content)
        answer = (_extract_answer(visible) or visible).strip()
        ctx.append_message(Message(role="assistant", content=resp.content or ""))
        trace.visible = answer
        if on_token is not None and answer:
            on_token(answer)
        return AgentAction(kind="answer", answer=answer), resp, None

    def _converse(
        self,
        task: str,
        history: list[Message] | None,
        on_step: "Callable[[StepRecord], None] | None",
        on_token: "OnToken | None" = None,
        on_reasoning: "OnReasoning | None" = None,
    ) -> EpisodeResult:
        """Plain-conversation path: one natural reply, no ReAct protocol, no
        tools, no parse/reparse loop. This is what keeps a bare 'good job' from
        being dragged through the search machinery (the empty-answer spin)."""
        preset = PRESETS["converse"]
        ctx = ContextWindow(
            CONVERSE_SYSTEM_PROMPT,
            self._cfg.context_token_budget,
            reserve=self._cfg.min_reserve_tokens,
        )
        for msg in (history or [])[-2 * self._cfg.max_history_turns :]:
            ctx.append(msg.role, msg.content)
        ctx.append("user", task, pin=True)
        t0 = time.monotonic()
        resp = self._complete(
            CompletionRequest(
                messages=ctx.messages(),
                max_tokens=preset.max_tokens,
                enable_thinking=preset.enable_thinking,
                sampling=preset.sampling,
            ),
            on_token,
            react=False,  # converse output IS the answer (no ANSWER: marker)
            on_reasoning=self._reasoning_sink(on_reasoning, 1),
        )
        _, answer = split_thinking(resp.content)
        # CONVERSE_SYSTEM_PROMPT says not to use the marker; strip it anyway.
        answer = strip_answer_prefix(answer).strip() or (
            "Happy to help — what would you like to do next?"
        )
        record = StepRecord(
            step=1,
            mode="converse",
            router_calls=1,
            latency_ms=(time.monotonic() - t0) * 1000,
            usage=resp.usage,
            action_kind="answer",
        )
        if on_step is not None:
            on_step(record)
        trace = StepTrace(step=1, visible=answer)
        return EpisodeResult(answer=answer, steps=[record], traces=[trace])

    # How much recent conversation joins the retrieval query as downweighted
    # auxiliary terms: the last N user turns, capped so one long turn cannot
    # drown the current question's vocabulary.
    _AUX_HISTORY_TURNS = 2
    _AUX_HISTORY_CHARS = 800

    def _doc_salience(
        self,
        task: str,
        documents: DocumentStore | None,
        attached_files: "list[str] | None" = None,
        history: list[Message] | None = None,
    ) -> DocSalience:
        """How much this turn is ABOUT the attached files
        (docs/document-context-plan.md).

        - "foreground": the user attached files to THIS turn. Whatever they
          asked, the files are the subject — this is the signal the server
          already had (`ChatRequest.file_ids`) and used only to draw chips.
        - "directed": nothing attached now, but the question names a document
          deictically ("summarize the pdf") or genuinely matches one above the
          BM25 floor. Follow-ups about an earlier upload land here.
        - "background": files exist, this question is not about them.

        Local only — regex plus the BM25 index that retrieval builds anyway, so
        this costs no router call and no egress."""
        if documents is None or len(documents) == 0:
            return "background"
        if not self._cfg.doc_salience_gating:
            # A/B escape hatch: treat every turn as document-directed, i.e. the
            # pre-2026-08-11 always-include behavior.
            return "directed"
        if attached_files:
            return "foreground"
        if _DOC_REFERENCE_CUES.search(task or ""):
            return "directed"
        # No explicit signal — let the corpus speak. A real topical match scores
        # well above the floor; a stopword/expansion coincidence does not.
        # Deliberately WITHOUT aux_query: recent-history terms (AUX_WEIGHT) would
        # make this circular, keeping every later turn of a conversation pinned
        # to a file it once discussed.
        hits = documents.retrieve(task, k=1)
        if hits and hits[0].score >= DOC_DIRECTED_SCORE_FLOOR:
            return "directed"
        # The one case where history legitimately decides: a SHORT anaphoric
        # follow-up ("explain that more simply") carries no content terms of its
        # own, so the check above cannot fire even when the turn plainly
        # continues a document discussion. Here the antecedent's vocabulary is
        # the only available signal — which is exactly what aux_query is for —
        # and the length bound keeps it from generalizing into the circular case.
        if len(task or "") <= _ANAPHORIC_MAX_CHARS and _ANAPHORIC_CUES.search(task or ""):
            recent_user = [m.content for m in (history or []) if m.role == "user"]
            aux = " ".join(recent_user[-self._AUX_HISTORY_TURNS :])[
                -self._AUX_HISTORY_CHARS :
            ]
            if aux:
                hits = documents.retrieve(task, k=1, aux_query=aux)
                if hits and hits[0].score >= DOC_DIRECTED_SCORE_FLOOR:
                    return "directed"
        return "background"

    def _retrieve_documents(
        self,
        task: str,
        documents: DocumentStore | None,
        history: list[Message] | None = None,
        salience: DocSalience = "directed",
    ) -> list[DocChunkRef]:
        """Chunks to fold into the prompt, never silently empty while readable
        content exists: a small corpus is included whole (ranking it only risks
        dropping it), a large one is ranked top-k — with recent user turns as
        downweighted auxiliary terms, so an anaphoric follow-up ("and the exact
        number?") still finds what its antecedent turn was about — and a
        zero-recall ranking (generic query — "summarize this file" shares no
        terms with the file) falls back to each file's leading chunks.

        All three of those inclusion guarantees are conditional on the turn
        being ABOUT the documents. On a "background" turn they are exactly the
        wrong behavior — they are what put an irrelevant file in front of the
        model and got it explained back (docs/document-context-plan.md) — so
        that turn gets ranked hits only, and only ones that actually score."""
        if documents is None or len(documents) == 0:
            return []
        if salience == "background":
            # No full-include, no lead-chunk fallback, no per-doc floor. BM25
            # already drops zero-score chunks, so an unrelated upload
            # contributes nothing at all — which is the point.
            recent_user = [m.content for m in (history or []) if m.role == "user"]
            aux = " ".join(recent_user[-self._AUX_HISTORY_TURNS :])[
                -self._AUX_HISTORY_CHARS :
            ]
            return [
                DocChunkRef(doc=r.doc, index=r.index, text=r.text, score=r.score)
                for r in documents.retrieve(
                    task, k=self._cfg.doc_chunks_k, aux_query=aux
                )
            ]
        corpus = documents.all_chunks()
        if sum(len(c.text) for c in corpus) <= self._cfg.doc_full_include_chars:
            hits = corpus
        else:
            recent_user = [m.content for m in (history or []) if m.role == "user"]
            aux = " ".join(recent_user[-self._AUX_HISTORY_TURNS :])[
                -self._AUX_HISTORY_CHARS :
            ]
            hits = documents.retrieve(task, k=self._cfg.doc_chunks_k, aux_query=aux)
            if not hits:
                hits = self._lead_chunks(corpus, self._cfg.doc_chunks_k)
            else:
                hits = self._ensure_doc_coverage(
                    hits, corpus, self._cfg.doc_chunks_k
                )
        return [
            DocChunkRef(doc=r.doc, index=r.index, text=r.text, score=r.score)
            for r in hits
        ]

    @staticmethod
    def _ensure_doc_coverage(hits: list, corpus: list, k: int) -> list:
        """Guarantee every uploaded file is represented in the retrieved set.

        Global BM25 top-k has no per-document floor: when one file matches the
        query strongly it can win ALL k slots and starve the others, so the
        model receives excerpts from a single file and looks like it "only
        checked the first one". This reserves one chunk per file — its
        best-scoring hit if it has one, else its lead chunk — then fills the
        remaining budget with the next-strongest ranked hits. The cap grows to
        the number of files when they outnumber k so none is dropped (upload
        counts are small and bounded, so this stays well within the context
        budget); otherwise it stays at k, trading the weakest over-represented
        hits for coverage. Order stays score-first so the strongest evidence
        still leads."""
        best_hit: dict[str, object] = {}
        for h in hits:
            cur = best_hit.get(h.doc)
            if cur is None or h.score > cur.score:
                best_hit[h.doc] = h
        # Files in upload order, with each file's leading chunk as a fallback.
        lead_by_doc: dict[str, object] = {}
        doc_order: list[str] = []
        for c in corpus:
            if c.doc not in lead_by_doc:
                lead_by_doc[c.doc] = c
                doc_order.append(c.doc)
        floor = [best_hit.get(d) or lead_by_doc[d] for d in doc_order]
        floor_keys = {(f.doc, f.index) for f in floor}
        extras = sorted(
            (h for h in hits if (h.doc, h.index) not in floor_keys),
            key=lambda h: h.score,
            reverse=True,
        )
        limit = max(k, len(doc_order))
        return (floor + extras)[:limit]

    @staticmethod
    def _lead_chunks(corpus: list, k: int) -> list:
        """Round-robin the leading chunks of each document (its opening content
        is the best generic material) so every file is represented, up to k."""
        by_doc: dict[str, list] = {}
        for c in corpus:
            by_doc.setdefault(c.doc, []).append(c)
        out: list = []
        depth = 0
        while len(out) < k:
            layer = [cs[depth] for cs in by_doc.values() if depth < len(cs)]
            if not layer:
                break
            out.extend(layer[: k - len(out)])
            depth += 1
        return out

    @staticmethod
    def _format_doc_context(
        metas: list, chunks: list[DocChunkRef], salience: DocSalience = "directed"
    ) -> str:
        """Manifest of every uploaded file (always), followed by the selected
        excerpts (when any). `metas` duck-types ExtractedDoc/StoredFileMeta:
        name + note are what the model needs to acknowledge unreadable files.

        `salience` picks the excerpt frame: the authoritative "source material,
        answer thoroughly from these" framing when the turn is about the files,
        and a neutral "reference material, ignore if irrelevant" framing when it
        is not. The manifest itself is unconditional either way — the model must
        always know the files exist so it never denies a file the user can see."""
        listing = "\n".join(
            f"- {m.name}" + (f" — {m.note}" if getattr(m, "note", "") else "")
            for m in metas
        )
        parts = [FILE_MANIFEST_FRAME.format(listing=listing)]
        if chunks:
            excerpts = "\n\n".join(
                f"--- {c.doc} (excerpt {c.index + 1}) ---\n{c.text}" for c in chunks
            )
            # Every distinct file the excerpts draw from (upload order preserved)
            # so the frame names them all rather than biasing toward the first.
            doc_names = ", ".join(dict.fromkeys(c.doc for c in chunks))
            frame = (
                DOCUMENT_CONTEXT_FRAME_BACKGROUND
                if salience == "background"
                else DOCUMENT_CONTEXT_FRAME
            )
            parts.append(frame.format(doc_names=doc_names, excerpts=excerpts))
        return "\n\n".join(parts)

    def _synthesize(
        self,
        ctx: ContextWindow,
        preset,
        on_token: "OnToken | None" = None,
        on_reasoning: "OnToken | None" = None,
        *,
        concise_schedule: bool = False,
        nudge: bool = False,
    ) -> "tuple[str, Usage, str]":
        """One extra router call to produce/polish a tool-grounded answer.
        Returns (visible_answer, usage, reasoning_trace).
        Used both to polish short answers and as the forced terminal synthesis
        when the loop runs out of tool budget. Runs low_effort (confirmed on
        Super, 2026-06-29): the quarantine already extracted the facts, so this
        is mostly synthesis — a short reasoning pass orders/weighs them into a
        better fallback answer than thinking-OFF gave, at a fraction of full
        cost. Streams its output to the user on the live path (whole output is
        the answer).

        `concise_schedule` (opt-in, set by the caller for schedule-shaped
        queries): ask for a compact summary and cap the output budget lower, so
        a long per-day hours enumeration is decoded in a fraction of the time.
        Facts are unaffected — the quarantine still holds them all; only the
        presentation is shortened (see LoopConfig.concise_schedule_answers)."""
        prompt = SYNTHESIS_PROMPT
        max_tokens = self._cfg.synthesis_max_tokens
        if concise_schedule:
            prompt = SYNTHESIS_PROMPT + CONCISE_SCHEDULE_HINT
            max_tokens = self._cfg.schedule_answer_max_tokens
        if nudge:
            # Refusal retry (F4): the base prompt already permits fact fusion, and
            # the model refused anyway — so restate it as a direct instruction.
            # Full token budget: a compact-schedule cap would re-starve the retry.
            prompt = SYNTHESIS_PROMPT + RESYNTHESIS_NUDGE
            max_tokens = self._cfg.synthesis_max_tokens
        ctx.append("user", prompt)
        resp = self._complete(
            CompletionRequest(
                messages=ctx.messages(),
                max_tokens=max_tokens,
                enable_thinking=True,
                low_effort=True,
                sampling=preset.sampling,
            ),
            on_token,
            react=False,
            on_reasoning=on_reasoning,
        )
        thinking, visible = split_thinking(resp.content)
        # Strip a copied `ANSWER:` prefix (SYNTHESIS_PROMPT forbids it, but the
        # ReAct context this call inherits demonstrates it 7 times, so the
        # instruction loses often enough to reach the user). Must match what the
        # streaming sink emitted, or the persisted answer and the live stream
        # disagree.
        answer = strip_answer_prefix(visible).strip()
        # resp.reasoning carries the trace when the router returns it separately
        # (thinking ON); fall back to any inline <think> block split from content.
        return answer, resp.usage, (resp.reasoning or thinking).strip()

    def _guard_refusal(
        self, answer: str, ctx: ContextWindow, preset, traces: list[StepTrace]
    ) -> str:
        """Last line of defence against the failure this whole plan targets: an
        answer that refuses while the facts needed to answer are sitting in the
        conversation (docs/answer-quality-plan.md §1). Fires only when BOTH hold —
        the answer looks like a refusal, and at least one source was actually
        retrieved — then spends one synthesis call that restates the fact-fusion
        rule as an instruction rather than a permission.

        If the retry ALSO refuses we keep it: at that point the refusal is
        probably honest, and shipping a second guess would be worse. Deliberately
        non-streaming (see LoopConfig.refusal_retry)."""
        if not self._cfg.refusal_retry:
            return answer
        if not _is_refusal(answer, max_chars=self._cfg.refusal_max_chars):
            return answer
        if not any(t.sources for t in traces):
            return answer  # nothing was retrieved — the refusal is honest
        retry, _, _ = self._synthesize(ctx, preset, nudge=True)
        if not retry or _is_refusal(retry, max_chars=self._cfg.refusal_max_chars):
            return answer
        return retry

    def _run_tool(
        self,
        action: AgentAction,
        task: str,
        issued_queries: list[set[str]],
    ) -> str | ToolResult:
        tc = action.tool_call
        assert tc is not None
        tool = self._tools.get(tc.tool)
        if tool is None:
            return "Tool unavailable. Answer from your own knowledge with ANSWER:."
        query_tokens = tokenize(tc.query)
        if len(issued_queries) >= self._cfg.max_searches or any(
            jaccard(query_tokens, prev) >= self._cfg.duplicate_query_threshold
            for prev in issued_queries
        ):
            return DUPLICATE_QUERY_OBSERVATION
        issued_queries.append(query_tokens)
        return tool(tc, task)
