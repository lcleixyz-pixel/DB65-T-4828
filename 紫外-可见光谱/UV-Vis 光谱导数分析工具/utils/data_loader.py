"""UVPL 双列与 AvaSoft ASCII 光谱输入。原始列与推算列分别保留。"""
import csv
import io
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Tuple

import numpy as np
import pandas as pd

from .conversion import (
    REFLECTION_A, TRANSMISSION_A, reflectance_to_apparent_absorbance,
    transmittance_to_absorbance,
)


A_FORMULA = "与 AvaSoft 吸光度模式同算法，A=−log10(R)"
LABELS = {
    "wavelength": "波长 (nm)",
    "reflectance%": "反射率 (%)",
    "reflectance": "反射率 (小数)",
    "transmittance%": "透射率 (%)",
    "transmittance": "透射率 (小数)",
    REFLECTION_A: "反射表观吸光度 (A，无量纲)",
    TRANSMISSION_A: "透射吸光度 (A，无量纲)",
    "kubelka_munk": "Kubelka–Munk F(R)",
    "sample": "样品计数",
    "counts": "原始计数",
    "dark": "暗谱计数",
    "reference": "参比计数",
}

ALIASES = {
    "wavelength": {"wavelength", "lambda", "λ", "wl", "波长"},
    "reflectance": {"r", "reflectance", "reflection", "反射率", "原始反射率", "复算反射率"},
    "transmittance": {"t", "transmittance", "transmission", "透射率", "原始透射率"},
    REFLECTION_A: {"a", "abs", "absorbance", "反射表观吸光度", "吸光度"},
    TRANSMISSION_A: {"transmission absorbance", "透射吸光度"},
    "sample": {"sample", "sample data", "sample counts", "scope", "scope data",
               "s", "样品", "样品计数"},
    "counts": {"count", "counts", "计数", "原始计数"},
    "dark": {"dark", "dark data", "dark counts", "d", "暗谱", "暗谱计数", "暗电流"},
    "reference": {"ref", "reference", "ref data", "reference data", "reference counts",
                  "参比", "参比计数", "白参比"},
    "kubelka_munk": {"km", "k-m", "kubelka-munk", "kubelka–munk"},
}
NUMBER = re.compile(r"^[+-]?(?:[0-9]+(?:[.,][0-9]*)?|[.,][0-9]+)(?:e[+-]?[0-9]+)?$", re.I)
HEADER_UNIT = re.compile(r"([\[(（])([^\])）]+)[\])）]\s*$")
VENDOR_HEADER = re.compile(r"\bavasoft\b|data measured with spectrometer", re.I)


class ReflectanceUnitRequired(ValueError):
    """光谱明确是比率，单位须由操作者根据原软件确认。"""


class ReflectanceUnitConfirmationRequired(ValueError):
    """原始反射率的数值范围与所用单位可能不符。"""


@dataclass
class LoadedSpectrum:
    data: pd.DataFrame
    primary_type: str
    metadata: Dict[str, str]
    notices: Tuple[str, ...]

    @property
    def analysis_types(self):
        return [key for key in dict.fromkeys([self.primary_type, *LABELS])
                if key in self.data and key not in {"wavelength", "sample", "counts", "dark", "reference"}
                and self.data[key].notna().any()]

    def analysis_frame(self, key):
        return self.data[["wavelength", key]].rename(columns={key: "intensity"}).dropna()

    def export_original(self):
        headers = LABELS.copy()
        for key in ("reflectance", "reflectance%"):
            headers[key] = ("原始" if self.metadata["反射率来源"].startswith("原始列") else "复算") + headers[key]
        for key in ("transmittance", "transmittance%"):
            headers[key] = "原始" + headers[key]
        return self.data[[key for key in LABELS if key in self.data]].rename(columns=headers)


def _decode(file_bytes):
    if file_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
        return file_bytes.decode("utf-16")
    for encoding in ("utf-8-sig", "gb18030", "cp1252"):
        try:
            return file_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("无法识别文本编码。请另存为 UTF-8 文本。")


