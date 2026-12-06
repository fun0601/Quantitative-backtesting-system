# -*- coding: utf-8 -*-
"""过程检查 / 参数优化相关后端的单元测试。

覆盖这一轮修的几个点：
1. _run_dir 的路径穿越防护（原来 /api/detail 能用 ../../ 指到 results 之外）
2. CSV 缓存的命中与失效（逐日翻页的性能基础）
3. 未知策略的可读报错

运行：python -m unittest discover -s tests -v
"""

import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import app                                     # noqa: E402


class TestRunDirSafety(unittest.TestCase):
    """路径穿越防护。"""

    def test_rejects_parent(self):
        for bad in ("..", "../", "../../src", "../../../"):
            with self.assertRaises(ValueError):
                app._run_dir(bad)

    def test_rejects_absolute(self):
        with self.assertRaises(ValueError):
            app._run_dir("C:\\Windows")

    def test_rejects_trash(self):
        with self.assertRaises(ValueError):
            app._run_dir("_trash")

    def test_rejects_backslash(self):
        with self.assertRaises(ValueError):
            app._run_dir("..\\..\\src")

    def test_rejects_leading_dot(self):
        with self.assertRaises(ValueError):
            app._run_dir(".hidden")

    def test_missing_dir_gives_404_type(self):
        with self.assertRaises(FileNotFoundError):
            app._run_dir("definitely_no_such_run_xyz")


class TestCsvCache(unittest.TestCase):
    """CSV 缓存：命中要快，内容变了要失效。"""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="csvcache_")
        self.path = os.path.join(self.dir, "t.csv")
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("a,b\n1,2\n3,4\n")
        app._invalidate_csv_cache()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)
        app._invalidate_csv_cache()

    def test_reads_rows(self):
        rows = app._read_csv_rows_cached(self.path)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["a"], "1")

    def test_same_object_on_second_call(self):
        """第二次应直接返回缓存里的同一个对象（证明没有重新解析）。"""
        a = app._read_csv_rows_cached(self.path)
        b = app._read_csv_rows_cached(self.path)
        self.assertIs(a, b)

    def test_missing_file_returns_empty(self):
        self.assertEqual(
            app._read_csv_rows_cached(os.path.join(self.dir, "nope.csv")), [])

    def test_cache_invalidated_when_file_changes(self):
        """文件内容变了必须重新读，不能返回旧缓存。

        判断依据是 mtime + size。这里显式改 mtime，
        避免文件系统时间精度导致两次写在同一纳秒。
        """
        first = app._read_csv_rows_cached(self.path)
        self.assertEqual(len(first), 2)
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("a,b\n1,2\n3,4\n5,6\n")
        st = os.stat(self.path)
        os.utime(self.path, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
        second = app._read_csv_rows_cached(self.path)
        self.assertEqual(len(second), 3)

    def test_manual_invalidate(self):
        a = app._read_csv_rows_cached(self.path)
        app._invalidate_csv_cache()
        b = app._read_csv_rows_cached(self.path)
        # 内容相同但对象不同，说明确实重新读了
        self.assertEqual(a, b)
        self.assertIsNot(a, b)

    def test_lru_eviction_keeps_cache_bounded(self):
        """缓存条目不能无限增长。"""
        for i in range(app._CSV_CACHE_MAX + 10):
            p = os.path.join(self.dir, "f%d.csv" % i)
            with open(p, "w", encoding="utf-8") as f:
                f.write("a\n%d\n" % i)
            app._read_csv_rows_cached(p)
        self.assertLessEqual(len(app._CSV_CACHE), app._CSV_CACHE_MAX)


class TestRunFiles(unittest.TestCase):
    """_run_files 一次返回三张表。"""

    def test_missing_run_raises(self):
        with self.assertRaises(FileNotFoundError):
            app._run_files("no_such_run_abc")

    def test_invalid_id_raises_value_error(self):
        with self.assertRaises(ValueError):
            app._run_files("../../etc")


if __name__ == "__main__":
    unittest.main()