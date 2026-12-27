import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from google.genai import types

from app.core.config import Settings
from app.models.circuit import (
    CircuitConnection,
    CircuitModel,
    ClaimTag,
    ComponentSpec,
)
from app.models.knowledge import KnowledgeSourceType
from app.models.session import DiagnosticSession
from app.services.agent_tools import AgentToolError, AgentToolkit
from app.services.ai_usage import AIUsageStoreUnavailableError, AIUsageTracker
from app.services.circuit_agent import (
    MAX_MODEL_ROUND_TRIPS,
    MAX_TOOL_CALLS_PER_QUESTION,
    CircuitDiagnosisAgent,
)
from app.services.knowledge_store import SqliteKnowledgeStore
from app.services.rag_service import EmbeddingUnavailableError, RAGService
from app.services.rate_limit import InMemoryRateLimiter, RateLimitExceededError
from app.services.session_store import InMemorySessionStore, SessionNotFoundError


def _topic_embed(text: str, _model: str = "gemini-embedding-001", dims: int = 8) -> list[float]:
    lower = text.lower()
    vec = [0.05] * dims
    if "pin 4" in lower or "reset" in lower:
        vec[0] += 1.0
    if "frequency" in lower or "0.693" in lower or "1.44" in lower:
        vec[1] += 2.0
    norm = math.sqrt(sum(x * x for x in vec))
    return [x / norm for x in vec]


def _make_ne555_session(
    *,
    session_id: str = "sess_agent_0001",
    owner_id: str = "guest_owner_1",
    vcc_volts: float | None = 5.0,
) -> DiagnosticSession:
    circuit = CircuitModel(
        topology="NE555 astable",
        variant="NE555",
        vcc_volts=vcc_volts,
        vcc_tolerance_pct=5.0 if vcc_volts is not None else None,
        components=[
            ComponentSpec(name="NE555", kind="timer IC", confidence=1.0, tag=ClaimTag.STUDENT_ENTERED),
            ComponentSpec(name="R1", kind="resistor", value=10.0, unit="kOhm", tolerance_pct=5.0, confidence=1.0, tag=ClaimTag.STUDENT_ENTERED),
            ComponentSpec(name="R2", kind="resistor", value=47.0, unit="kOhm", tolerance_pct=5.0, confidence=1.0, tag=ClaimTag.STUDENT_ENTERED),
            ComponentSpec(name="C1", kind="capacitor", value=10.0, unit="uF", tolerance_pct=10.0, confidence=1.0, tag=ClaimTag.STUDENT_ENTERED),
            ComponentSpec(name="C2", kind="capacitor", value=10.0, unit="nF", tolerance_pct=10.0, confidence=1.0, tag=ClaimTag.STUDENT_ENTERED),
        ],
        connections=[
            CircuitConnection(from_node="NE555.pin_8", to_node="VCC", tag=ClaimTag.STUDENT_ENTERED),
            CircuitConnection(from_node="NE555.pin_4", to_node="VCC", tag=ClaimTag.STUDENT_ENTERED),
            CircuitConnection(from_node="NE555.pin_1", to_node="GND", tag=ClaimTag.STUDENT_ENTERED),
            CircuitConnection(from_node="R1.terminal_1", to_node="VCC", tag=ClaimTag.STUDENT_ENTERED),
            CircuitConnection(from_node="R1.terminal_2", to_node="NE555.pin_7", tag=ClaimTag.STUDENT_ENTERED),
            CircuitConnection(from_node="R2.terminal_1", to_node="NE555.pin_7", tag=ClaimTag.STUDENT_ENTERED),
            CircuitConnection(from_node="R2.terminal_2", to_node="NE555.pin_2", tag=ClaimTag.STUDENT_ENTERED),
            CircuitConnection(from_node="NE555.pin_2", to_node="NE555.pin_6", tag=ClaimTag.STUDENT_ENTERED),
            CircuitConnection(from_node="C1.pos", to_node="NE555.pin_6", tag=ClaimTag.STUDENT_ENTERED),
            CircuitConnection(from_node="C1.neg", to_node="GND", tag=ClaimTag.STUDENT_ENTERED),
            CircuitConnection(from_node="NE555.pin_5", to_node="C2.terminal_1", tag=ClaimTag.STUDENT_ENTERED),
            CircuitConnection(from_node="C2.terminal_2", to_node="GND", tag=ClaimTag.STUDENT_ENTERED),
        ],
        missing_info=["Supply voltage is missing"] if vcc_volts is None else [],
        confirmed_by_student=True,
    )
    return DiagnosticSession(
        session_id=session_id,
        owner_id=owner_id,
        problem_description="NE555 LED not blinking",
        detected_circuit=circuit,
        confirmed_circuit=circuit,
    )


