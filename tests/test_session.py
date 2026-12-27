import unittest
from unittest.mock import patch

from lmsgrab import nust
from lmsgrab.session import Browser, WebClient, forms, hidden_fields


class TotpTests(unittest.TestCase):
    def test_rfc6238_vector(self):
        # RFC 6238 SHA-1 test key "12345678901234567890" in base32.
        secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
        self.assertEqual(nust.totp(secret, at=59, digits=8), "94287082")
        self.assertEqual(nust.totp(secret, at=1111111109, digits=8), "07081804")

    def test_spaces_and_lowercase_in_key(self):
        a = nust.totp("GEZD GNBV GY3T QOJQ GEZD GNBV GY3T QOJQ", at=59)
        b = nust.totp("gezdgnbvgy3tqojqgezdgnbvgy3tqojq", at=59)
        self.assertEqual(a, b)

    def test_uses_ams_only_for_nust(self):
        self.assertTrue(nust.uses_ams("https://lms.nust.edu.pk"))
        self.assertFalse(nust.uses_ams("https://moodle.example.edu"))


class PageTests(unittest.TestCase):
    def test_forms_and_hidden_fields(self):
        page = ('<form method="post" action="verify.php"><input type="hidden" name="_csrf" '
                'value="abc"><input name="captcha" type="text"></form>')
        f = forms(page)[0]
        self.assertEqual(f["action"], "verify.php")
        self.assertEqual(hidden_fields(f), {"_csrf": "abc"})


class FileEntryTests(unittest.TestCase):
    def setUp(self):
        self.c = WebClient("https://lms.nust.edu.pk", Browser())

    def test_entry_keeps_old_download_history_key(self):
        url = ("https://lms.nust.edu.pk/pluginfile.php/260728/mod_resource/content/1/"
               "MGT-271%20Fall%202026%20Course%20Outline.docx")
        with patch.object(WebClient, "_file_info", return_value=(30223, 1790428284)):
            e = self.c._file_entry(url)
        self.assertEqual(e["fileurl"], "https://lms.nust.edu.pk/webservice/pluginfile.php/260728/"
                         "mod_resource/content/1/MGT-271%20Fall%202026%20Course%20Outline.docx"
                         "?forcedownload=1")
        self.assertEqual(e["filename"], "MGT-271 Fall 2026 Course Outline.docx")
        self.assertEqual(e["filepath"], "/")
        self.assertEqual((e["filesize"], e["timemodified"]), (30223, 1790428284))
        self.assertEqual(self.c._web_url(e["fileurl"]), url + "?forcedownload=1")

    def test_folder_subdirectory(self):
        url = "https://lms.nust.edu.pk/pluginfile.php/5/mod_folder/content/0/Week%201/a.pdf"
        with patch.object(WebClient, "_file_info", return_value=(1, 2)):
            e = self.c._file_entry(url)
        self.assertEqual(e["filepath"], "/Week 1/")
        self.assertEqual(e["filename"], "a.pdf")


if __name__ == "__main__":
    unittest.main()
