"""Compatibility command for maintained offline Judge/follow-up regressions.

Fabricated default scores after parse failures were replaced by UNKNOWN/None.
This entry point never calls a real model provider.
"""
import pathlib
import sys
import unittest
backend = pathlib.Path(__file__).resolve().parents[3]
if str(backend) not in sys.path:
    sys.path.insert(0, str(backend))
if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromName("tests.test_gptr_followups")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(not result.wasSuccessful())
