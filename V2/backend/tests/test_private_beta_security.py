import base64
import concurrent.futures
import io
import json
import threading
import time
import unittest
from datetime import datetime, timezone

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from fastapi.testclient import TestClient
from PIL import Image

from app.core.config import Settings
from app.main import create_app
from app.models.circuit import CircuitModel, ClaimTag, ComponentSpec
from app.models.hypothesis import Hypothesis, HypothesisStatus
from app.models.perception import CircuitPerceptionResponse, TopologyAssessment
from app.models.session import DiagnosticSession, TestStep
from app.services.ai_usage import AIQuotaExceededError, AIUsageTracker, FirestoreDailyUsageTracker
from app.services.gemini_service import CircuitPerceptionResult
from app.services.iap_auth import (
    DEFAULT_IAP_CERTS_URL,
    IAP_ISSUER,
    IAPAuthenticator,
    IAPConfigurationError,
    IAPUnauthorizedError,
    _default_certs_fetcher,
)
from app.services.image_service import ImageValidationError, preprocess_circuit_image
from app.services.rate_limit import (
    FirestoreRateLimiter,
    InMemoryRateLimiter,
    RateLimitExceededError,
    RateLimitStoreUnavailableError,
)
from app.services.session_store import InMemorySessionStore


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _generate_ec_keypair():
    priv = ec.generate_private_key(ec.SECP256R1())
    pub_pem = priv.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    return priv, pub_pem


def _sign_es256_jwt(
    priv_key,
    *,
    kid: str,
    alg: str = "ES256",
    iss: str = IAP_ISSUER,
    aud: str = "/projects/12345/locations/us-central1/services/circuit-doc",
    sub: str = "accounts.google.com:user-1",
    exp_offset: int = 300,
    iat_offset: int = -10,
) -> str:
    now = int(time.time())
    header = {"alg": alg, "typ": "JWT", "kid": kid}
    payload = {
        "iss": iss,
        "aud": aud,
        "sub": sub,
        "iat": now + iat_offset,
        "exp": now + exp_offset,
    }
    h_b64 = _b64url(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_b64 = _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")

    der_sig = priv_key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der_sig)
    raw_sig = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    return f"{h_b64}.{p_b64}.{_b64url(raw_sig)}"


def _png_bytes(width: int = 32, height: int = 32) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=(15, 80, 40)).save(buf, format="PNG")
    return buf.getvalue()


class _FakeSnap:
    def __init__(self, data):
        self._data = data
        self.exists = data is not None

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class _FakeDocRef:
    def __init__(self, db: dict, path: str):
        self._db = db
        self._path = path

    def get(self, transaction=None):
        return _FakeSnap(self._db.get(self._path))


class _FakeCollection:
    def __init__(self, db: dict, name: str):
        self._db = db
        self._name = name

    def document(self, doc_id: str):
        return _FakeDocRef(self._db, f"{self._name}/{doc_id}")


class _FakeTx:
    def __init__(self, db: dict, lock: threading.Lock):
        self._db = db
        self._lock = lock
        self._writes: list[tuple[str, dict]] = []

    def set(self, doc_ref: _FakeDocRef, data: dict):
        self._writes.append((doc_ref._path, dict(data)))

    def commit(self):
        for path, data in self._writes:
            self._db[path] = data


class _FakeFirestoreClient:
    def __init__(self):
        self._db: dict[str, dict] = {}
        self._lock = threading.Lock()

    def collection(self, name: str):
        return _FakeCollection(self._db, name)

    def transaction(self):
        return _FakeTx(self._db, self._lock)


class _StubPerc:
    def perceive_circuit(self, raw_image_bytes: bytes, problem_description: str):
        model = CircuitModel(
            topology="NE555 astable",
            variant="NE555",
            vcc_volts=9.0,
            components=[ComponentSpec(name="U1", kind="IC", confidence=0.9, tag=ClaimTag.OBSERVED)],
            missing_info=[],
            confirmed_by_student=False,
        )
        perc = CircuitPerceptionResponse(
            topology=TopologyAssessment(
                proposed_type="NE555 astable", confidence=0.9, supporting_evidence="555"
            ),
            overall_confidence=0.9,
            overall_confidence_explanation="Clear",
        )
        return CircuitPerceptionResult(perception=perc, circuit_model=model, model_id="mock")