def _split(line, delimiter):
    if delimiter is None:
        # 空白格式的英文列名与单位之间可有空格。
        line = re.sub(r"\s+(?=[\[(（])", "", line)
        return line.split()
    return [cell.strip() for cell in next(csv.reader([line], delimiter=delimiter, skipinitialspace=True))]


def _delimiter(line):
    return next((mark for mark in ("\t", ";", ",") if mark in line), None)


def _column(cell, check_unit=True):
    name = cell.strip().lstrip("#").strip().casefold().replace("％", "%")
    unit_match = HEADER_UNIT.search(name)
    unit = unit_match[2].strip() if unit_match else ""
    if unit_match:
        name = name[:unit_match.start()].strip()
    if name.endswith("%"):
        name, unit = name[:-1].strip(), "%"
    key = next((key for key, aliases in ALIASES.items() if name in aliases), None)
    if not check_unit:
        return key
    if key == "wavelength" and unit not in ("", "nm", "纳米"):
        raise ValueError(f"波长列须使用 nm，文件列名为「{cell}」。")
    if key in ("reflectance", "transmittance"):
        if unit in ("%", "percent", "百分比"):
            return key + "%"
        if unit in ("0-1", "0–1", "fraction", "ratio", "小数", "无量纲"):
            return key
        if not unit:
            return key + "?"
        raise ValueError(f"无法识别「{cell}」的单位。请标成 % 或小数。")
    if key in (REFLECTION_A, TRANSMISSION_A) and unit not in ("", "a", "au", "a.u.", "od", "abs", "无量纲"):
        raise ValueError(f"无法识别 A 列「{cell}」的单位。请确认文件采用无量纲 A 值。")
    return key


def _table(text):
    preamble = []
    first_short_row = None
    lines = list(enumerate(text.splitlines(), 1))
    for offset, (number, raw) in enumerate(lines):
        line = raw.strip(" \r\n").lstrip("\ufeff")
        if not line.strip():
            continue
        content = line.lstrip("#").strip(" \r\n")
        delimiter = _delimiter(content)
        cells = _split(content, delimiter)
        if len(cells) >= 2 and any(_column(cell, check_unit=False) == "wavelength" for cell in cells):
            return cells, delimiter, lines[offset + 1:], preamble
        if not line.startswith("#") and cells and NUMBER.fullmatch(cells[0]):
            if len(cells) == 1:
                if first_short_row is None:
                    first_short_row = number
                continue
            if len(cells) != 2:
                raise ValueError(f"第 {number} 行含多列数字，但没有可识别的列名。请提供含波长和信号列名的导出。")
            if any(VENDOR_HEADER.search(item) for item in preamble):
                raise ValueError("AvaSoft 文件缺少可识别的波长与信号列名。")
            if any(not item.lstrip().startswith("#") and not re.match(r"^\s*(uvpl|宝光)\b", item, re.I)
                   and ":" not in item and "：" not in item and len(_split(item, _delimiter(item))) >= 2
                   for item in preamble):
                raise ValueError("两列数据前有无法识别的表头。请标明波长与 R/T/A，或使用 UVPL 无表头文件。")
            if first_short_row is not None:
                raise ValueError(_two_column_error(first_short_row, 1))
            return None, delimiter, lines[offset:], preamble
        preamble.append(line)
    if first_short_row is not None:
        raise ValueError(_two_column_error(first_short_row, 1))
    raise ValueError("找不到含波长 (nm) 的表头或 UVPL 两列数字。")


def _two_column_error(number, count):
    if count == 1:
        return f"第 {number} 行只有 1 列，缺少反射率。每行应有波长和反射率两列。"
    return f"第 {number} 行读到 {count} 列。每行应有波长和反射率两列。"


