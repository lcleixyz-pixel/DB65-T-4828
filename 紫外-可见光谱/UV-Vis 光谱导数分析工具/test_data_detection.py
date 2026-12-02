"""保留原测试入口，改用与应用共用的读入和换算验证。"""
from pathlib import Path
import unittest


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.discover(
        str(Path(__file__).parent / "tests"), pattern="test_spectrum_io.py"
    )
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(not result.wasSuccessful())
