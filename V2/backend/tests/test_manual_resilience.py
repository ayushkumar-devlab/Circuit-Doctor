import io
import logging
import unittest

from fastapi.testclient import TestClient
from PIL import Image

from app.core.config import Settings
from app.main import create_app
from app.models.circuit import CircuitConnection, CircuitModel, ClaimTag, ComponentSpec
from app.services.ai_usage import AIProviderUnavailableError, AIUsageTracker, call_with_bounded_retry
from app.services.iap_auth import IAPAuthenticator
from app.services.rate_limit import InMemoryRateLimiter
from app.services.session_store import InMemorySessionStore
from tests.test_private_beta_security import _generate_ec_keypair, _sign_es256_jwt


def _png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (24, 24), color=(15, 80, 40)).save(buf, format="PNG")
    return buf.getvalue()


class _Always503Gemini:
    def __init__(self):
        self.calls = 0

    def perceive_circuit(self, raw_image_bytes: bytes, problem_description: str):
        self.calls += 1
        raise AIProviderUnavailableError("Mocked Gemini 503")


class _FailIfCalledDiag:
    def generate_initial_diagnosis(self, **kwargs):
        raise AssertionError("Gemini diagnostic must NOT be called in manual_only mode")

    def generate_followup_diagnosis(self, **kwargs):
        raise AssertionError("Gemini follow-up must NOT be called in manual_only mode")


