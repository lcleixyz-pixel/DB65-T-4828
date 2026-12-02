"""反射表观吸光度（与 AvaSoft 吸光度模式同算法，A=−log10(R)）及光谱量转换。"""
import numpy as np
import pandas as pd


REFLECTION_A = "reflection_absorbance"
TRANSMISSION_A = "transmission_absorbance"


def _ratio_to_log(ratio: np.ndarray, is_percent: bool) -> np.ndarray:
    ratio = np.asarray(ratio, dtype=float) / (100.0 if is_percent else 1.0)
    result = np.full(ratio.shape, np.nan)
    valid = np.isfinite(ratio) & (ratio > 0)
    result[valid] = -np.log10(ratio[valid])
    return result


def reflectance_to_apparent_absorbance(reflectance: np.ndarray, is_percent: bool = False) -> np.ndarray:
    """反射率小数取负对数。R≤0 无有效 A，R>1 保留其负 A。"""
    return _ratio_to_log(reflectance, is_percent)


def transmittance_to_absorbance(transmittance: np.ndarray, is_percent: bool = False) -> np.ndarray:
    """用于明确标为透射的数据，透射吸光度 A=−log10(T)。"""
    return _ratio_to_log(transmittance, is_percent)


def absorbance_to_transmittance(absorbance: np.ndarray, as_percent: bool = False) -> np.ndarray:
    """透射吸光度逆换算，T=10^(−A)。"""
    return np.power(10.0, -np.asarray(absorbance)) * (100.0 if as_percent else 1.0)


def reflectance_to_kubelka_munk(reflectance: np.ndarray, is_percent: bool = False) -> np.ndarray:
    """
    反射率转 Kubelka-Munk 函数: F(R∞) = (1-R)² / (2R)
    
    参数:
    - reflectance: 反射率数据
    - is_percent: 是否为百分比形式
    
    注意：
    - 此公式仅适用于无限厚（不透明）样品的反射率 R∞
    - K-M 函数与吸收系数 K 和散射系数 S 的关系：F(R∞) = K/S
    - 输入必须在 (0, 1] 范围内，超出范围会触发警告
    """
    R = reflectance.copy()
    if is_percent:
        R = R / 100.0
    
    # 检查数据有效性
    invalid_mask = (R < -0.01) | (R > 1.05)  # 允许小幅超出（噪声容差）
    if np.any(invalid_mask):
        import warnings
        invalid_count = np.sum(invalid_mask)
        invalid_range = f"[{np.min(R[invalid_mask]):.3f}, {np.max(R[invalid_mask]):.3f}]"
        warnings.warn(
            f"检测到 {invalid_count} 个无效反射率值 {invalid_range}（正常范围 0-1）。"
            "可能需要先进行基线校正或数据清洗。已自动裁剪。",
            UserWarning
        )
    
    # 裁剪到合理范围
    # 下限避免除以0，上限避免 R≈1 时 F(R)≈0 的数值不稳定
    R = np.clip(R, 1e-6, 0.999)
    
    km = (1.0 - R)**2 / (2.0 * R)
    return km


def kubelka_munk_to_reflectance(km: np.ndarray, as_percent: bool = False) -> np.ndarray:
    """
    Kubelka-Munk 转反射率（逆变换）
    
    从 F(R∞) = (1-R)²/(2R) 求解 R：
    整理为一元二次方程：R² - 2(F+1)R + 1 = 0
    解：R = (F+1) - √(F²+2F)
    
    参数:
    - km: K-M 函数值，必须 ≥ 0
    - as_percent: 是否返回百分比形式
    """
    # K-M 函数必须非负
    if np.any(km < 0):
        import warnings
        neg_count = np.sum(km < 0)
        warnings.warn(
            f"检测到 {neg_count} 个负 K-M 值，已裁剪为 0。K-M 函数必须非负。",
            UserWarning
        )
    
    y = np.maximum(km, 0)
    
    # 求解一元二次方程：R² - 2(y+1)R + 1 = 0
    # 判别式：Δ = 4(y+1)² - 4 = 4[(y+1)² - 1] = 4(y²+2y)
    # 解：R = [(y+1) ± √(y²+2y)] / 1
    # 取物理解（R < 1）：R = (y+1) - √(y²+2y)
    discriminant = y**2 + 2.0 * y
    R = (y + 1.0) - np.sqrt(np.maximum(discriminant, 0))  # 防止数值误差导致负判别式
    R = np.clip(R, 0, 1)
    
    if as_percent:
        R = R * 100.0
    return R


def convert_data_type(df: pd.DataFrame, from_type: str, to_type: str) -> pd.DataFrame:
    """转换同一光路下的光谱量，保留波长和附加列。"""
    if from_type == to_type:
        return df
    reflection = {"reflectance", "reflectance%", REFLECTION_A, "kubelka_munk"}
    transmission = {"transmittance", "transmittance%", TRANSMISSION_A}
    if not any({from_type, to_type} <= group for group in (reflection, transmission)):
        raise ValueError("请选择同一测量光路下的转换类型。")

    values = df["intensity"].to_numpy()
    if from_type in (REFLECTION_A, TRANSMISSION_A):
        with np.errstate(over="ignore"):
            ratio = np.power(10.0, -values)
    elif from_type == "kubelka_munk":
        ratio = kubelka_munk_to_reflectance(values)
    else:
        ratio = values / (100.0 if from_type.endswith("%") else 1.0)

    if to_type == "kubelka_munk":
        # 沿用旧转换流程给 K-M 输入留的正下限及上限。
        converted = reflectance_to_kubelka_munk(np.clip(ratio, 1e-10, 1.0))
    elif to_type == REFLECTION_A:
        converted = reflectance_to_apparent_absorbance(ratio)
    elif to_type == TRANSMISSION_A:
        converted = transmittance_to_absorbance(ratio)
    else:
        converted = ratio * (100.0 if to_type.endswith("%") else 1.0)
    return df.assign(intensity=np.where(np.isfinite(converted), converted, np.nan))
