import plistlib
import re

import pytest

from tools.configure_iphone_google import PROJECT, configure

PUBLIC = "1234-phone.apps.googleusercontent.com"


def test_configure_both_builds_without_copying_other_values(tmp_path):
    project = tmp_path / "project.pbxproj"
    # The developer may have chosen a personal signing bundle for local testing.
    fixture = re.sub(r'PRODUCT_BUNDLE_IDENTIFIER = [^;]+;', 'PRODUCT_BUNDLE_IDENTIFIER = com.example.phone;',
                     PROJECT.read_text(encoding="utf-8"))
    project.write_text(fixture, encoding="utf-8")
    token = tmp_path / "client.plist"
    token.write_bytes(plistlib.dumps({"BUNDLE_ID": "com.example.phone",
                                     "CLIENT_ID": PUBLIC, "API_KEY": "never-import-this"}))
    assert configure(str(token), project)
    assert 'never-import-this' not in project.read_text()
    assert project.read_text().count('DESKMEMORY_GOOGLE_IOS_ID = "1234-phone";') == 2
    assert not configure(PUBLIC, project)


def test_refuse_mismatched_or_invalid_iphone_config(tmp_path):
    project = tmp_path / "project.pbxproj"
    project.write_bytes(PROJECT.read_bytes())
    token = tmp_path / "bad.plist"
    token.write_bytes(plistlib.dumps({"BUNDLE_ID": "com.example.unrelated", "CLIENT_ID": PUBLIC}))
    for invalid in (str(token), '1234";', "google-client-secret", "123-abc.apps.googleusercontent.com.invalid"):
        with pytest.raises(ValueError):
            configure(invalid, project)
        assert project.read_bytes() == PROJECT.read_bytes()