def _read_rows(lines, delimiter, columns, has_header):
    rows = []
    for number, raw in lines:
        line = raw.strip(" \r\n")
        if not line.strip() or line.lstrip().startswith("#") or set(line.strip()) <= {"-", "="}:
            continue
        cells = _split(line, delimiter)
        if len(cells) == len(columns) + 1 and not cells[-1]:
            cells.pop()
        if len(cells) != len(columns):
            if not has_header:
                raise ValueError(_two_column_error(number, len(cells)))
            raise ValueError(f"第 {number} 行列数与表头不符。")
        values = {}
        for key, cell in zip(columns, cells):
            if not key:
                continue
            cell = cell.strip()
            if cell.endswith(("%", "％")) and key.endswith("%"):
                cell = cell[:-1].strip()
            if not NUMBER.fullmatch(cell):
                # 缺测信号可原样留空。波长始终必须可用。
                if key != "wavelength" and cell.casefold() in ("", "nan", "na", "n/a"):
                    values[key] = np.nan
                    continue
                raise ValueError(f"第 {number} 行「{LABELS[key]}」含无法识别的数值「{cell}」。")
            value = float(cell.replace(",", "."))
            if not np.isfinite(value):
                raise ValueError(f"第 {number} 行「{LABELS[key]}」超出数值范围。")
            values[key] = value
        rows.append(values)
    if not rows:
        raise ValueError("表头之后没有光谱数据。")
    return pd.DataFrame(rows)


def _reflectance_unit_notice(values, key, unit_in_header):
    # 按原始 R 的最大正值提醒核对单位。这个界限只用于提示，不用于换算。
    maximum = values.max()
    if pd.isna(maximum) or maximum <= 0:
        return ""
    percent = key.endswith("%")
    if (percent and maximum <= 1.5) or (not percent and maximum > 1.5):
        unit = "百分数 (%)" if percent else "小数"
        source = "文件列名标注" if unit_in_header else "当前选择"
        return f"反射率最大值为 {maximum:.15g}，{source}为{unit}，数值范围可能与单位不符。"
    return ""


