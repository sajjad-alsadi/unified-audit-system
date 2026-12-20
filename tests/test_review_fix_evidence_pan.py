"""ع-09: كاشف أرقام البطاقات (PAN) لا يُتجاوز بالأسطر المتعددة أو الأرقام الهندية أو الفواصل (PRD B11)."""

from django.test import SimpleTestCase

from apps.txn_analysis.services import mask_pans as txn_mask_pans
from apps.workpapers.evidence import contains_pan, luhn_valid, mask_pans

VISA = "4111111111111111"
MASTERCARD = "5500000000000004"

# (الوصف، النص) — كلها يجب أن تُكشف
BYPASSES = [
    ("pan_per_line", f"pan\n{VISA}\n{MASTERCARD}\n"),
    ("pan_then_space_digit", f"{VISA} 2"),
    ("digit_space_then_pan", f"7 {VISA}"),
    ("arabic_indic_digits", "٤١١١١١١١١١١١١١١١"),
    ("persian_digits", "۴۱۱۱۱۱۱۱۱۱۱۱۱۱۱۱"),
    ("arabic_indic_grouped", "٤١١١ ١١١١ ١١١١ ١١١١"),
    ("dot_inside", "41111.11111111111"),
    ("dots_grouped", "4111.1111.1111.1111"),
    ("slashes_grouped", "4111/1111/1111/1111"),
    ("nbsp_grouped", "4111\u00a01111\u00a01111\u00a01111"),
    ("zero_width_inside", "4111\u200b1111\u200b1111\u200b1111"),
    ("arabic_letter_mark_inside", "4111\u061c1111\u061c1111\u061c1111"),
    ("wrapped_across_lines", "4111 1111\n1111 1111"),
    ("fullwidth_digits", "４１１１１１１１１１１１１１１１"),
    ("csv_cell", f"1,T-1,{VISA},100"),
    ("two_pans_same_line", f"{VISA} {MASTERCARD}"),
]

# (الوصف، النص) — لا يجوز أن تُكشف
NEGATIVES = [
    ("iso_dates_list", "2026-03-08 2026-03-09"),
    ("date_time", "2026-03-08 10:30"),
    ("phone_number", "+964 770 123 4567"),
    ("invoice_failing_luhn", "فاتورة 1234567890123"),
    ("invalid_luhn", "4111111111111112"),
    ("masked_pan", "411111******1111"),
    ("short_numbers", "فاتورة 12345 مبلغ 678"),
    ("long_reference_over_19", "12345678901234567890123"),
    ("separate_lines_short", "12\n34\n56"),
]


class PanDetectionTableTests(SimpleTestCase):
    def test_bypasses_are_detected(self):
        for label, text in BYPASSES:
            with self.subTest(label=label):
                self.assertTrue(contains_pan(text), label)

    def test_negatives_are_not_detected(self):
        for label, text in NEGATIVES:
            with self.subTest(label=label):
                self.assertFalse(contains_pan(text), label)

    def test_luhn_still_exposed(self):
        self.assertTrue(luhn_valid(VISA))
        self.assertFalse(luhn_valid("4111111111111112"))


class PanMaskingTests(SimpleTestCase):
    def test_masking_leaves_no_detectable_pan(self):
        for label, text in BYPASSES:
            with self.subTest(label=label):
                self.assertFalse(contains_pan(mask_pans(text)), label)

    def test_masks_each_pan_on_its_own_line(self):
        self.assertEqual(
            mask_pans(f"pan\n{VISA}\n{MASTERCARD}\n"),
            "pan\n411111******1111\n550000******0004\n",
        )

    def test_masks_pan_followed_by_digit(self):
        self.assertEqual(mask_pans(f"{VISA} 2"), "411111******1111 2")

    def test_masks_arabic_indic_pan(self):
        self.assertEqual(mask_pans("بطاقة ٤١١١١١١١١١١١١١١١ هنا"), "بطاقة 411111******1111 هنا")

    def test_keeps_negatives_unchanged(self):
        # أي متتالية متصلة بطول 13–19 تُقنَّع احتياطاً ولو فشلت Luhn (السلوك السابق)؛ ما سواها يبقى كما هو
        keep = {"iso_dates_list", "date_time", "phone_number", "short_numbers", "long_reference_over_19", "separate_lines_short"}
        for label, text in NEGATIVES:
            if label not in keep:
                continue
            with self.subTest(label=label):
                self.assertEqual(mask_pans(text), text)

    def test_contiguous_run_masked_even_without_luhn(self):
        self.assertEqual(mask_pans("فاتورة 1234567890123"), "فاتورة 123456******0123")

    def test_txn_analysis_uses_the_same_masking(self):
        self.assertEqual(txn_mask_pans(f"{VISA} 2"), "411111******1111 2")
        self.assertEqual(txn_mask_pans("41111.11111111111"), "411111******1111")
