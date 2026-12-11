import os

from config import _f, _i


def test_numeric_settings_allow_trailing_inline_comments():
    original_integer = os.environ.get("TEST_INTEGER_SETTING")
    original_float = os.environ.get("TEST_FLOAT_SETTING")
    try:
        os.environ["TEST_INTEGER_SETTING"] = "8               # stay under your free-tier limit"
        os.environ["TEST_FLOAT_SETTING"] = "0.25 # documented value"
        assert _i("TEST_INTEGER_SETTING", 0) == 8
        assert _f("TEST_FLOAT_SETTING", 0) == 0.25
    finally:
        if original_integer is None:
            os.environ.pop("TEST_INTEGER_SETTING", None)
        else:
            os.environ["TEST_INTEGER_SETTING"] = original_integer
        if original_float is None:
            os.environ.pop("TEST_FLOAT_SETTING", None)
        else:
            os.environ["TEST_FLOAT_SETTING"] = original_float