def parse_spectrum(
    text: str, filename: str, ratio_unit: Optional[str] = None, *, confirm_reflectance_unit: bool = False,
) -> LoadedSpectrum:
    header, delimiter, lines, preamble = _table(text)
    columns = [_column(cell) for cell in header] if header else ["wavelength", "reflectance?"]
    if header and header[-1] == "":
        header.pop()
        columns.pop()
    r_unit_in_header = "reflectance" in columns or "reflectance%" in columns
    sample_key = "sample" if "sample" in columns else "counts"
    unknown = [cell for cell, key in zip(header or (), columns) if key is None]
    if not any(key in columns for key in (
        "reflectance", "reflectance%", "reflectance?", "transmittance", "transmittance%",
        "transmittance?", REFLECTION_A, TRANSMISSION_A, "kubelka_munk"
    )) and not all(key in columns for key in (sample_key, "dark", "reference")):
        raise ValueError("未识别到 A、T、R、K-M 或完整的样品/暗谱/参比列。"
                         + (f" 未识别列：{'、'.join(unknown)}。" if unknown else ""))
    if any(key and key.endswith("?") for key in columns):
        if ratio_unit not in ("percent", "fraction"):
            raise ReflectanceUnitRequired("文件未标明 R 或 T 的单位。请对照原软件选择百分数 (%) 或小数。")
        columns = [key[:-1] + ("%" if ratio_unit == "percent" else "")
                   if key and key.endswith("?") else key for key in columns]
    known = [key for key in columns if key]
    if len(known) != len(set(known)) or any(
        key in known and key + "%" in known for key in ("reflectance", "transmittance")
    ):
        raise ValueError("文件含重复或同类信号列。请仅保留一个波长列及每种信号的一列。")

    df = _read_rows(lines, delimiter, columns, has_header=bool(header))
    notices = [f"未使用无法识别的列：{'、'.join(unknown)}。"] if unknown else []
    duplicates = int(df["wavelength"].duplicated().sum())
    if duplicates:
        raise ValueError(f"发现 {duplicates} 个重复波长。请按单个光谱或通道重新导出。")
    df = df.sort_values("wavelength", ignore_index=True)
    vendor = "\n".join(preamble)
    has_counts = all(key in df for key in (sample_key, "dark", "reference"))
    source = ("AvaSoft" if VENDOR_HEADER.search(vendor) else "UVPL" if re.search(r"\buvpl\b|宝光", vendor, re.I)
              else "AvaSoft 兼容格式（软件未注明）" if has_counts else "UVPL（两列格式，软件未注明）" if not header
              else "软件未注明")
    r_key = next((key for key in ("reflectance%", "reflectance") if key in df), None)
    r_unit_notice = _reflectance_unit_notice(df[r_key], r_key, r_unit_in_header) if r_key else ""
    if r_unit_notice and not confirm_reflectance_unit:
        raise ReflectanceUnitConfirmationRequired(
            r_unit_notice + "请对照原软件核对。若选错单位，请改选；若列名有误，请更正副本后重新上传。"
        )
    t_key = next((key for key in ("transmittance%", "transmittance") if key in df), None)
    a_source = "无"
    r_source = f"原始列 {header[columns.index(r_key)] if header else '第 2 列'}" if r_key else "无"
    direct_a = REFLECTION_A in df
    if direct_a:
        a_source = f"直接读取原始 A 列「{header[columns.index(REFLECTION_A)]}」"
    if r_key:
        if not direct_a:
            df[REFLECTION_A] = reflectance_to_apparent_absorbance(df[r_key].to_numpy(), r_key.endswith("%"))
            a_source = "由原始 R 换算"
    elif has_counts and not t_key and TRANSMISSION_A not in df:
        denominator = df["reference"] - df["dark"]
        with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
            df["reflectance"] = ((df[sample_key] - df["dark"]) / denominator).where(denominator > 0)
        df["reflectance"] = df["reflectance"].replace([np.inf, -np.inf], np.nan)
        r_key = "reflectance"
        r_source = "按 R=(样品−暗谱)/(参比−暗谱) 复算"
        if not direct_a:
            df[REFLECTION_A] = reflectance_to_apparent_absorbance(df[r_key].to_numpy())
            a_source = "由样品、暗谱、参比按 AvaSoft 公式复算"
    if t_key and TRANSMISSION_A not in df:
        df[TRANSMISSION_A] = transmittance_to_absorbance(df[t_key].to_numpy(), t_key.endswith("%"))
    for key, label in ((REFLECTION_A, "反射表观吸光度"), (TRANSMISSION_A, "透射吸光度")):
        if key in df and df[key].isna().any():
            missing = df.loc[df[key].isna(), "wavelength"]
            wavelengths = "、".join(f"{value:.15g}" for value in missing)
            notices.append(
                f"{len(missing)} 个波长的{label}无有效值（{wavelengths} nm），导出留空，选该谱计算时跳过。"
            )

    primary = (REFLECTION_A if direct_a else next((key for key in columns if key in (
        "reflectance", "reflectance%", "transmittance", "transmittance%", TRANSMISSION_A, "kubelka_munk"
    )), REFLECTION_A))
    if df[primary].notna().sum() < 5:
        raise ValueError(f"「{LABELS[primary]}」的有效数据点少于 5 个。")
    metadata = {
        "来源文件名": filename,
        "来源软件": source,
        "反射表观吸光度来源": a_source,
        "反射率来源": r_source,
        "反射率单位": ("%" if r_key.endswith("%") else "小数") if r_key else "无",
        "换算公式与单位": f"{A_FORMULA}。R 为小数，百分数 R 除以 100。"
                         "计数复算 R=(样品−暗谱)/(参比−暗谱)。A 无量纲。"
                         + (" 透射率按 A=−log10(T) 换算，T 使用小数。" if t_key else ""),
    }
    if preamble:
        metadata["源文件说明"] = "\n".join(preamble)
    if r_unit_notice:
        metadata["反射率单位核对"] = "操作者已确认采用该单位。" + r_unit_notice
    if notices:
        metadata["导入提示"] = " ".join(notices)
    return LoadedSpectrum(df, primary, metadata, tuple(notices))


def load_spectrum_from_uploaded_file(file, ratio_unit=None, *, confirm_reflectance_unit=False) -> LoadedSpectrum:
    filename = Path(getattr(file, "name", "未命名文件")).name
    data = file.getvalue() if isinstance(file, io.BytesIO) else file.read()
    return parse_spectrum(_decode(data), filename, ratio_unit, confirm_reflectance_unit=confirm_reflectance_unit)
