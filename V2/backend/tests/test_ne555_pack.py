import math
import unittest

from app.reference_packs.ne555_astable import (
    NE555_DATASHEET_REF,
    NE555_LIMITS,
    NE555_PINS,
    calculate_ne555_astable,
    expected_pin_voltage_astable,
)


class TestNE555ReferencePack(unittest.TestCase):
    def test_datasheet_metadata_pages_and_limits(self):
        self.assertEqual(NE555_DATASHEET_REF.manufacturer, "Texas Instruments")
        self.assertEqual(NE555_DATASHEET_REF.document_number, "SLFS022K")
        self.assertEqual(NE555_DATASHEET_REF.revision, "Rev. K")
        self.assertEqual(NE555_DATASHEET_REF.date, "March 2026")
        self.assertTrue(any("Section 4" in s and "page 3" in s for s in NE555_DATASHEET_REF.sections))
        self.assertTrue(any("6.3.2" in s and "page 12" in s for s in NE555_DATASHEET_REF.sections))
        self.assertTrue(any("Figure 6-5" in s and "page 12" in s for s in NE555_DATASHEET_REF.sections))
        self.assertTrue(any("Figure 6-6" in s for s in NE555_DATASHEET_REF.sections))
        self.assertIn("page 3", NE555_DATASHEET_REF.page_note)
        self.assertIn("page 12", NE555_DATASHEET_REF.page_note)
        self.assertEqual(len(NE555_PINS), 8)
        self.assertIn("not have identical", NE555_DATASHEET_REF.variant_scope)
        self.assertEqual(NE555_LIMITS.vcc_min_v, 4.5)
        self.assertEqual(NE555_LIMITS.vcc_max_v, 16.0)
        self.assertEqual(NE555_LIMITS.figure_6_5_example_vcc_min_v, 5.0)
        self.assertEqual(NE555_LIMITS.figure_6_5_example_vcc_max_v, 15.0)
        self.assertIn("4.5 V to 16 V", NE555_LIMITS.vcc_range_note)
        self.assertIn("5 V to 15 V", NE555_LIMITS.vcc_range_note)

    def test_astable_calculation_known_example_1(self):
        res = calculate_ne555_astable(1_000.0, 10_000.0, 10e-6)
        ln2 = math.log(2.0)
        expected_th = ln2 * 11_000.0 * 10e-6
        expected_tl = ln2 * 10_000.0 * 10e-6
        expected_t = expected_th + expected_tl
        expected_f = 1.0 / expected_t

        self.assertAlmostEqual(res.t_high_s, expected_th, places=9)
        self.assertAlmostEqual(res.t_low_s, expected_tl, places=9)
        self.assertAlmostEqual(res.period_s, expected_t, places=9)
        self.assertAlmostEqual(res.frequency_hz, expected_f, places=6)
        self.assertAlmostEqual(res.output_waveform_duty_cycle, 11.0 / 21.0, places=9)
        self.assertAlmostEqual(res.output_driver_duty_cycle, 10.0 / 21.0, places=9)
        self.assertAlmostEqual(
            res.output_waveform_duty_cycle + res.output_driver_duty_cycle, 1.0, places=12
        )
        self.assertGreater(res.output_waveform_duty_cycle, 0.5)
        self.assertIsNone(res.frequency_min_hz)
        self.assertIsNone(res.frequency_max_hz)

    def test_astable_calculation_with_full_and_partial_tolerances(self):
        res_full = calculate_ne555_astable(
            10_000.0, 100_000.0, 10e-9, ra_tol_pct=5.0, rb_tol_pct=5.0, c_tol_pct=10.0
        )
        self.assertIsNotNone(res_full.frequency_min_hz)
        self.assertIsNotNone(res_full.frequency_max_hz)
        assert res_full.frequency_min_hz is not None and res_full.frequency_max_hz is not None
        self.assertLess(res_full.frequency_min_hz, res_full.frequency_hz)
        self.assertGreater(res_full.frequency_max_hz, res_full.frequency_hz)

        # Partial tolerances must not fabricate worst-case min/max bounds
        res_partial = calculate_ne555_astable(
            10_000.0, 100_000.0, 10e-9, ra_tol_pct=5.0, rb_tol_pct=None, c_tol_pct=None
        )
        self.assertIsNone(res_partial.frequency_min_hz)
        self.assertIsNone(res_partial.frequency_max_hz)
        self.assertIsNone(res_partial.tolerance_justification)

    def test_invalid_zero_negative_and_missing_components(self):
        invalid_cases = [
            (0.0, 10_000.0, 1e-6),
            (-100.0, 10_000.0, 1e-6),
            (1_000.0, 0.0, 1e-6),
            (1_000.0, -50.0, 1e-6),
            (1_000.0, 10_000.0, 0.0),
            (1_000.0, 10_000.0, -1e-6),
            (None, 10_000.0, 1e-6),
            (1_000.0, None, 1e-6),
            (1_000.0, 10_000.0, None),
            (float("nan"), 10_000.0, 1e-6),
            (1_000.0, float("inf"), 1e-6),
        ]
        for ra, rb, c in invalid_cases:
            with self.subTest(ra=ra, rb=rb, c=c):
                with self.assertRaises(ValueError):
                    calculate_ne555_astable(ra, rb, c)

    def test_expected_pin_voltages_and_conditioning(self):
        v_gnd, _ = expected_pin_voltage_astable(1, 9.0)
        v_vcc, _ = expected_pin_voltage_astable(8, 9.0)
        v_rst, _ = expected_pin_voltage_astable(4, 9.0)
        v_cont, _ = expected_pin_voltage_astable(5, 9.0)
        v_out, _ = expected_pin_voltage_astable(3, 9.0)
        self.assertEqual(v_gnd, 0.0)
        self.assertEqual(v_vcc, 9.0)
        self.assertEqual(v_rst, 9.0)
        self.assertAlmostEqual(v_cont, 6.0, places=6)
        self.assertIsNone(v_out)

        # Out-of-range VCC (< 4.5 V or > 16 V) returns None
        v_low, msg_low = expected_pin_voltage_astable(8, 3.3)
        v_high, msg_high = expected_pin_voltage_astable(8, 18.0)
        self.assertIsNone(v_low)
        self.assertIn("outside NE555 recommended", msg_low)
        self.assertIsNone(v_high)
        self.assertIn("outside NE555 recommended", msg_high)

        # Unconfirmed or non-astable topology returns None
        v_unconf, _ = expected_pin_voltage_astable(8, 9.0, confirmed_by_student=False)
        v_mono, _ = expected_pin_voltage_astable(8, 9.0, topology="NE555 monostable")
        self.assertIsNone(v_unconf)
        self.assertIsNone(v_mono)

        # Invalid pin numbers raise ValueError
        for bad_pin in (0, 9, -1):
            with self.assertRaises(ValueError):
                expected_pin_voltage_astable(bad_pin, 9.0)


if __name__ == "__main__":
    unittest.main()
