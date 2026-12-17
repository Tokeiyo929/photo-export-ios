# -*- coding: utf-8 -*-
"""pe_common 的单元测试：清单解析、目录校验、仅存储 ZIP、报告。
运行：python -m unittest discover -s pc -p 'test_*.py'"""
from __future__ import annotations

import csv
import hashlib
import io
import unittest
import zipfile
from pathlib import Path

import pe_common

HEADER = ",".join(pe_common.MANIFEST_HEADER)


def manifest_row(rel: str, data: bytes, status: str = "OK") -> str:
    sha = hashlib.sha256(data).hexdigest()
    favorite = "0"
    return f"{rel},{len(data)},{sha},creation,ASSET-1,photo,{favorite},{status},2026-11-10T00:00:00Z,"


class ManifestParsingTest(unittest.TestCase):
    def test_roundtrip_with_bom_and_quoting(self):
        data = b"\xef\xbb\xbf" + HEADER.encode("utf-8") + "\n".encode("utf-8")
        tricky = "2026/2026-03-15/照片, 一\"奇\".HEIC"
        # 用 csv.writer 生成规范转义行（与 App 端 Swift 写法一致：引号翻倍、含逗号加引号）
        buffer = io.StringIO()
        csv.writer(buffer, lineterminator="").writerow(
            [tricky, "5", "a" * 64, "creation", "id", "photo", "0", "OK",
             "2026-01-01T00:00:00Z", '备注"x"'])
        raw = data + buffer.getvalue().encode("utf-8") + b"\n"
        rows, malformed = pe_common.parse_manifest_bytes(raw)
        self.assertEqual(malformed, 0)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].relative_path, tricky)
        self.assertEqual(rows[0].note, '备注"x"')
        self.assertEqual(rows[0].status, "OK")

    def test_malformed_and_header_skipped(self):
        raw = (HEADER + "\nshort-line-only\n"
               + "a/b.HEIC,1," + "0" * 64 + ",creation,id,photo,0,OK,t,\n").encode("utf-8")
        rows, malformed = pe_common.parse_manifest_bytes(raw)
        self.assertEqual((len(rows), malformed), (1, 1))

    def test_last_wins(self):
        old = pe_common.ManifestRow(relative_path="a.HEIC", status="FAIL")
        new = pe_common.ManifestRow(relative_path="a.HEIC", status="OK")
        rows = pe_common.last_wins([old, new])
        self.assertEqual(rows[0].status, "OK")

    def test_pulled_status_parsed(self):
        raw = (HEADER + "\n"
               + "a/b.HEIC,5," + "0" * 64
               + ",creation,id,photo,0,PULLED,2026-11-10T00:00:00Z,已拉取到电脑，手机端已清理\n").encode("utf-8")
        rows, malformed = pe_common.parse_manifest_bytes(raw)
        self.assertEqual((len(rows), malformed), (1, 0))
        self.assertEqual(rows[0].status, "PULLED")
        self.assertEqual(rows[0].note, "已拉取到电脑，手机端已清理")

    def test_pullable_rows_skips_pulled_and_fail(self):
        rows = [
            pe_common.ManifestRow(relative_path="ok.HEIC", status="OK"),
            pe_common.ManifestRow(relative_path="pulled.HEIC", status="PULLED"),
            pe_common.ManifestRow(relative_path="fail.HEIC", status="FAIL"),
        ]
        self.assertEqual([r.relative_path for r in pe_common.pullable_rows(rows)], ["ok.HEIC"])

    def test_last_wins_ok_to_pulled_not_pullable(self):
        rows = [
            pe_common.ManifestRow(relative_path="a.HEIC", status="OK"),
            pe_common.ManifestRow(relative_path="a.HEIC", status="PULLED"),
        ]
        self.assertEqual(pe_common.pullable_rows(rows), [])

    def test_rows_from_index(self):
        raw = "32768\tphotos/2026/2026-03-15/IMG_0001.HEIC\n"
        raw += "\n"
        raw += "abc\tbad-line-skipped\n"
        raw += "4096\tphotos/2026/2026-03-15/IMG_0001.mov"
        rows = pe_common.rows_from_index(raw.encode("utf-8"))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].relative_path, "photos/2026/2026-03-15/IMG_0001.HEIC")
        self.assertEqual(rows[0].size, 32768)
        self.assertEqual(rows[0].sha256, "")  # v4 无手机端哈希基线
        self.assertEqual(rows[1].relative_path, "photos/2026/2026-03-15/IMG_0001.mov")

    def test_rows_from_index_legacy_rel_normalized(self):
        """早期 App 构建的 index 相对路径不带 photos/ 前缀（相对暂存区 photos/），
        解析时统一补齐——PC 端下载路径推导与 dest 布局都按 store 根（photos/2026/…）。"""
        rows = pe_common.rows_from_index(b"32768\t2026/2026-03-15/IMG_0001.HEIC\n")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].relative_path, "photos/2026/2026-03-15/IMG_0001.HEIC")
        self.assertEqual(rows[0].size, 32768)


class VerifyFolderTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.folder = Path(tempfile.mkdtemp(prefix="pe-test-"))
        self.payload_a = b"AAA" * 100
        self.payload_b = b"BBB" * 200
        (self.folder / "2026/2026-03-15").mkdir(parents=True)
        (self.folder / "2026/2026-03-15/a.HEIC").write_bytes(self.payload_a)
        (self.folder / "2026/2026-03-15/b.MOV").write_bytes(self.payload_b)
        lines = [HEADER,
                 manifest_row("2026/2026-03-15/a.HEIC", self.payload_a),
                 manifest_row("2026/2026-03-15/b.MOV", self.payload_b)]
        (self.folder / pe_common.MANIFEST_NAME).write_text("\n".join(lines) + "\n",
                                                           encoding="utf-8")

    def test_all_pass(self):
        report, summary = pe_common.verify_folder(self.folder)
        self.assertTrue(summary.ok)
        self.assertEqual(summary.passed, 2)
        self.assertEqual(summary.extra, 0)
        results = {r["relative_path"]: r["result"] for r in report}
        self.assertEqual(results["2026/2026-03-15/a.HEIC"], "PASS")

    def test_tampered_file_fails(self):
        target = self.folder / "2026/2026-03-15/a.HEIC"
        target.write_bytes(b"XXX" * 100)
        report, summary = pe_common.verify_folder(self.folder)
        self.assertFalse(summary.ok)
        self.assertEqual(summary.failed, 1)
        bad = [r for r in report if r["result"] == "FAIL"]
        self.assertEqual(len(bad), 1)
        self.assertEqual(bad[0]["relative_path"], "2026/2026-03-15/a.HEIC")

    def test_missing_file_reported(self):
        (self.folder / "2026/2026-03-15/b.MOV").unlink()
        _, summary = pe_common.verify_folder(self.folder)
        self.assertFalse(summary.ok)
        self.assertEqual(summary.missing, 1)

    def test_extra_file_warned(self):
        (self.folder / "2026/2026-03-15/c.RAW").write_bytes(b"extra")
        _, summary = pe_common.verify_folder(self.folder)
        self.assertTrue(summary.ok)  # EXTRA 不算失败，但要可见
        self.assertEqual(summary.extra, 1)

    def test_report_csv_roundtrip(self):
        report, _ = pe_common.verify_folder(self.folder)
        report_path = self.folder / "report.csv"
        pe_common.write_report(report, report_path)
        with open(report_path, newline="", encoding="utf-8-sig") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["result"], "PASS")

    def test_pulled_row_still_verified_when_file_present(self):
        # 清理前的场景：手机端改记 PULLED，但电脑上这批文件还在 —— 校验照样要覆盖它
        payload_c = b"CCC" * 50
        (self.folder / "2026/2026-03-15/c.HEIC").write_bytes(payload_c)
        with open(self.folder / pe_common.MANIFEST_NAME, "a", encoding="utf-8") as handle:
            handle.write(manifest_row("2026/2026-03-15/c.HEIC", payload_c, status="PULLED") + "\n")
        report, summary = pe_common.verify_folder(self.folder)
        self.assertTrue(summary.ok)
        self.assertEqual(summary.passed, 3)

    def test_pulled_row_missing_not_error_when_absent(self):
        # 清理后的场景（手机端文件已删）：新 --dest 里自然没有 PULLED 文件。
        # verify_folder 以清单为准逐文件查，PULLED 且文件不在 → MISSING（提示同一 --dest 续用）
        with open(self.folder / pe_common.MANIFEST_NAME, "a", encoding="utf-8") as handle:
            handle.write(manifest_row("2026/2026-03-15/gone.HEIC", b"ZZZ", status="PULLED") + "\n")
        report, summary = pe_common.verify_folder(self.folder)
        self.assertFalse(summary.ok)
        self.assertEqual(summary.missing, 1)


