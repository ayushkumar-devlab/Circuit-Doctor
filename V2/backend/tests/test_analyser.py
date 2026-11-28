import unittest

from app.models.observation import VerdictType
from app.services.analyser import (
    compare_measurement,
    normalize_capacitance_f,
    normalize_current_ma,
    normalize_frequency_hz,
    normalize_resistance_ohm,
    normalize_voltage_v,
)


class TestAnalyser(unittest.TestCase):
    def test_unit_conversions_and_validation(self):
        self.assertAlmostEqual(normalize_resistance_ohm(4.7, "kOhm"), 4700.0)
        self.assertAlmostEqual(normalize_capacitance_f(10.0, "uF"), 10e-6)
        self.assertAlmostEqual(normalize_capacitance_f(100.0, "nF"), 100e-9)
        self.assertAlmostEqual(normalize_frequency_hz(1.2, "kHz"), 1200.0)
        self.assertAlmostEqual(normalize_voltage_v(500.0, "mV"), 0.5)
        self.assertAlmostEqual(normalize_current_ma(0.05, "A"), 50.0)

        with self.assertRaises(ValueError):
            normalize_resistance_ohm(0.0, "Ohm")
        with self.assertRaises(ValueError):
            normalize_capacitance_f(-1.0, "uF")
        with self.assertRaises(ValueError):
            normalize_frequency_hz(1.0, "GHz")

    def test_match_verdict_with_expected_scaled_instrument_tolerance(self):
        # Expected 1000 Hz ±5% (±50 Hz), instrument ±1% of expected (±10 Hz) + 2 Hz -> [938, 1062]
        verdict = compare_measurement(
            expected_value=1.0,
            expected_unit="kHz",
            measured_value=1062.0,
            measured_unit="Hz",
            tolerance_pct=5.0,
            instrument_accuracy_pct=1.0,
            instrument_resolution=2.0,
            tolerance_justification="5% timing tolerance",
        )
        self.assertEqual(verdict.verdict, VerdictType.MATCH)
        self.assertTrue(verdict.within_tolerance)
        self.assertIn("of expected", verdict.tolerance_justification or "")

        # Very large erroneous reading (5000 Hz) must NOT self-scale into a false MATCH
        far_mismatch = compare_measurement(
            expected_value=1.0,
            expected_unit="kHz",
            measured_value=5000.0,
            measured_unit="Hz",
            tolerance_pct=5.0,
            instrument_accuracy_pct=50.0,
            tolerance_justification="5% timing tolerance",
        )
        self.assertEqual(far_mismatch.verdict, VerdictType.MISMATCH)

    def test_exact_lower_and_upper_boundaries(self):
        # Expected 100.0 V ±10% -> [90.0, 110.0]
        v_low = compare_measurement(
            expected_value=100.0,
            expected_unit="V",
            measured_value=90.0,
            measured_unit="V",
            tolerance_pct=10.0,
            tolerance_justification="10% supply",
        )
        v_high = compare_measurement(
            expected_value=100.0,
            expected_unit="V",
            measured_value=110.0,
            measured_unit="V",
            tolerance_pct=10.0,
            tolerance_justification="10% supply",
        )
        v_out = compare_measurement(
            expected_value=100.0,
            expected_unit="V",
            measured_value=110.01,
            measured_unit="V",
            tolerance_pct=10.0,
            tolerance_justification="10% supply",
        )
        self.assertEqual(v_low.verdict, VerdictType.MATCH)
        self.assertEqual(v_high.verdict, VerdictType.MATCH)
        self.assertEqual(v_out.verdict, VerdictType.MISMATCH)

    def test_zero_expected_value_and_absolute_tolerance(self):
        v_match = compare_measurement(
            expected_value=0.0,
            expected_unit="V",
            measured_value=0.03,
            measured_unit="V",
            tolerance_abs=0.05,
            tolerance_justification="GND offset ±50 mV",
        )
        self.assertEqual(v_match.verdict, VerdictType.MATCH)
        self.assertIsNone(v_match.tolerance_pct)
        self.assertAlmostEqual(v_match.tolerance_abs or 0.0, 0.05)

        # Instrument accuracy % at expected_value=0 without full-scale is ambiguous -> INCONCLUSIVE
        v_ambig = compare_measurement(
            expected_value=0.0,
            expected_unit="V",
            measured_value=0.01,
            measured_unit="V",
            tolerance_abs=0.05,
            instrument_accuracy_pct=1.0,
            tolerance_justification="GND offset ±50 mV",
        )
        self.assertEqual(v_ambig.verdict, VerdictType.INCONCLUSIVE)

        # With instrument_full_scale provided, it succeeds deterministically
        v_fs = compare_measurement(
            expected_value=0.0,
            expected_unit="V",
            measured_value=0.07,
            measured_unit="V",
            tolerance_abs=0.05,
            instrument_accuracy_pct=1.0,
            instrument_full_scale=10.0,
            tolerance_justification="GND offset ±50 mV",
        )
        self.assertEqual(v_fs.verdict, VerdictType.MATCH)

    def test_bounds_and_instrument_validation_errors(self):
        # Non-finite bounds
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                compare_measurement(
                    expected_value=5.0,
                    expected_unit="V",
                    measured_value=5.0,
                    measured_unit="V",
                    expected_min=bad,
                    expected_max=6.0,
                    tolerance_justification="bounds",
                )
            with self.assertRaises(ValueError):
                compare_measurement(
                    expected_value=5.0,
                    expected_unit="V",
                    measured_value=5.0,
                    measured_unit="V",
                    expected_min=4.0,
                    expected_max=bad,
                    tolerance_justification="bounds",
                )

        # Reversed bounds
        with self.assertRaises(ValueError):
            compare_measurement(
                expected_value=5.0,
                expected_unit="V",
                measured_value=5.0,
                measured_unit="V",
                expected_min=6.0,
                expected_max=4.0,
                tolerance_justification="bounds",
            )

        # Incomplete bounds
        with self.assertRaises(ValueError):
            compare_measurement(
                expected_value=5.0,
                expected_unit="V",
                measured_value=5.0,
                measured_unit="V",
                expected_min=4.0,
                tolerance_justification="bounds",
            )

        # Conflicting tolerance specifications
        with self.assertRaises(ValueError):
            compare_measurement(
                expected_value=5.0,
                expected_unit="V",
                measured_value=5.0,
                measured_unit="V",
                expected_min=4.5,
                expected_max=5.5,
                tolerance_pct=5.0,
                tolerance_justification="conflict",
            )

        # Negative / non-finite instrument uncertainty
        for bad_unc in (-1.0, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                compare_measurement(
                    expected_value=5.0,
                    expected_unit="V",
                    measured_value=5.0,
                    measured_unit="V",
                    tolerance_pct=5.0,
                    instrument_accuracy_pct=bad_unc,
                    tolerance_justification="test",
                )
            with self.assertRaises(ValueError):
                compare_measurement(
                    expected_value=5.0,
                    expected_unit="V",
                    measured_value=5.0,
                    measured_unit="V",
                    tolerance_pct=5.0,
                    instrument_resolution=bad_unc,
                    tolerance_justification="test",
                )

    def test_inconclusive_when_tolerance_missing_or_unjustified(self):
        v1 = compare_measurement(
            expected_value=5.0,
            expected_unit="V",
            measured_value=5.01,
            measured_unit="V",
        )
        self.assertEqual(v1.verdict, VerdictType.INCONCLUSIVE)

        v2 = compare_measurement(
            expected_value=5.0,
            expected_unit="V",
            measured_value=5.01,
            measured_unit="V",
            tolerance_pct=5.0,
            tolerance_justification="   ",
        )
        self.assertEqual(v2.verdict, VerdictType.INCONCLUSIVE)

    def test_logic_level_match_mismatch_and_conflicting_inputs(self):
        v_match = compare_measurement(
            expected_value="HIGH",
            expected_unit="HIGH",
            measured_value="HIGH",
            measured_unit="HIGH",
        )
        self.assertEqual(v_match.verdict, VerdictType.MATCH)

        v_mismatch = compare_measurement(
            expected_value="HIGH",
            expected_unit="HIGH",
            measured_value="LOW",
            measured_unit="LOW",
        )
        self.assertEqual(v_mismatch.verdict, VerdictType.MISMATCH)

        # Conflicting value="LOW" and unit="HIGH" -> INCONCLUSIVE (rejected by _canonicalize_pair)
        v_conflict = compare_measurement(
            expected_value="HIGH",
            expected_unit="HIGH",
            measured_value="LOW",
            measured_unit="HIGH",
        )
        self.assertEqual(v_conflict.verdict, VerdictType.INCONCLUSIVE)
        self.assertIn("Conflicting logic value", v_conflict.reasoning)


if __name__ == "__main__":
    unittest.main()