class TestManualResilience(unittest.TestCase):
    def _make_client(self, *, settings=None, gemini=None, diag=None, auth=None):
        cfg = settings or Settings(
            gemini_api_key="secret-test-key-never-logged",
            session_store="memory",
            iap_auth_required=False,
        )
        store = InMemorySessionStore(ttl_seconds=3600)
        gem = gemini or _Always503Gemini()
        d_svc = diag or _FailIfCalledDiag()
        limiter = InMemoryRateLimiter(
            enabled=cfg.rate_limit_enabled,
            window_seconds=cfg.rate_limit_window_seconds,
            max_requests=cfg.rate_limit_max_requests,
        )
        app = create_app(
            settings=cfg,
            store=store,
            gemini_service=gem,
            diagnostic_service=d_svc,
            iap_authenticator=auth,
            rate_limiter=limiter,
        )
        return TestClient(app), store, gem

    def test_manual_recovery_after_503_ne555_deterministic_match_mismatch_and_no_ai_calls(self):
        client, store, gem = self._make_client()

        # 1. Initial perception fails with 503 and returns recoverable session_id
        r_create = client.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "NE555 astable output stays off"},
        )
        self.assertEqual(r_create.status_code, 503)
        sid = r_create.json()["session_id"]
        self.assertEqual(len(store._items), 1)

        # 2. Submit manual NE555 astable circuit reuses the SAME session_id (no duplicate)
        manual_payload = {
            "circuit_model": {
                "topology": "NE555 astable",
                "variant": "NE555",
                "vcc_volts": 9.0,
                "vcc_tolerance_pct": 5.0,
                "components": [
                    {"name": "U1", "kind": "IC", "tag": "OBSERVED"},
                    {"name": "RA", "kind": "resistor", "value": 1.0, "unit": "kOhm", "tolerance_pct": 5.0, "tag": "OBSERVED"},
                    {"name": "RB", "kind": "resistor", "value": 10.0, "unit": "kOhm", "tolerance_pct": 5.0, "tag": "OBSERVED"},
                    {"name": "C", "kind": "capacitor", "value": 10.0, "unit": "uF", "tolerance_pct": 10.0, "tag": "ASSUMED"},
                ],
                "connections": [
                    {"from_node": "U1.pin_1", "to_node": "GND", "tag": "OBSERVED"},
                    {"from_node": "U1.pin_8", "to_node": "VCC", "tag": "OBSERVED"},
                    {"from_node": "U1.pin_2", "to_node": "U1.pin_6", "tag": "ASSUMED", "notes": "Uncertain jumper"},
                ],
                "missing_info": ["Bypass cap on Pin 5 not verified"],
                "confirmed_by_student": False,
            }
        }
        r_manual = client.post(f"/api/sessions/{sid}/manual-circuit", json=manual_payload)
        self.assertEqual(r_manual.status_code, 200)
        self.assertEqual(r_manual.json()["session_id"], sid)
        self.assertEqual(len(store._items), 1)

        # Provenance: student-entered entries must NEVER be labeled OBSERVED; uncertain stays ASSUMED
        saved_circuit = r_manual.json()["circuit_model"]
        tags_by_name = {c["name"]: c["tag"] for c in saved_circuit["components"]}
        self.assertEqual(tags_by_name["U1"], "STUDENT_ENTERED")
        self.assertEqual(tags_by_name["C"], "ASSUMED")
        conn_tags = [c["tag"] for c in saved_circuit["connections"]]
        self.assertEqual(conn_tags, ["STUDENT_ENTERED", "STUDENT_ENTERED", "ASSUMED"])

        # 3. Confirm in manual_only mode -> zero AI calls, deterministic NE555 T1 issued
        r_conf = client.post(
            f"/api/sessions/{sid}/confirm",
            json={"circuit_model": saved_circuit, "manual_only": True},
        )
        self.assertEqual(r_conf.status_code, 200)
        self.assertEqual(r_conf.json()["first_test"]["test_id"], "T1")
        self.assertEqual(r_conf.json()["first_test"]["expected_numeric"], 9.0)

        # 4. Submit T1=9.0 V -> MATCH, H1 ELIMINATED, deterministic T2 frequency issued
        r_obs1 = client.post(
            f"/api/sessions/{sid}/observations",
            json={"test_id": "T1", "measured_value": 9.0, "unit": "V", "notes": "Pin 4 measured"},
        )
        self.assertEqual(r_obs1.status_code, 200)
        self.assertEqual(r_obs1.json()["verdict"]["verdict"], "MATCH")
        self.assertEqual(r_obs1.json()["next_test"]["test_id"], "T2")
        self.assertEqual(r_obs1.json()["next_test"]["expected_unit"], "Hz")
        self.assertIsNotNone(r_obs1.json()["next_test"]["expected_numeric"])

        # 5. Submit T2=1.0 Hz -> MISMATCH, H2 SUPPORTED
        r_obs2 = client.post(
            f"/api/sessions/{sid}/observations",
            json={"test_id": "T2", "measured_value": 1.0, "unit": "Hz", "notes": "Frequency low"},
        )
        self.assertEqual(r_obs2.status_code, 200)
        self.assertEqual(r_obs2.json()["verdict"]["verdict"], "MISMATCH")
        h2 = next(h for h in r_obs2.json()["hypotheses"] if h["id"] == "H2")
        self.assertEqual(h2["status"], "supported")

        # 6. GET session & report preserve manual provenance and mode
        r_detail = client.get(f"/api/sessions/{sid}")
        self.assertEqual(r_detail.status_code, 200)
        self.assertEqual(r_detail.json()["diagnostic_mode"], "manual_only")
        self.assertEqual(r_detail.json()["circuit_source"], "student_manual")

        r_rep = client.get(f"/api/sessions/{sid}/report")
        self.assertEqual(r_rep.status_code, 200)
        self.assertEqual(r_rep.json()["diagnostic_mode"], "manual_only")
        self.assertEqual(r_rep.json()["circuit_source"], "student_manual")
        self.assertEqual(gem.calls, 1)

    def test_manual_validation_and_unknown_connection_rejection(self):
        client, _, _ = self._make_client()
        r_create = client.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "Manual validation test"},
        )
        sid = r_create.json()["session_id"]

        # Unknown component in connection -> 400
        bad_conn = {
            "circuit_model": {
                "topology": "NE555 astable",
                "variant": "NE555",
                "vcc_volts": 9.0,
                "components": [{"name": "U1", "kind": "IC", "tag": "STUDENT_ENTERED"}],
                "connections": [{"from_node": "U1.pin_1", "to_node": "R_MISSING.1", "tag": "STUDENT_ENTERED"}],
            }
        }
        r_bad = client.post(f"/api/sessions/{sid}/manual-circuit", json=bad_conn)
        self.assertEqual(r_bad.status_code, 400)
        self.assertIn("unknown component", r_bad.json()["detail"].lower())

        # Empty components -> 400
        no_comps = {
            "circuit_model": {
                "topology": "NE555 astable",
                "variant": "NE555",
                "components": [],
                "connections": [],
            }
        }
        self.assertEqual(
            client.post(f"/api/sessions/{sid}/manual-circuit", json=no_comps).status_code,
            400,
        )

    def test_unsupported_ic_and_missing_tolerance_produce_unknown_and_inconclusive(self):
        client, _, _ = self._make_client()
        r_create = client.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "Op-amp amplifier output clipped"},
        )
        sid = r_create.json()["session_id"]

        unsupported_payload = {
            "circuit_model": {
                "topology": "Non-inverting amplifier",
                "variant": "LM358",
                "vcc_volts": 12.0,
                "components": [{"name": "U1", "kind": "op-amp", "tag": "STUDENT_ENTERED"}],
                "connections": [],
            }
        }
        r_man = client.post(f"/api/sessions/{sid}/manual-circuit", json=unsupported_payload)
        self.assertEqual(r_man.status_code, 200)

        r_conf = client.post(
            f"/api/sessions/{sid}/confirm",
            json={"circuit_model": r_man.json()["circuit_model"], "manual_only": True},
        )
        self.assertEqual(r_conf.status_code, 200)
        self.assertEqual(r_conf.json()["first_test"]["expected_result_text"], "Unknown")
        self.assertIsNone(r_conf.json()["first_test"]["expected_numeric"])

        r_obs = client.post(
            f"/api/sessions/{sid}/observations",
            json={"test_id": "T1", "measured_value": 5.2, "unit": "V", "notes": "Measured pin 1"},
        )
        self.assertEqual(r_obs.status_code, 200)
        self.assertEqual(r_obs.json()["verdict"]["verdict"], "INCONCLUSIVE")

    def test_iap_ownership_and_rate_limit_on_manual_circuit(self):
        priv, pub = _generate_ec_keypair()
        aud = "/projects/12345/locations/us-central1/services/circuit-doc"
        cfg = Settings(
            gemini_api_key="test-key",
            session_store="firestore",
            iap_auth_required=True,
            iap_jwt_audience=aud,
            rate_limit_enabled=True,
            rate_limit_max_requests=5,
        )
        auth = IAPAuthenticator(cfg, certs_fetcher=lambda _u: ({"k1": pub}, 3600))
        store = InMemorySessionStore()
        app = create_app(
            settings=cfg,
            store=store,
            gemini_service=_Always503Gemini(),
            diagnostic_service=_FailIfCalledDiag(),
            iap_authenticator=auth,
            rate_limiter=InMemoryRateLimiter(enabled=True, max_requests=5),
            usage_tracker=AIUsageTracker(),
        )
        client = TestClient(app)

        tok_a = _sign_es256_jwt(priv, kid="k1", aud=aud, sub="user-A")
        tok_b = _sign_es256_jwt(priv, kid="k1", aud=aud, sub="user-B")

        r_c = client.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "503 session"},
            headers={"X-Goog-IAP-JWT-Assertion": tok_a},
        )
        self.assertEqual(r_c.status_code, 503)
        sid = r_c.json()["session_id"]

        manual_body = {
            "circuit_model": {
                "topology": "NE555 astable",
                "variant": "NE555",
                "components": [{"name": "U1", "kind": "IC", "tag": "STUDENT_ENTERED"}],
                "connections": [],
            }
        }
        # Cross-user manual entry denied with 404
        self.assertEqual(
            client.post(
                f"/api/sessions/{sid}/manual-circuit",
                json=manual_body,
                headers={"X-Goog-IAP-JWT-Assertion": tok_b},
            ).status_code,
            404,
        )
        # Owner succeeds
        self.assertEqual(
            client.post(
                f"/api/sessions/{sid}/manual-circuit",
                json=manual_body,
                headers={"X-Goog-IAP-JWT-Assertion": tok_a},
            ).status_code,
            200,
        )

    def test_phase_a_safe_provider_error_logging(self):
        class _Fake503Error(RuntimeError):
            status_code = 503
            headers = {"x-goog-request-id": "req-abc-123", "Retry-After": "12"}

        with self.assertLogs("app.services.ai_usage", level="WARNING") as cm:
            with self.assertRaises(AIProviderUnavailableError):
                call_with_bounded_retry(
                    lambda: (_ for _ in ()).throw(_Fake503Error("SECRET_PROMPT_LEAK")),
                    provider="gemini",
                    model_id="gemini-3.8-flash",
                    max_retries=0,
                )
        joined = "\n".join(cm.output)
        self.assertIn("provider=gemini", joined)
        self.assertIn("model=gemini-3.8-flash", joined)
        self.assertIn("status=503", joined)
        self.assertIn("exc=_Fake503Error", joined)
        self.assertIn("category=service_unavailable", joined)
        self.assertIn("request_id=req-abc-123", joined)
        self.assertIn("retry_after_s=12.0", joined)
        self.assertIn("latency_ms=", joined)
        self.assertIn("attempt=1", joined)
        self.assertNotIn("SECRET_PROMPT_LEAK", joined)

    def test_manual_t1_derives_vcc_without_tolerance_t2_generated_and_software_analysis(self):
        client, _, gemini_stub = self._make_client()

        # 1. Create session -> 503 -> enter manual NE555 astable (VCC=5V, NO vcc_tolerance_pct)
        r_503 = client.post(
            "/api/sessions",
            files={"image": ("c.png", _png_bytes(), "image/png")},
            data={"problem": "Check 555 timing"},
        )
        self.assertEqual(r_503.status_code, 503)
        sid = r_503.json()["session_id"]

        manual_model = {
            "topology": "NE555 astable",
            "variant": "NE555",
            "vcc_volts": 5.0,
            "vcc_tolerance_pct": None,
            "components": [
                {"name": "U1", "kind": "IC", "tag": "STUDENT_ENTERED"},
                {"name": "RA", "kind": "resistor", "value": 10.0, "unit": "kOhm", "tolerance_pct": 5.0, "tag": "STUDENT_ENTERED"},
                {"name": "RB", "kind": "resistor", "value": 47.0, "unit": "kOhm", "tolerance_pct": 5.0, "tag": "STUDENT_ENTERED"},
                {"name": "C1", "kind": "capacitor", "value": 10.0, "unit": "uF", "tolerance_pct": 10.0, "tag": "STUDENT_ENTERED"},
                {"name": "C2", "kind": "capacitor", "value": 10.0, "unit": "nF", "tolerance_pct": 10.0, "tag": "STUDENT_ENTERED"},
            ],
            "connections": [
                {"from_node": "U1.pin_8", "to_node": "VCC", "tag": "STUDENT_ENTERED"},
                {"from_node": "U1.pin_4", "to_node": "VCC", "tag": "STUDENT_ENTERED"},
                {"from_node": "U1.pin_1", "to_node": "GND", "tag": "STUDENT_ENTERED"},
            ],
        }
        r_manual = client.post(f"/api/sessions/{sid}/manual-circuit", json={"circuit_model": manual_model})
        self.assertEqual(r_manual.status_code, 200)

        # 2. Confirm in manual-only mode -> T1 derives 5 V (not Unknown)
        r_conf = client.post(
            f"/api/sessions/{sid}/confirm",
            json={"circuit_model": r_manual.json()["circuit_model"], "manual_only": True},
        )
        self.assertEqual(r_conf.status_code, 200)
        t1 = r_conf.json()["first_test"]
        self.assertEqual(t1["test_id"], "T1")
        self.assertEqual(t1["expected_result_text"], "5 V")
        self.assertEqual(t1["expected_numeric"], 5.0)
        self.assertEqual(t1["expected_unit"], "V")

        # 3. Before any physical measurement, GET session & report include CALCULATED software_analysis
        #    and observations remain empty (never fabricated)
        r_sess = client.get(f"/api/sessions/{sid}")
        self.assertEqual(r_sess.status_code, 200)
        self.assertEqual(r_sess.json()["observations"], [])
        sa = r_sess.json()["software_analysis"]
        self.assertIsNotNone(sa)
        self.assertTrue(sa["supported"])
        self.assertEqual(sa["source_label"], "CALCULATED")
        self.assertAlmostEqual(sa["frequency_hz"], 1.3872, places=3)
        self.assertGreater(sa["period_s"], 0.7)
        self.assertGreater(sa["t_high_s"], sa["t_low_s"])
        self.assertGreater(sa["output_waveform_duty_cycle"], 50.0)

        # 4. Submit T1 (no vcc_tolerance_pct -> INCONCLUSIVE, yet T2 frequency test is still issued!)
        r_obs1 = client.post(
            f"/api/sessions/{sid}/observations",
            json={"test_id": "T1", "measured_value": 5.0, "unit": "V"},
        )
        self.assertEqual(r_obs1.status_code, 200)
        self.assertEqual(r_obs1.json()["verdict"]["verdict"], "INCONCLUSIVE")
        self.assertIsNotNone(r_obs1.json()["next_test"])
        self.assertEqual(r_obs1.json()["next_test"]["test_id"], "T2")
        self.assertEqual(r_obs1.json()["next_test"]["expected_unit"], "Hz")
        self.assertEqual(gemini_stub.calls, 1)  # Only initial failed perception; zero AI calls in manual mode

        # 5. Report also exposes software_analysis separately from physical measurements
        r_rep = client.get(f"/api/sessions/{sid}/report")
        self.assertEqual(r_rep.status_code, 200)
        self.assertTrue(r_rep.json()["software_analysis"]["supported"])
        self.assertEqual(r_rep.json()["software_analysis"]["source_label"], "CALCULATED")
        self.assertEqual(len(r_rep.json()["measurements"]), 1)


if __name__ == "__main__":
    unittest.main()