class VerifyFolderIndexTest(unittest.TestCase):
    """v4 传送带目录：只有 index.txt（大小+路径，无哈希基线），哈希电脑端现算留档。"""
    def setUp(self):
        import tempfile
        self.folder = Path(tempfile.mkdtemp(prefix="pe-idx-"))
        self.payload_a = b"AAA" * 100
        self.payload_b = b"BBB" * 200
        (self.folder / "photos/2026/2026-03-15").mkdir(parents=True)
        (self.folder / "photos/2026/2026-03-15/a.HEIC").write_bytes(self.payload_a)
        (self.folder / "photos/2026/2026-03-15/b.MOV").write_bytes(self.payload_b)
        index = [f"{len(self.payload_a)}\tphotos/2026/2026-03-15/a.HEIC",
                 f"{len(self.payload_b)}\tphotos/2026/2026-03-15/b.MOV"]
        (self.folder / pe_common.INDEX_NAME).write_text("\n".join(index) + "\n", encoding="utf-8")

    def test_all_pass_with_computed_hash_recorded(self):
        report, summary = pe_common.verify_folder_index(self.folder)
        self.assertTrue(summary.ok)
        self.assertEqual(summary.passed, 2)
        rows = {r["relative_path"]: r for r in report}
        row = rows["photos/2026/2026-03-15/a.HEIC"]
        self.assertEqual(row["result"], "PASS")
        self.assertEqual(row["expected_sha256"], row["actual_sha256"])  # 现算即基线
        self.assertEqual(row["expected_sha256"], pe_common.sha256_file(
            self.folder / "photos/2026/2026-03-15/a.HEIC"))

    def test_size_mismatch_fails(self):
        target = self.folder / "photos/2026/2026-03-15/a.HEIC"
        target.write_bytes(b"XX" * 100)  # 大小变了：index 基线能抓的就是这个
        report, summary = pe_common.verify_folder_index(self.folder)
        self.assertFalse(summary.ok)
        self.assertEqual(summary.failed, 1)

    def test_missing_file_reported(self):
        (self.folder / "photos/2026/2026-03-15/b.MOV").unlink()
        _, summary = pe_common.verify_folder_index(self.folder)
        self.assertFalse(summary.ok)
        self.assertEqual(summary.missing, 1)

    def test_index_and_report_not_extra(self):
        (self.folder / "export-report.csv").write_text("x", encoding="utf-8")
        _, summary = pe_common.verify_folder_index(self.folder)
        self.assertEqual(summary.extra, 0)
        (self.folder / "photos/orphan.HEIC").write_bytes(b"O")
        _, summary = pe_common.verify_folder_index(self.folder)
        self.assertEqual(summary.extra, 1)

    def test_no_index_fails_cleanly(self):
        import tempfile
        empty = Path(tempfile.mkdtemp(prefix="pe-empty-"))
        report, summary = pe_common.verify_folder_index(empty)
        self.assertFalse(summary.ok)
        self.assertEqual(summary.failed, 1)  # 与 verify_folder 缺清单同款约定
        self.assertEqual(report[0]["result"], "MISSING")


class StoreZipTest(unittest.TestCase):
    def test_stored_and_byte_equal(self):
        import tempfile
        folder = Path(tempfile.mkdtemp(prefix="pe-zip-"))
        payload = bytes(range(256)) * 100
        (folder / "2026").mkdir(parents=True)
        (folder / "2026/x.HEIC").write_bytes(payload)
        zip_path = folder.parent / "out.zip"
        count, total = pe_common.make_store_zip(folder, zip_path)
        self.assertEqual((count, total), (1, len(payload)))
        with zipfile.ZipFile(zip_path) as archive:
            infos = archive.infolist()
            self.assertEqual(len(infos), 1)
            self.assertEqual(infos[0].compress_type, zipfile.ZIP_STORED)
            self.assertEqual(archive.read(infos[0]), payload)  # 字节原封不动


class PullFilenameAndErrorTests(unittest.TestCase):
    """极简拉取的文件名净化与错误分类（2026-12-03 暂存区冒号文件名实锤后补）"""

    def test_safe_name_replaces_windows_illegal(self):
        import pull
        # App 时间戳名里的冒号（本次事故的主角）
        self.assertEqual(pull.safe_name("image-2024-06-15-21:27:58-546.JPG"),
                         "image-2024-06-15-21_27_58-546.JPG")
        # 其余禁用字符 \ / * ? " < > | 全部换 _
        self.assertEqual(pull.safe_name('a*b?c"d<e>f|g:h\\i/j.JPG'),
                         "a_b_c_d_e_f_g_h_i_j.JPG")
        # 结尾点/空格在 Windows 非法
        self.assertEqual(pull.safe_name("name. ."), "name")
        # 正常名（含中文）原样保留
        self.assertEqual(pull.safe_name("普通名字-IMG_1.JPG"), "普通名字-IMG_1.JPG")
        # 退化兜底：只剩禁用字符时不落空
        self.assertEqual(pull.safe_name("*"), "_")

    def test_short_afc_error_keeps_local_error_head_and_tail(self):
        import pull
        error = OSError(123, "The filename, directory name, or volume label syntax is incorrect")
        error.filename = r"E:\projects\PhotoExport\photos\image-2024-06-15-21:27:58-546.JPG"
        text = pull.short_afc_error(error)
        self.assertIn("123", text)          # WinError 码（头）
        self.assertIn(".JPG", text)         # 出事路径（尾）
        # AFC 错误仍抽出 status 段（真实报错以 ). 结尾，pull 里用 in 匹配）
        afc = RuntimeError("Opcode: GET_FILE_INFO failed with status: 8 (AFC status OBJECT_NOT_FOUND).")
        self.assertEqual(pull.short_afc_error(afc), "AFC status OBJECT_NOT_FOUND).")

    def test_is_transient_error_classification(self):
        import pull
        self.assertTrue(pull.is_transient_error(RuntimeError("Connection was terminated abruptly.")))
        self.assertTrue(pull.is_transient_error(RuntimeError("AFC status INTERNAL_ERROR")))
        # 本地文件系统错误（WinError 123 冒号文件名 / 权限）不算通道瞬断
        self.assertFalse(pull.is_transient_error(OSError(123, "syntax is incorrect")))
        self.assertFalse(pull.is_transient_error(OSError(13, "Permission denied")))


if __name__ == "__main__":
    unittest.main()
