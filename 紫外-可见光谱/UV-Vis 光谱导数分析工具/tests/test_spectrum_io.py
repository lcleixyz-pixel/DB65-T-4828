"""合成测试数据用于验证输入、导出和反射换算。"""
import io
from pathlib import Path
import unittest

import numpy as np
from openpyxl import load_workbook
from plotly.graph_objects import Figure

from utils.conversion import REFLECTION_A, TRANSMISSION_A, reflectance_to_apparent_absorbance
from utils.data_loader import (
    ReflectanceUnitConfirmationRequired, ReflectanceUnitRequired,
    load_spectrum_from_uploaded_file, parse_spectrum,
)
from utils.export import export_figure_html, export_to_excel


FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name, ratio_unit=None):
    with (FIXTURES / name).open("rb") as source:
        return load_spectrum_from_uploaded_file(source, ratio_unit)


class SpectrumImportTests(unittest.TestCase):
    def test_uvpl_percent_and_fraction_match_avasoft_formula(self):
        uvpl_percent = load_fixture("uvpl-percent.txt", "percent")
        uvpl_fraction = load_fixture("uvpl-fraction.txt")
        scope = load_fixture("avasoft-scope.txt")
        reflectance = load_fixture("avasoft-reflectance.txt")

        self.assertEqual(uvpl_percent.primary_type, "reflectance%")
        self.assertEqual(scope.primary_type, REFLECTION_A)
        self.assertEqual(scope.metadata["来源软件"], "AvaSoft")
        self.assertEqual(uvpl_percent.data["reflectance%"].tolist(), [0.5, 50, 100, 125, 20, 70, 0, 80])
        self.assertEqual(uvpl_percent.data["wavelength"].tolist(), list(range(400, 408)))
        for spectrum in (uvpl_percent, uvpl_fraction, reflectance):
            np.testing.assert_allclose(spectrum.data[REFLECTION_A], scope.data[REFLECTION_A], atol=1e-14)
        self.assertAlmostEqual(scope.data.loc[1, REFLECTION_A], 0.3010299956639812)
        self.assertLess(scope.data.loc[3, REFLECTION_A], 0)
        self.assertTrue(np.isnan(scope.data.loc[6, REFLECTION_A]))
        self.assertEqual(len(scope.analysis_frame(REFLECTION_A)), 7)
        self.assertAlmostEqual(reflectance_to_apparent_absorbance(np.array([1e-12]))[0], 12.0)

    def test_units_are_explicit_and_column_unit_takes_priority(self):
        with self.assertRaisesRegex(ReflectanceUnitRequired, "未标明"):
            load_fixture("uvpl-percent.txt")
        named = load_fixture("avasoft-reflectance.txt", "fraction")
        self.assertEqual(named.metadata["反射率单位"], "%")
        source = (FIXTURES / "avasoft-reflectance.txt").read_text().replace("Reflectance [%]", "R")
        with self.assertRaises(ReflectanceUnitRequired):
            parse_spectrum(source, "R.txt")

    def test_suspicious_reflectance_unit_blocks_until_confirmed(self):
        high = "\n".join(f"{400 + i} {80 - 10*i}" for i in range(6))
        low = "\n".join(f"{400 + i} {0.8 - 0.1*i:g}" for i in range(6))
        cases = [
            (high, "fraction", "当前选择为小数"),
            (low, "percent", r"当前选择为百分数"),
            ("波长 (nm)\tR (小数)\n" + high.replace(" ", "\t"), "percent", "文件列名标注为小数"),
            ("波长 (nm)\tR [%]\n" + low.replace(" ", "\t"), "fraction", "文件列名标注为百分数"),
        ]
        for source, unit, reason in cases:
            with self.subTest(reason=reason):
                with self.assertRaisesRegex(ReflectanceUnitConfirmationRequired, reason):
                    parse_spectrum(source, "unit.txt", unit)
        self.assertAlmostEqual(parse_spectrum(high, "fixed.txt", "percent").data.loc[0, REFLECTION_A],
                               -np.log10(0.8))
        confirmed = parse_spectrum(low, "dark.txt", "percent", confirm_reflectance_unit=True)
        self.assertEqual(confirmed.metadata["反射率单位"], "%")
        self.assertIn("操作者已确认", confirmed.metadata["反射率单位核对"])
        self.assertAlmostEqual(confirmed.data.loc[0, REFLECTION_A], -np.log10(0.008))

    def test_headerless_missing_field_has_specific_line_message(self):
        for text, line in [("400 20\n401 \n402 30", 2), ("400 \n401 20\n402 30", 1)]:
            with self.subTest(line=line):
                with self.assertRaisesRegex(ValueError, f"第 {line} 行只有 1 列，缺少反射率"):
                    parse_spectrum(text, "short.txt", "percent")

    def test_avasoft_uses_a_by_name_and_retains_original_r(self):
        loaded = load_fixture("avasoft-direct-a.txt")
        self.assertEqual(loaded.primary_type, REFLECTION_A)
        self.assertIn("直接读取原始 A 列", loaded.metadata["反射表观吸光度来源"])
        self.assertIn("Other settings", loaded.notices[0])
        self.assertAlmostEqual(loaded.data.loc[1, REFLECTION_A], 0.31)
        self.assertAlmostEqual(loaded.data.loc[1, "reflectance%"], 50)
        self.assertIn("原始反射率 (%)", loaded.export_original())
        self.assertEqual(loaded.data.loc[1, "counts"], 600)
        self.assertTrue(np.isnan(loaded.data.loc[6, REFLECTION_A]))

    def test_counts_fallback_and_invalid_reference(self):
        source = (FIXTURES / "avasoft-scope.txt").read_text().replace("Sample [counts]", "Counts")
        invalid = source.replace("400,00;105;100;1100", "400,00;105;100;100")
        loaded = parse_spectrum(invalid, "bad-reference.txt")
        self.assertTrue(np.isnan(loaded.data.loc[0, REFLECTION_A]))
        self.assertIn("复算反射率 (小数)", loaded.export_original())
        self.assertIn("2 个波长", loaded.notices[0])
        self.assertIn("400、406 nm", loaded.notices[0])

    def test_transmission_header_keeps_actual_quantity(self):
        source = (FIXTURES / "avasoft-reflectance.txt").read_text().replace("Reflectance", "Transmittance")
        loaded = parse_spectrum(source, "t.txt")
        self.assertEqual(loaded.primary_type, "transmittance%")
        self.assertNotIn(REFLECTION_A, loaded.data)
        self.assertAlmostEqual(loaded.data.loc[1, TRANSMISSION_A], 0.3010299956639812)

    def test_rejects_ambiguous_or_malformed_input(self):
        source = (FIXTURES / "avasoft-scope.txt").read_text()
        cases = [
            (source.split("Reference [counts]\n")[1], "没有可识别的列名"),
            (source.replace("Sample [counts]", "Unknown"), "Unknown"),
            ("x,y\n400,10\n401,20", "无法识别的表头"),
            ("Wavelength [cm-1];R [%]\n400;10", "须使用 nm"),
            ("Wavelength [nm];R [%]\n400;10\n400;20", "重复波长"),
            ("Wavelength [nm];R [%]\n400;10 xyz", "无法识别的数值"),
            ("Wavelength [nm];R [%];R [fraction]\n400;10;0.1", "同类信号列"),
        ]
        for content, error in cases:
            with self.subTest(error=error):
                with self.assertRaisesRegex(ValueError, error):
                    parse_spectrum(content, "invalid.txt", "percent")

    def test_decodes_bom_and_chinese_column_names(self):
        source = (FIXTURES / "uvpl-fraction.txt").read_text()
        for encoding in ("utf-8-sig", "utf-16", "gb18030"):
            with self.subTest(encoding=encoding):
                loaded = load_spectrum_from_uploaded_file(io.BytesIO(source.encode(encoding)))
                self.assertEqual(loaded.primary_type, "reflectance")

    def test_xlsx_and_html_preserve_metadata_and_unprocessed_columns(self):
        loaded = load_fixture("avasoft-direct-a.txt")
        metadata = {**loaded.metadata, "来源文件名": "=file<&>.txt", "一阶导数": "SG 窗口 7 点"}
        payload = export_to_excel({"raw": loaded.export_original()}, metadata=metadata)
        book = load_workbook(io.BytesIO(payload), read_only=True)
        info = {row[0].value: row[1] for row in book["分析信息"].iter_rows(min_col=1, max_col=2)
                if row[0].value is not None}
        self.assertEqual(info["来源文件名"].value, "=file<&>.txt")
        self.assertNotEqual(info["来源文件名"].data_type, "f")
        self.assertIn("A=−log10(R)", info["换算公式与单位"].value)
        self.assertEqual(info["一阶导数"].value, "SG 窗口 7 点")
        self.assertIn("406 nm", info["导入提示"].value)
        sheet = list(book["raw"].values)
        self.assertEqual(sheet[2][sheet[0].index("原始反射率 (%)")], 50)
        self.assertEqual(sheet[2][sheet[0].index("反射表观吸光度 (A，无量纲)")], 0.31)
        html = export_figure_html(Figure(), metadata=metadata).decode()
        self.assertIn("=file&lt;&amp;&gt;.txt", html)
        self.assertIn("SG 窗口 7 点", html)


if __name__ == "__main__":
    unittest.main()