class _StubDiag:
    def generate_initial_diagnosis(self, *, problem_description: str, confirmed_circuit: CircuitModel):
        hyps = [
            Hypothesis(
                id="H1",
                title="Pin 4 low",
                evidence_summary="LED off",
                tag=ClaimTag.ASSUMED,
                status=HypothesisStatus.OPEN,
                rationale="Pin 4 reset",
            )
        ]
        t1 = TestStep(
            test_id="T1",
            objective="Check Pin 4",
            instrument="Multimeter",
            test_point="Pin 4 to GND",
            procedure=["Probe Pin 4"],
            expected_result_text="9.0 V",
            expected_numeric=9.0,
            expected_unit="V",
            tolerance_pct=5.0,
            tolerance_justification="5% supply",
            safety="Polarity",
            investigates_hypothesis_ids=["H1"],
        )
        return hyps, t1, "Start T1"

    def generate_followup_diagnosis(self, **kwargs):
        return [], None, "Done"


class TestPrivateBetaSecurity(unittest.TestCase):
    AUD = "/projects/12345/locations/us-central1/services/circuit-doc"

    def _beta_settings(self, **overrides) -> Settings:
        base = dict(
            gemini_api_key="test-key",
            session_store="firestore",
            iap_auth_required=True,
            iap_jwt_audience=self.AUD,
            max_daily_ai_requests=30,
            max_user_daily_ai_requests=10,
            rate_limit_enabled=True,
            rate_limit_window_seconds=60,
            rate_limit_max_requests=10,
        )
        base.update(overrides)
        return Settings(**base)

    def _make_beta_app(self, cfg: Settings, *, store=None, auth=None, rate_limiter=None):
        resolved_store = store or InMemorySessionStore()
        resolved_limiter = rate_limiter or InMemoryRateLimiter(
            enabled=cfg.rate_limit_enabled,
            window_seconds=cfg.rate_limit_window_seconds,
            max_requests=cfg.rate_limit_max_requests,
        )
        resolved_usage = AIUsageTracker(
            max_daily_requests=cfg.max_daily_ai_requests,
            max_user_daily_requests=cfg.max_user_daily_ai_requests,
        )
        return create_app(
            settings=cfg,
            store=resolved_store,
            gemini_service=_StubPerc(),
            diagnostic_service=_StubDiag(),
            iap_authenticator=auth,
            rate_limiter=resolved_limiter,
            usage_tracker=resolved_usage,
        )

    def test_iap_jwt_validation_and_key_rotation(self):
        priv1, pub1 = _generate_ec_keypair()
        priv2, pub2 = _generate_ec_keypair()
        fetch_calls = {"count": 0}

        def fetcher(_url: str):
            fetch_calls["count"] += 1
            if fetch_calls["count"] == 1:
                return {"kid-1": pub1}, 3600
            return {"kid-1": pub1, "kid-2": pub2}, 3600

        cfg = self._beta_settings()
        auth = IAPAuthenticator(cfg, certs_fetcher=fetcher)

        # 1. Valid JWT
        valid_tok = _sign_es256_jwt(priv1, kid="kid-1", aud=self.AUD, sub="user-alpha")
        user = auth.authenticate_headers({"X-Goog-IAP-JWT-Assertion": valid_tok})
        self.assertIsNotNone(user)
        self.assertEqual(user.sub, "user-alpha")
        self.assertEqual(fetch_calls["count"], 1)

        # 2. Key rotation: kid-2 triggers one refresh and succeeds
        rotated_tok = _sign_es256_jwt(priv2, kid="kid-2", aud=self.AUD, sub="user-beta")
        user2 = auth.authenticate_headers({"X-Goog-IAP-JWT-Assertion": rotated_tok})
        self.assertEqual(user2.sub, "user-beta")
        self.assertEqual(fetch_calls["count"], 2)

        # 3. Missing JWT & unsigned headers ignored
        store = InMemorySessionStore()
        app = self._make_beta_app(cfg, store=store, auth=auth)
        client = TestClient(app)

        r_missing = client.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "LED off"},
            headers={
                "X-Goog-Authenticated-User-Email": "accounts.google.com:spoof@example.com",
                "X-Goog-Authenticated-User-Id": "accounts.google.com:spoof-id",
            },
        )
        self.assertEqual(r_missing.status_code, 401)

        # /health remains accessible for Cloud Run probes
        self.assertEqual(client.get("/health").status_code, 200)

        # 4. Invalid signature
        other_priv, _ = _generate_ec_keypair()
        bad_sig = _sign_es256_jwt(other_priv, kid="kid-1", aud=self.AUD)
        self.assertEqual(
            client.get("/api/sessions/sess_x", headers={"X-Goog-IAP-JWT-Assertion": bad_sig}).status_code,
            401,
        )

        # 5. Invalid audience
        bad_aud = _sign_es256_jwt(priv1, kid="kid-1", aud="/projects/other/services/x")
        self.assertEqual(
            client.get("/api/sessions/sess_x", headers={"X-Goog-IAP-JWT-Assertion": bad_aud}).status_code,
            401,
        )

        # 6. Invalid issuer
        bad_iss = _sign_es256_jwt(priv1, kid="kid-1", aud=self.AUD, iss="https://evil.example.com")
        self.assertEqual(
            client.get("/api/sessions/sess_x", headers={"X-Goog-IAP-JWT-Assertion": bad_iss}).status_code,
            401,
        )

        # 7. Expired token
        expired = _sign_es256_jwt(priv1, kid="kid-1", aud=self.AUD, exp_offset=-120, iat_offset=-300)
        self.assertEqual(
            client.get("/api/sessions/sess_x", headers={"X-Goog-IAP-JWT-Assertion": expired}).status_code,
            401,
        )

    def test_missing_production_auth_config_fails_closed(self):
        cfg = self._beta_settings(iap_auth_required=True, iap_jwt_audience=None)
        app = self._make_beta_app(cfg)
        client = TestClient(app)
        res = client.get("/api/sessions/sess_any", headers={"X-Goog-IAP-JWT-Assertion": "abc"})
        self.assertEqual(res.status_code, 503)

    def test_session_ownership_and_cross_user_denial(self):
        priv, pub = _generate_ec_keypair()
        cfg = self._beta_settings()
        auth = IAPAuthenticator(cfg, certs_fetcher=lambda _u: ({"k1": pub}, 3600))
        store = InMemorySessionStore()
        app = self._make_beta_app(cfg, store=store, auth=auth)
        client = TestClient(app)

        tok_a = _sign_es256_jwt(priv, kid="k1", aud=self.AUD, sub="user-A")
        tok_b = _sign_es256_jwt(priv, kid="k1", aud=self.AUD, sub="user-B")

        r_create = client.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "LED off"},
            headers={"X-Goog-IAP-JWT-Assertion": tok_a},
        )
        self.assertEqual(r_create.status_code, 201)
        sid = r_create.json()["session_id"]
        self.assertEqual(store.get(sid).owner_id, "user-A")

        # User B cannot GET, confirm, retry-perception, observe, or view report
        self.assertEqual(
            client.get(f"/api/sessions/{sid}", headers={"X-Goog-IAP-JWT-Assertion": tok_b}).status_code,
            404,
        )
        self.assertEqual(
            client.get(f"/api/sessions/{sid}/report", headers={"X-Goog-IAP-JWT-Assertion": tok_b}).status_code,
            404,
        )
        self.assertEqual(
            client.post(
                f"/api/sessions/{sid}/retry-perception",
                files={"image": ("c.png", _png_bytes(), "image/png")},
                headers={"X-Goog-IAP-JWT-Assertion": tok_b},
            ).status_code,
            404,
        )
        self.assertEqual(
            client.post(
                f"/api/sessions/{sid}/confirm",
                json={"circuit_model": r_create.json()["circuit_model"]},
                headers={"X-Goog-IAP-JWT-Assertion": tok_b},
            ).status_code,
            404,
        )
        self.assertEqual(
            client.post(
                f"/api/sessions/{sid}/observations",
                json={"test_id": "T1", "measured_value": 9.0, "unit": "V", "notes": ""},
                headers={"X-Goog-IAP-JWT-Assertion": tok_b},
            ).status_code,
            404,
        )

        # Legacy session without owner fails closed when IAP_AUTH_REQUIRED=true
        legacy = DiagnosticSession(
            session_id="sess_legacy_unowned_1",
            owner_id=None,
            problem_description="Legacy",
            detected_circuit=r_create.json()["circuit_model"],
        )
        store.create(legacy)
        self.assertEqual(
            client.get(
                "/api/sessions/sess_legacy_unowned_1",
                headers={"X-Goog-IAP-JWT-Assertion": tok_a},
            ).status_code,
            404,
        )

    def test_concurrent_per_user_and_global_firestore_quota_reservations(self):
        fake_client = _FakeFirestoreClient()
        fixed_now = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)

        # Patch google.cloud.firestore.transactional to lock on fake_client._lock
        from google.cloud import firestore

        orig_tx = firestore.transactional

        def _fake_transactional(fn):
            def wrapper(tx):
                with fake_client._lock:
                    res = fn(tx)
                    tx.commit()
                    return res
            return wrapper

        firestore.transactional = _fake_transactional
        try:
            tracker = FirestoreDailyUsageTracker(
                collection_name="ai_usage_daily",
                max_daily_requests=15,
                max_user_daily_requests=10,
                client=fake_client,
                now_fn=lambda: fixed_now,
            )

            # 15 concurrent attempts from user-A: exactly 10 succeed, 5 fail with AIQuotaExceededError
            def _reserve(uid: str) -> bool:
                try:
                    tracker.reserve_daily_slot(user_id=uid)
                    return True
                except AIQuotaExceededError:
                    return False

            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                results_a = list(pool.map(_reserve, ["user-A"] * 15))
            self.assertEqual(sum(results_a), 10)

            # Global count is 10/15, so user-B can reserve up to 5 more before hitting global 15 cap
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                results_b = list(pool.map(_reserve, ["user-B"] * 8))
            self.assertEqual(sum(results_b), 5)
        finally:
            firestore.transactional = orig_tx

    def test_per_user_rate_limit_exhaustion_and_firestore_fail_closed(self):
        priv, pub = _generate_ec_keypair()
        cfg = self._beta_settings(rate_limit_enabled=True, rate_limit_max_requests=2)
        auth = IAPAuthenticator(cfg, certs_fetcher=lambda _u: ({"k1": pub}, 3600))
        app = self._make_beta_app(cfg, auth=auth)
        client = TestClient(app)
        tok_a = _sign_es256_jwt(priv, kid="k1", aud=self.AUD, sub="user-A")
        tok_b = _sign_es256_jwt(priv, kid="k1", aud=self.AUD, sub="user-B")

        for _ in range(2):
            r = client.post(
                "/api/sessions",
                files={"image": ("c.png", _png_bytes(), "image/png")},
                data={"problem": "LED off"},
                headers={"X-Goog-IAP-JWT-Assertion": tok_a},
            )
            self.assertEqual(r.status_code, 201)

        # 3rd request from user-A within window -> 429
        r_limit = client.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "LED off"},
            headers={"X-Goog-IAP-JWT-Assertion": tok_a},
        )
        self.assertEqual(r_limit.status_code, 429)

        # Independent user-B is not blocked by user-A's rate limit
        r_b = client.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "LED off"},
            headers={"X-Goog-IAP-JWT-Assertion": tok_b},
        )
        self.assertEqual(r_b.status_code, 201)

        # Firestore rate limiter fails closed when Firestore raises
        class _BrokenClient:
            def collection(self, _name):
                raise RuntimeError("Firestore down")
            def transaction(self):
                raise RuntimeError("Firestore down")

        fs_limiter = FirestoreRateLimiter(client=_BrokenClient(), max_requests=5)
        with self.assertRaises(RateLimitStoreUnavailableError):
            fs_limiter.check_and_consume(user_id="user-A", action="create_session")

    def test_image_pixel_and_dimension_limits(self):
        oversized_png = _png_bytes(width=120, height=120)
        with self.assertRaises(ImageValidationError) as ctx:
            preprocess_circuit_image(
                oversized_png,
                max_bytes=10 * 1024 * 1024,
                max_pixels=10_000,
                max_dimension=200,
            )
        self.assertIn("exceed maximum allowed limit", str(ctx.exception))

        wide_png = _png_bytes(width=300, height=20)
        with self.assertRaises(ImageValidationError):
            preprocess_circuit_image(
                wide_png,
                max_bytes=10 * 1024 * 1024,
                max_pixels=100_000,
                max_dimension=250,
            )

        with self.assertRaises(ImageValidationError):
            preprocess_circuit_image(b"not-a-valid-image")

    def test_iap_jwt_lifetime_and_clock_skew_bounds(self):
        priv, pub = _generate_ec_keypair()
        cfg = self._beta_settings()
        auth = IAPAuthenticator(cfg, certs_fetcher=lambda _u: ({"k1": pub}, 3600))

        # Valid 600-second token
        tok_600 = _sign_es256_jwt(priv, kid="k1", aud=self.AUD, iat_offset=-10, exp_offset=590)
        self.assertEqual(auth.verify_jwt(tok_600).sub, "accounts.google.com:user-1")

        # Valid 660-second max lifetime token
        tok_660 = _sign_es256_jwt(priv, kid="k1", aud=self.AUD, iat_offset=-10, exp_offset=650)
        self.assertEqual(auth.verify_jwt(tok_660).sub, "accounts.google.com:user-1")

        # Exceeding 660s lifetime -> rejected
        tok_661 = _sign_es256_jwt(priv, kid="k1", aud=self.AUD, iat_offset=-10, exp_offset=651)
        with self.assertRaises(IAPUnauthorizedError):
            auth.verify_jwt(tok_661)

        # exp <= iat -> rejected
        tok_equal = _sign_es256_jwt(priv, kid="k1", aud=self.AUD, iat_offset=10, exp_offset=10)
        with self.assertRaises(IAPUnauthorizedError):
            auth.verify_jwt(tok_equal)

        # Future iat outside 30s skew -> rejected
        tok_future = _sign_es256_jwt(priv, kid="k1", aud=self.AUD, iat_offset=60, exp_offset=360)
        with self.assertRaises(IAPUnauthorizedError):
            auth.verify_jwt(tok_future)

        # Expired exp outside 30s skew -> rejected
        tok_expired = _sign_es256_jwt(priv, kid="k1", aud=self.AUD, iat_offset=-360, exp_offset=-60)
        with self.assertRaises(IAPUnauthorizedError):
            auth.verify_jwt(tok_expired)

    def test_iap_certs_fetcher_url_restrictions_and_error_handling(self):
        import httpx

        _, pub = _generate_ec_keypair()

        # Official HTTPS URL accepted
        ok_transport = httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json={"k1": pub},
                headers={"Cache-Control": "public, max-age=120"},
            )
        )
        certs, max_age = _default_certs_fetcher(DEFAULT_IAP_CERTS_URL, transport=ok_transport)
        self.assertEqual(certs, {"k1": pub})
        self.assertEqual(max_age, 120)

        # HTTP URL rejected
        with self.assertRaises(IAPConfigurationError):
            _default_certs_fetcher(
                "http://www.gstatic.com/iap/verify/public_key",
                transport=ok_transport,
            )

        # Untrusted hostname rejected
        with self.assertRaises(IAPConfigurationError):
            _default_certs_fetcher(
                "https://evil.example.com/iap/verify/public_key",
                transport=ok_transport,
            )

        # Redirect response rejected
        redir_transport = httpx.MockTransport(
            lambda req: httpx.Response(302, headers={"Location": "https://evil.example.com"})
        )
        with self.assertRaises(IAPConfigurationError):
            _default_certs_fetcher(DEFAULT_IAP_CERTS_URL, transport=redir_transport)

        # Timeout handled safely
        def _timeout(_req):
            raise httpx.ReadTimeout("timed out")

        with self.assertRaises(IAPConfigurationError):
            _default_certs_fetcher(DEFAULT_IAP_CERTS_URL, transport=httpx.MockTransport(_timeout))

        # Malformed response body handled safely without leaking response body
        bad_transport = httpx.MockTransport(
            lambda req: httpx.Response(200, content=b"SENSITIVE_RAW_BODY_TEXT")
        )
        with self.assertRaises(IAPConfigurationError) as ctx:
            _default_certs_fetcher(DEFAULT_IAP_CERTS_URL, transport=bad_transport)
        self.assertNotIn("SENSITIVE_RAW_BODY_TEXT", str(ctx.exception))

    def test_production_startup_configuration_invariants(self):
        # IAP_AUTH_REQUIRED=true + SESSION_STORE=memory -> fail even with injected store
        with self.assertRaises(ValueError):
            create_app(
                settings=self._beta_settings(session_store="memory"),
                store=InMemorySessionStore(),
                gemini_service=_StubPerc(),
                diagnostic_service=_StubDiag(),
            )

        # IAP_AUTH_REQUIRED=true + RATE_LIMIT_ENABLED=false -> fail even with injected limiter
        with self.assertRaises(ValueError):
            create_app(
                settings=self._beta_settings(rate_limit_enabled=False),
                store=InMemorySessionStore(),
                rate_limiter=InMemoryRateLimiter(enabled=False),
                gemini_service=_StubPerc(),
                diagnostic_service=_StubDiag(),
            )


if __name__ == "__main__":
    unittest.main()