class _ScriptedModels:
    def __init__(self, handler):
        self._handler = handler
        self.calls: list[dict] = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        return self._handler(len(self.calls), kwargs)


class _FakeGenAIClient:
    def __init__(self, handler):
        self.models = _ScriptedModels(handler)


class TestAgentPhase2(unittest.TestCase):
    def _build_rag(self, tmpdir: str, *, usage_tracker=None) -> RAGService:
        db_path = str(Path(tmpdir) / "rag.db")
        cfg = Settings(
            gemini_api_key=None,
            gemini_embedding_dimensions=8,
            rag_knowledge_db_path=db_path,
        )
        store = SqliteKnowledgeStore(db_path=db_path, expected_dimensions=8)
        ingest_rag = RAGService(settings=cfg, store=store, embed_fn=_topic_embed)
        ingest_rag.ingest_ne555_reference_pack()
        return RAGService(
            settings=cfg,
            store=store,
            usage_tracker=usage_tracker,
            embed_fn=_topic_embed,
        )

    def test_all_five_tools_reuse_existing_functions_and_rag(self):
        with tempfile.TemporaryDirectory() as tmp:
            rag = self._build_rag(tmp)
            store = InMemorySessionStore()
            sess = store.create(_make_ne555_session())
            toolkit = AgentToolkit(session_store=store, rag_service=rag)

            # 1. search_component_knowledge
            rag_out, rag_cits = toolkit.execute_tool(
                "search_component_knowledge",
                {"query": "NE555 pin 4 reset", "component_family": "NE555", "top_k": 2},
                session_id=sess.session_id,
                owner_id="guest_owner_1",
            )
            self.assertTrue(rag_out["available"])
            self.assertGreaterEqual(len(rag_out["chunks"]), 1)
            self.assertEqual(rag_cits[0].source_type, KnowledgeSourceType.STRUCTURED_REFERENCE)
            self.assertIsNone(rag_cits[0].page_number)

            # 2. analyze_circuit
            ac_out, ac_cits = toolkit.execute_tool(
                "analyze_circuit",
                {"session_id": sess.session_id},
                session_id=sess.session_id,
                owner_id="guest_owner_1",
            )
            self.assertEqual(ac_out["variant"], "NE555")
            self.assertEqual(ac_out["vcc_volts"], 5.0)
            self.assertEqual(ac_cits, [])

            # 3. calculate_555_timing
            t_out, t_cits = toolkit.execute_tool(
                "calculate_555_timing",
                {"r1_ohm": 10000.0, "r2_ohm": 47000.0, "c1_farad": 10e-6, "r1_tol_pct": 5.0, "r2_tol_pct": 5.0, "c1_tol_pct": 10.0},
                session_id=sess.session_id,
                owner_id="guest_owner_1",
            )
            self.assertAlmostEqual(t_out["frequency_hz"], 1.3872, places=3)
            self.assertEqual(len(t_cits), 1)

            # 4. check_pin_connections
            p_out, p_cits = toolkit.execute_tool(
                "check_pin_connections",
                {"session_id": sess.session_id},
                session_id=sess.session_id,
                owner_id="guest_owner_1",
            )
            self.assertTrue(p_out["is_valid_ne555_astable"])
            self.assertEqual(p_out["expected_dc_pin_voltages"]["4"]["expected_v"], 5.0)
            self.assertEqual(len(p_cits), 1)

            # 5. compare_student_observation
            cmp_out, cmp_cits = toolkit.execute_tool(
                "compare_student_observation",
                {
                    "expected_value": 5.0,
                    "expected_unit": "V",
                    "measured_value": 4.95,
                    "measured_unit": "V",
                    "tolerance_pct": 5.0,
                    "tolerance_justification": "Supply tolerance",
                },
                session_id=sess.session_id,
                owner_id="guest_owner_1",
            )
            self.assertEqual(cmp_out["verdict"], "MATCH")
            self.assertEqual(cmp_cits, [])

    def test_malformed_args_unknown_tools_and_cross_session_denial(self):
        with tempfile.TemporaryDirectory() as tmp:
            rag = self._build_rag(tmp)
            store = InMemorySessionStore()
            s1 = store.create(_make_ne555_session(session_id="sess_owner_a", owner_id="guest_a"))
            s2 = store.create(_make_ne555_session(session_id="sess_owner_b", owner_id="guest_b"))
            toolkit = AgentToolkit(session_store=store, rag_service=rag)

            with self.assertRaises(AgentToolError):
                toolkit.execute_tool("run_sql", {"query": "SELECT *"}, session_id=s1.session_id, owner_id="guest_a")

            with self.assertRaises(AgentToolError):
                toolkit.execute_tool(
                    "calculate_555_timing",
                    {"r1_ohm": -10, "r2_ohm": 1000, "c1_farad": 1e-6},
                    session_id=s1.session_id,
                    owner_id="guest_a",
                )

            with self.assertRaises(AgentToolError):
                toolkit.execute_tool(
                    "search_component_knowledge",
                    {"query": "pin 4", "unexpected_field": "bad"},
                    session_id=s1.session_id,
                    owner_id="guest_a",
                )

            # LLM trying to access guest_b's session from guest_a's turn is denied
            with self.assertRaises(SessionNotFoundError):
                toolkit.execute_tool(
                    "analyze_circuit",
                    {"session_id": s2.session_id},
                    session_id=s1.session_id,
                    owner_id="guest_a",
                )

            # Guest B trying to invoke agent on Guest A's session is denied before any AI call
            agent = CircuitDiagnosisAgent(
                settings=Settings(gemini_api_key="test-key", rate_limit_enabled=False),
                session_store=store,
                rag_service=rag,
                client_factory=lambda k, t: self.fail("Gemini must not be called for unauthorized session"),
            )
            with self.assertRaises(SessionNotFoundError):
                agent.answer_question(
                    session_id=s1.session_id,
                    question="What is Pin 4 voltage?",
                    owner_id="guest_b",
                )

    def test_agent_enforces_tool_call_limit_round_trip_limit_and_citation_integrity(self):
        with tempfile.TemporaryDirectory() as tmp:
            tracker = AIUsageTracker(max_daily_requests=10, max_user_daily_requests=10)
            rag = self._build_rag(tmp, usage_tracker=tracker)
            store = InMemorySessionStore()
            sess = store.create(_make_ne555_session())
            limiter = InMemoryRateLimiter(enabled=True, window_seconds=60, max_requests=10)

            def _script(call_idx: int, kwargs: dict):
                if call_idx == 1:
                    # Attempt 6 tool calls (should be capped at MAX_TOOL_CALLS_PER_QUESTION = 4)
                    calls = [
                        SimpleNamespace(name="analyze_circuit", args={"session_id": sess.session_id}),
                        SimpleNamespace(name="check_pin_connections", args={"session_id": sess.session_id}),
                        SimpleNamespace(name="calculate_555_timing", args={"r1_ohm": 10000, "r2_ohm": 47000, "c1_farad": 10e-6}),
                        SimpleNamespace(name="search_component_knowledge", args={"query": "NE555 pin 4 reset", "component_family": "NE555"}),
                        SimpleNamespace(name="compare_student_observation", args={"expected_value": 5.0, "expected_unit": "V", "measured_value": 5.0, "measured_unit": "V", "tolerance_pct": 5.0}),
                        SimpleNamespace(name="analyze_circuit", args={"session_id": sess.session_id}),
                    ]
                    return SimpleNamespace(
                        function_calls=calls,
                        candidates=[SimpleNamespace(content=types.Content(role="model", parts=[types.Part.from_text(text="calling tools")]))],
                        text="",
                    )
                # Round trip 2 must disable tools (mode == NONE)
                cfg = kwargs["config"]
                self.assertEqual(str(cfg.tool_config.function_calling_config.mode).upper().split(".")[-1], "NONE")
                return SimpleNamespace(
                    function_calls=[],
                    text="Pin 4 should be at 5.0 V and frequency is 1.3872 Hz (see page 12). See p. 99 for details.",
                )

            fake_client = _FakeGenAIClient(_script)
            agent = CircuitDiagnosisAgent(
                settings=Settings(gemini_api_key="test-key", gemini_model_id="gemini-3.5-flash-lite"),
                session_store=store,
                rag_service=rag,
                usage_tracker=tracker,
                rate_limiter=limiter,
                client_factory=lambda k, t: fake_client,
            )

            res = agent.answer_question(
                session_id=sess.session_id,
                question="Why is Pin 4 checked and what is the expected frequency?",
                owner_id="guest_owner_1",
            )
            self.assertEqual(res.round_trips, MAX_MODEL_ROUND_TRIPS)
            self.assertEqual(len(res.tool_calls), MAX_TOOL_CALLS_PER_QUESTION)
            self.assertFalse(res.fallback_used)
            # Ungrounded PDF page reference p. 99 must be scrubbed, while documented page 12 stays
            self.assertNotIn("p. 99", res.answer)
            self.assertIn("page 12", res.answer)
            self.assertIn("unverified page reference omitted", res.answer)
            self.assertGreaterEqual(len(res.citations), 2)
            for cit in res.citations:
                self.assertEqual(cit.source_type, KnowledgeSourceType.STRUCTURED_REFERENCE)
                self.assertIsNone(cit.page_number)
            # 2 generate_content calls + 1 uncached search_component_knowledge embedding call
            self.assertEqual(tracker.daily_count, 3)

    def test_clarification_when_circuit_info_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tracker = AIUsageTracker(max_daily_requests=10, max_user_daily_requests=10)
            rag = self._build_rag(tmp, usage_tracker=tracker)
            store = InMemorySessionStore()
            sess = store.create(_make_ne555_session(vcc_volts=None))

            def _script(call_idx: int, _kwargs: dict):
                return SimpleNamespace(
                    function_calls=[],
                    text="What supply voltage (VCC) are you using for your NE555 circuit?",
                )

            agent = CircuitDiagnosisAgent(
                settings=Settings(gemini_api_key="test-key"),
                session_store=store,
                rag_service=rag,
                usage_tracker=tracker,
                client_factory=lambda k, t: _FakeGenAIClient(_script),
            )
            res = agent.answer_question(
                session_id=sess.session_id,
                question="What voltage should Pin 4 be?",
                owner_id="guest_owner_1",
            )
            self.assertTrue(res.needs_clarification)
            self.assertIn("VCC", res.answer)

    def test_quota_and_gemini_failures_use_graceful_deterministic_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = InMemorySessionStore()
            sess = store.create(_make_ne555_session())

            # 1. Quota exhausted -> deterministic fallback
            exhausted_tracker = AIUsageTracker(max_daily_requests=1, max_user_daily_requests=1)
            exhausted_tracker.reserve_daily_slot("guest_owner_1")
            rag_quota = self._build_rag(tmp, usage_tracker=exhausted_tracker)

            agent_quota = CircuitDiagnosisAgent(
                settings=Settings(gemini_api_key="test-key"),
                session_store=store,
                rag_service=rag_quota,
                usage_tracker=exhausted_tracker,
                client_factory=lambda k, t: _FakeGenAIClient(lambda idx, kw: None),
            )
            res_q = agent_quota.answer_question(
                session_id=sess.session_id,
                question="Are my connections valid?",
                owner_id="guest_owner_1",
            )
            self.assertTrue(res_q.fallback_used)
            self.assertIsNotNone(res_q.unavailable_reason)
            self.assertIn("valid", res_q.answer.lower())
            self.assertGreaterEqual(len(res_q.citations), 1)

            # 2. Gemini 503 / Timeout -> deterministic fallback
            class _Err503(Exception):
                status_code = 503

            def _raise_503(_idx, _kw):
                raise _Err503("Service unavailable")

            tracker_503 = AIUsageTracker(max_daily_requests=10, max_user_daily_requests=10)
            rag_503 = self._build_rag(tmp, usage_tracker=tracker_503)
            agent_503 = CircuitDiagnosisAgent(
                settings=Settings(gemini_api_key="test-key", max_ai_retries=0),
                session_store=store,
                rag_service=rag_503,
                usage_tracker=tracker_503,
                client_factory=lambda k, t: _FakeGenAIClient(_raise_503),
            )
            res_503 = agent_503.answer_question(
                session_id=sess.session_id,
                question="Are my connections valid?",
                owner_id="guest_owner_1",
            )
            self.assertTrue(res_503.fallback_used)
            self.assertIn("503", res_503.unavailable_reason or "")
            self.assertIn("valid", res_503.answer.lower())

    def test_rate_limit_rejection_propagates_and_untracked_rag_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            tracker = AIUsageTracker(max_daily_requests=10, max_user_daily_requests=10)
            untracked_rag = self._build_rag(tmp, usage_tracker=None)
            store = InMemorySessionStore()
            sess = store.create(_make_ne555_session())

            # Untracked RAGService cannot be paired with a quota-enforcing agent
            with self.assertRaises(AIUsageStoreUnavailableError):
                CircuitDiagnosisAgent(
                    settings=Settings(gemini_api_key="test-key"),
                    session_store=store,
                    rag_service=untracked_rag,
                    usage_tracker=tracker,
                )

            # RateLimitExceededError must propagate directly (not convert to fallback)
            tracked_rag = self._build_rag(tmp, usage_tracker=tracker)
            limiter = InMemoryRateLimiter(enabled=True, window_seconds=60, max_requests=1)
            limiter.check_and_consume(user_id="guest_owner_1", action="agent_ask")

            agent = CircuitDiagnosisAgent(
                settings=Settings(gemini_api_key="test-key"),
                session_store=store,
                rag_service=tracked_rag,
                usage_tracker=tracker,
                rate_limiter=limiter,
                client_factory=lambda k, t: self.fail("Gemini must not be called when rate-limited"),
            )
            with self.assertRaises(RateLimitExceededError):
                agent.answer_question(
                    session_id=sess.session_id,
                    question="What is Pin 4?",
                    owner_id="guest_owner_1",
                )

    def test_embedding_failure_during_tool_call_is_safe_and_cites_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            tracker = AIUsageTracker(max_daily_requests=10, max_user_daily_requests=10)
            db_path = str(Path(tmp) / "fail_rag.db")
            cfg = Settings(
                gemini_api_key=None,
                gemini_embedding_dimensions=8,
                rag_knowledge_db_path=db_path,
            )
            k_store = SqliteKnowledgeStore(db_path=db_path, expected_dimensions=8)
            from app.models.knowledge import DocumentMetadata, KnowledgeChunk, KnowledgeSourceType
            k_store.upsert_chunks([
                KnowledgeChunk(
                    chunk_id="seed_1",
                    doc_id="ne555_seed",
                    content="NE555 pin 4 reset",
                    source_type=KnowledgeSourceType.STRUCTURED_REFERENCE,
                    section="Pin 4",
                    chunk_index=0,
                    metadata=DocumentMetadata(
                        doc_id="ne555_seed",
                        title="NE555",
                        component_family="NE555",
                        source_type=KnowledgeSourceType.STRUCTURED_REFERENCE,
                    ),
                    embedding=[0.1] * 8,
                )
            ])
            rag = RAGService(
                settings=cfg,
                store=k_store,
                usage_tracker=tracker,
                embed_fn=lambda text, m, d: (_ for _ in ()).throw(RuntimeError("Embedder down")),
            )
            store = InMemorySessionStore()
            sess = store.create(_make_ne555_session())

            def _script(call_idx: int, kwargs: dict):
                if call_idx == 1:
                    return SimpleNamespace(
                        function_calls=[
                            SimpleNamespace(
                                name="search_component_knowledge",
                                args={"query": "NE555 pin 4", "component_family": "NE555"},
                            )
                        ],
                        candidates=[SimpleNamespace(content=types.Content(role="model", parts=[types.Part.from_text(text="search")]))],
                        text="",
                    )
                return SimpleNamespace(
                    function_calls=[],
                    text="Datasheet search was unavailable (see p. 5 for details).",
                )

            agent = CircuitDiagnosisAgent(
                settings=Settings(gemini_api_key="test-key"),
                session_store=store,
                rag_service=rag,
                usage_tracker=tracker,
                client_factory=lambda k, t: _FakeGenAIClient(_script),
            )
            res = agent.answer_question(
                session_id=sess.session_id,
                question="Tell me about Pin 4.",
                owner_id="guest_owner_1",
            )
            self.assertEqual(len(res.tool_calls), 1)
            self.assertFalse(res.tool_calls[0].succeeded)
            self.assertEqual(res.citations, [])
            self.assertNotIn("p. 5", res.answer)
